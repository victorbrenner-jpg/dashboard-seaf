"""Tela Relatório 009717, montada a partir da base de Pagamentos (OB).

O usuário escolhe o período de pagamento (Data Emissão da OB) e a fonte, confere o
que foi encontrado na tela e gera o PDF no layout da aba RELATORIO_SIAFIN.
"""
import datetime
import html
import io
from pathlib import Path
from xml.sax.saxutils import escape

import pandas as pd
import streamlit as st
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.platypus import (BaseDocTemplate, Frame, FrameBreak, NextPageTemplate,
                                PageTemplate, Paragraph, Spacer, Table, TableStyle)

from modulos import conferencia, ob_base

FAIXA = Path(__file__).resolve().parent.parent / "modelos" / "faixa_relatorio.png"
AZUL = colors.HexColor("#0B75A1")
CINZA = colors.HexColor("#D9D9D9")


def _brl(valor):
    texto = f"{valor:,.2f}".replace(",", "v").replace(".", ",").replace("v", ".")
    return f"R$ {texto}"


def _texto(serie):
    return serie.fillna("").astype(str).str.strip().str.replace(r"\.0$", "", regex=True)


def preparar(base):
    """Converte a base de OB nas colunas do relatório."""
    base = base.loc[:, ~base.columns.duplicated()].copy()
    base.columns = [str(c).strip() for c in base.columns]
    for coluna in ("Número", "PD", "UG Emitente", "Data Emissão", "Valor", "Fonte",
                   "Nome do Credor", "Credor", "Tipo Item", "GRUPO", "Natureza"):
        if coluna not in base:
            base[coluna] = None

    # Mesma regra da conferência: ITEM repetido na exportação é descartado;
    # RETENÇÃO nunca é deduplicada (há lançamentos iguais legítimos).
    tipo = base["Tipo Item"].map(conferencia._tipo_item)
    chave = ["Número", "Data Emissão", "Valor", "Fonte", "Nome do Credor", "Tipo Item"]
    base = base[~(tipo.eq("ITEM") & base.duplicated(subset=chave))]

    dados = pd.DataFrame({
        "Data": pd.to_datetime(base["Data Emissão"], format="mixed",
                               dayfirst=True, errors="coerce").dt.date,
        "OB": _texto(base["Número"]),
        "PD": _texto(base["PD"]),
        "UG": _texto(base["UG Emitente"]),
        "GD": base["GRUPO"].map(conferencia._gd),
        "Fonte": base["Fonte"].map(conferencia._fonte).replace("", "N/I"),
        "Fonte_Nome": _texto(base["Fonte"]),
        "Natureza": _texto(base["Natureza"]),
        "Credor": _texto(base["Nome do Credor"].fillna(base["Credor"])).str.upper()
                  .replace("", "NÃO IDENTIFICADO"),
        "Tipo": base["Tipo Item"].map(conferencia._tipo_item),
        "Valor": conferencia._valor(base["Valor"]),
    }, index=base.index)
    # Como no relatório do SIAFIM, as retenções aparecem numa linha da Prefeitura.
    dados.loc[dados["Tipo"].eq("RETENÇÃO"), "Credor"] = conferencia._CREDOR_RETENCAO
    return dados


@st.cache_data(ttl=60, show_spinner=False)
def carregar(ano):
    dados = preparar(ob_base.carregar_base_ob(ano))
    agora = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=-3)))
    return dados, f"{agora:%d/%m/%Y %H:%M:%S}"


def resumos(dados):
    credor = (dados.groupby(["Credor", "GD"], as_index=False)["Valor"].sum()
              .sort_values(["Valor", "Credor"], ascending=[False, True], kind="stable")
              .reset_index(drop=True))
    pds = dados[dados["PD"].ne("")].groupby("UG", as_index=False)["PD"].nunique()
    por = {c: dados.groupby(c, as_index=False)["Valor"].sum() for c in ("UG", "GD", "Fonte")}
    return credor, pds, por


TAM_FONTE = 8.5
TAM_MINIMO = 6.0
FOLGA = 8  # pontos: padding lateral das células (4 + 4)


def _caber(texto, fonte, tamanho, largura):
    """Texto numa linha só: reduz a fonte até TAM_MINIMO; se ainda assim não couber, corta com reticências."""
    disponivel = largura - FOLGA - 1
    while tamanho > TAM_MINIMO and stringWidth(texto, fonte, tamanho) > disponivel:
        tamanho -= 0.25
    if stringWidth(texto, fonte, tamanho) > disponivel:
        while texto and stringWidth(texto + "…", fonte, tamanho) > disponivel:
            texto = texto[:-1]
        texto = texto.rstrip() + "…"
    return texto, tamanho


def _tabela(linhas, larguras, alinhamentos):
    """Tabela com cabeçalho azul e última linha (TOTAL GERAL) em cinza.

    Cada célula fica em UMA linha: o texto nunca quebra, a fonte encolhe só
    nas células que não cabem (padrão visual igual para o resto da tabela)."""
    celulas = []
    for i, linha in enumerate(linhas):
        negrito = i == 0 or i == len(linhas) - 1
        fonte = "Helvetica-Bold" if negrito else "Helvetica"
        linha_pdf = []
        for j, valor in enumerate(linha):
            texto, tamanho = _caber(str(valor), fonte, TAM_FONTE, larguras[j])
            linha_pdf.append(Paragraph(escape(texto), ParagraphStyle(
                "x", fontName=fonte, fontSize=tamanho, leading=tamanho * 1.235,  # entrelinha proporcional: o texto reduzido continua centralizado
                alignment=alinhamentos[j],
                textColor=colors.white if i == 0 else colors.black)))
        celulas.append(linha_pdf)
    # O cabeçalho aparece apenas no início da tabela; em páginas seguintes,
    # a relação continua diretamente, sem repetir Nome do Credor / GD / Valor Total.
    tabela = Table(celulas, colWidths=larguras, repeatRows=0)
    tabela.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), AZUL),
        ("BACKGROUND", (0, -1), (-1, -1), CINZA),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 2),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]))
    return tabela


def _periodo(inicio, fim, separador=" a ", formato="%d/%m/%Y"):
    """Texto do período: uma data só quando início e fim são o mesmo dia."""
    if inicio == fim:
        return format(inicio, formato)
    return f"{inicio:{formato}}{separador}{fim:{formato}}"


def gerar_pdf(dados, inicio, fim=None):
    """PDF no modelo do SIAFIM: credores à esquerda e os totais ao lado (1ª página).

    Se a lista de credores for maior que a página, ela continua nas páginas
    seguintes na mesma largura, sem repetir o cabeçalho da lista. O total geral
    permanece como última linha, depois do último credor."""
    credor, pds, por = resumos(dados)
    total = _brl(dados["Valor"].sum())
    saida = io.BytesIO()

    pag_l, pag_a = A4  # retrato, como no relatório original
    margem = 10 * mm
    largura = pag_l - 2 * margem
    esq = largura * 0.70
    folga = 5 * mm
    lado = largura - esq - folga

    # Cabeçalho (faixa + barra azul) desenhado direto na página, só na 1ª.
    alt_faixa = largura * 75 / 1087 if FAIXA.exists() else 0
    alt_barra = 9 * mm
    y_faixa = pag_a - margem - alt_faixa
    y_barra = y_faixa - (2 * mm if alt_faixa else 0) - alt_barra
    topo_corpo = y_barra - 5 * mm

    def cabecalho(canvas, _doc):
        canvas.saveState()
        if alt_faixa:
            canvas.drawImage(str(FAIXA), margem, y_faixa, width=largura, height=alt_faixa,
                             mask="auto")
        canvas.setFillColor(AZUL)
        canvas.rect(margem, y_barra, largura, alt_barra, stroke=0, fill=1)
        canvas.setFillColor(colors.white)
        canvas.setFont("Helvetica-Bold", 15)
        base = y_barra + (alt_barra - 11) / 2
        canvas.drawString(margem + 6, base, "Relatório de Pagamento")
        canvas.drawRightString(margem + largura - 6, base, _periodo(inicio, fim or inicio))
        canvas.restoreState()

    def quadro(x, y, w, h, nome):
        return Frame(x, y, w, h, id=nome, leftPadding=0, rightPadding=0,
                     topPadding=0, bottomPadding=0)

    doc = BaseDocTemplate(saida, pagesize=A4, leftMargin=margem, rightMargin=margem,
                          topMargin=margem, bottomMargin=margem, title="Relatório de Pagamento")
    doc.addPageTemplates([
        PageTemplate(id="Primeira", onPage=cabecalho, frames=[
            quadro(margem + esq + folga, margem, lado, topo_corpo - margem, "totais"),
            quadro(margem, margem, esq, topo_corpo - margem, "credores")]),
        PageTemplate(id="Demais", frames=[
            quadro(margem, margem, esq, pag_a - 2 * margem, "credores_cont")]),
    ])

    principal = _tabela(
        [["Nome do Credor", "GD", "Valor Total"]]
        + [[r.Credor, r.GD, _brl(r.Valor)] for r in credor.itertuples()]
        + [["TOTAL GERAL", "", total]],
        [esq * 0.74, esq * 0.07, esq * 0.19], [0, TA_CENTER, TA_RIGHT])

    colunas = [lado * 0.48, lado * 0.52]
    alinhar = [TA_CENTER, TA_RIGHT]
    laterais = [_tabela(
        [["UG", "Quantidade de PDs"]]
        + [[r.UG, r.PD] for r in pds.itertuples()]
        + [["TOTAL GERAL", int(pds["PD"].sum())]], [lado * 0.40, lado * 0.60],
        [TA_CENTER, TA_CENTER])]
    for coluna, nome, rotulo in (("UG", "UG", "Total por UG"), ("GD", "GD", "Total por GD"),
                                 ("Fonte", "Fonte Despesa", "Total por Fonte")):
        linhas = [[r[0], _brl(r[1])] for r in por[coluna].itertuples(index=False)]
        laterais.append(_tabela([[nome, rotulo]] + linhas + [["TOTAL GERAL", total]],
                                colunas, alinhar))

    elementos = [NextPageTemplate("Demais")]
    for tabela in laterais:
        elementos += [tabela, Spacer(1, 4 * mm)]
    elementos += [FrameBreak(), principal]

    doc.build(elementos)
    return saida.getvalue()


CSS_TABELA = """<style>
.rp-wrap{max-height:640px;overflow:auto;border:1px solid #d7e0e8;border-radius:10px;background:#fff}
.rp{width:100%;border-collapse:collapse;font-size:12px;color:#243746}
.rp th{position:sticky;top:0;background:#087da0;color:#fff;font-size:11px;text-transform:uppercase;padding:11px 12px;text-align:left}
.rp td{padding:10px 12px;border-bottom:1px solid #e6ebef}
.rp tr:nth-child(even) td{background:#f8fafc}
.rp .v{text-align:right;white-space:nowrap;color:#0b5f7a;font-weight:800}
.rp .pago{color:#08743f;background:#e8f7ef;border:1px solid #bde8cf;border-radius:999px;padding:4px 12px;font-weight:800;white-space:nowrap}
</style>"""


def _card(coluna, titulo, valor, descricao, cor):
    coluna.markdown(
        f"<div class='metric-card'><p style='color:#6c757d;font-size:11px;font-weight:bold;margin:0;'>{titulo}</p>"
        f"<h3 style='color:{cor};margin:5px 0;'>{valor}</h3>"
        f"<p style='color:#6c757d;font-size:11px;margin:0;'>{descricao}</p></div>",
        unsafe_allow_html=True)


def _tabela_tela(selecao):
    linhas = []
    for r in selecao.sort_values(["Data", "Credor", "OB"]).itertuples():
        textos = (f"{r.Data:%d/%m/%Y}", r.Fonte_Nome, r.Credor, r.Natureza)
        celulas = "".join(f"<td>{html.escape(t)}</td>" for t in textos)
        linhas.append(f"<tr>{celulas}<td class='v'>{_brl(r.Valor)}</td><td>{html.escape(r.OB)}</td>"
                      "<td><span class='pago'>✅ Pago</span></td></tr>")
    cabecalho = "".join(f"<th>{c}</th>" for c in ("Data", "Fonte", "Credor", "Natureza", "Valor", "OB", "Status OB"))
    # HTML em uma linha só, para o Markdown não tratar recuos como bloco de código.
    st.markdown(CSS_TABELA.replace("\n", "") + f"<div class='rp-wrap'><table class='rp'><tr>{cabecalho}</tr>"
                + "".join(linhas) + "</table></div>", unsafe_allow_html=True)


def renderizar():
    """Conteúdo da tela Relatório 009717 (abaixo do título)."""
    hoje = datetime.date.today()
    anos = ob_base.ANOS_OB

    c_data, c_fonte, c_atualizar, c_pdf, c_conferir = st.columns(
        [0.8, 1.7, 0.9, 1.0, 1.0], vertical_alignment="bottom")
    with c_data:
        padrao = min(max(hoje, datetime.date(min(anos), 1, 1)), datetime.date(max(anos), 12, 31))
        periodo = st.date_input(
            "Período de pagamento",
            value=(padrao, padrao),
            help="Clique na data inicial e depois na final. Para um único dia, clique nele duas vezes.",
            min_value=datetime.date(min(anos), 1, 1), max_value=datetime.date(max(anos), 12, 31),
            format="DD/MM/YYYY", key="relpag_periodo")
    with c_atualizar:
        st.button("🔄 Atualizar relatório", type="primary", use_container_width=True,
                  on_click=carregar.clear, key="btn_atualizar_relatorio_009717")
    with c_conferir:
        if st.button("🔎 Conferir pagamentos", use_container_width=True,
                     key="btn_abrir_conferencia_ob_009717"):
            st.session_state["mostrar_conferencia_ob_009717"] = True
            st.rerun()

    if len(periodo) != 2:
        st.info("Escolha também a data final do período.")
        return
    inicio, fim = periodo

    try:
        with st.spinner("Consultando a base de Pagamentos (OB)..."):
            partes = [carregar(ano) for ano in range(inicio.year, fim.year + 1)]
            dados = pd.concat([p[0] for p in partes], ignore_index=True)
            atualizado_em = partes[-1][1]
    except Exception as erro:
        st.error(f"Não foi possível ler a base de Pagamentos (OB): {erro}")
        return

    do_periodo = dados[dados["Data"].map(lambda d: pd.notna(d) and inicio <= d <= fim)]
    with c_fonte:
        fontes = st.multiselect("Fonte", sorted(do_periodo["Fonte"].unique()),
                                placeholder="Todas as fontes", key=f"relpag_fonte_{inicio}_{fim}")
    incluir_retencao = st.checkbox("Incluir retenções", value=True, key="relpag_retencao")

    selecao = do_periodo[do_periodo["Fonte"].isin(fontes)] if fontes else do_periodo
    if not incluir_retencao:
        selecao = selecao[selecao["Tipo"] != "RETENÇÃO"]

    # O PDF só é montado com o que está em exibição.
    with c_pdf:
        assinatura = (inicio, fim, int(pd.util.hash_pandas_object(selecao, index=False).sum()))
        if st.button("📄 Gerar PDF", use_container_width=True, disabled=selecao.empty,
                     key="btn_exportar_pdf_009717"):
            st.session_state["relpag_pdf"] = (assinatura, gerar_pdf(selecao, inicio, fim))

    st.caption(f"Base consultada em: {atualizado_em}")

    if selecao.empty:
        ultima = dados["Data"].dropna().max()
        complemento = f" A data mais recente na base é {ultima:%d/%m/%Y}." if pd.notna(ultima) else ""
        st.info(f"Nenhum pagamento encontrado em {_periodo(inicio, fim)} com esses filtros.{complemento}")
        return

    total = selecao["Valor"].sum()
    retido = selecao.loc[selecao["Tipo"] == "RETENÇÃO", "Valor"].sum()
    k1, k2, k3, k4 = st.columns(4)
    _card(k1, "VALOR TOTAL PAGO", _brl(total), "Pagamentos confirmados por OB", "#028090")
    _card(k2, "SENDO RETENÇÕES", _brl(retido), "Incluídas no total", "#9f2d2d")
    _card(k3, "ORDENS BANCÁRIAS", selecao["OB"].nunique(), "OBs distintas", "#005691")
    _card(k4, "QUANTIDADE DE PDs", selecao.loc[selecao["PD"].ne(""), "PD"].nunique(),
          "PDs distintos", "#002b49")

    c_titulo, c_baixar = st.columns([3.75, 1.05], vertical_alignment="bottom")
    c_titulo.markdown("**Conferência dos pagamentos**")
    guardado = st.session_state.get("relpag_pdf")
    if guardado and guardado[0] == assinatura:
        c_baixar.download_button(
            "⬇️ Baixar PDF consolidado", data=guardado[1], mime="application/pdf",
            file_name=f"Relatorio_009717_{_periodo(inicio, fim, '_a_', '%d-%m-%Y')}.pdf",
            use_container_width=True, key="download_pdf_009717")
    _tabela_tela(selecao)
