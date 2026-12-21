# Instalação:
#   pip install playwright python-dotenv pandas openpyxl xlrd gspread
#
# Uso:
#   python script.py                 (baixa, trata e envia o mês atual)
#   python script.py nov             (baixa e trata outro mês)
#   python script.py nov arquivo.xlsx  (só trata um arquivo já baixado)

import datetime
import numbers
import os
import re
import sys
import time
import unicodedata
from pathlib import Path

import pandas as pd
from dotenv import load_dotenv
from playwright.sync_api import (
    sync_playwright,
    TimeoutError as PlaywrightTimeoutError
)


# ============================================================
# CONFIGURAÇÕES
# ============================================================

PASTA = Path(__file__).resolve().parent
ARQUIVO_ENV = PASTA / ".env"

# O .env ? opcional: no GitHub Actions, as credenciais
# ser?o recebidas por vari?veis de ambiente protegidas.
if ARQUIVO_ENV.is_file():
    load_dotenv(
        dotenv_path=ARQUIVO_ENV,
        override=False
    )

USUARIO = os.getenv("QLIK_USUARIO", "").strip()
SENHA = os.getenv("QLIK_SENHA", "")
GOOGLE_CREDENTIALS_JSON = os.getenv(
    "GOOGLE_CREDENTIALS_JSON", ""
).strip()

URL = (
    "https://biseplag.recife.pe.gov.br/QvAJAXZfc/opendoc.htm"
    "?document=dof-seom%5C1%20-%20dof%20-%20dados%20orcam.%20finan.qvw"
    "&host=QVS%40tico"
)

# O ano do bookmark acompanha o ano atual.
BOOKMARK = f"Base_Pagamento_Painel_{datetime.date.today().year}"

DOWNLOADS = PASTA / "downloads"
PERFIL = PASTA / "perfil_chrome"
TRATADOS = DOWNLOADS / "tratados"

# Base no Google Sheets.
PLANILHA_ID = "1P40YDfvS05xWN8pI3WWcbPdg36sKFEBjaRX3_FNQ_D0"
ABA_ID = 1812786679  # o "gid" que aparece no endereço
CREDENCIAL = Path(
    r"C:\Users\victor.brenner\Desktop\SIAFIM_CONSULTAS\siafim\credenciais-google.json"
)

# Se o caminho acima não existir, tenta a pasta "siafim" ao lado do script.
if not CREDENCIAL.is_file():
    CREDENCIAL = PASTA / "siafim" / "credenciais-google.json"

# Coluna da base: outros nomes aceitos no QlikView.
APELIDOS = {"objeto despesa": ["objeto"]}

ORIGEM = "https://biseplag.recife.pe.gov.br"

MESES = [
    "jan", "fev", "mar", "abr", "mai", "jun",
    "jul", "ago", "set", "out", "nov", "dez"
]

MESES_EQUIVALENTES = {
    "jan": ["jan", "janeiro"],
    "fev": ["fev", "fevereiro"],
    "mar": ["mar", "março", "marco"],
    "abr": ["abr", "abril"],
    "mai": ["mai", "maio"],
    "jun": ["jun", "junho"],
    "jul": ["jul", "julho"],
    "ago": ["ago", "agosto"],
    "set": ["set", "setembro"],
    "out": ["out", "outubro"],
    "nov": ["nov", "novembro"],
    "dez": ["dez", "dezembro"],
}


# ============================================================
# GERENCIAMENTO DAS ABAS
# ============================================================

def pagina_aberta(pagina):

    try:
        return pagina is not None and not pagina.is_closed()

    except Exception:
        return False


def obter_pagina_ativa(context, pagina=None):

    # Prioriza a página atual, se ainda estiver aberta.
    if pagina_aberta(pagina):
        return pagina

    print(
        "\nA página anterior foi fechada. "
        "Procurando outra aba disponível..."
    )

    # Procura outra página aberta no contexto.
    for aba in reversed(context.pages):

        if pagina_aberta(aba):
            print("Outra aba foi localizada.")
            return aba

    # Se todas foram fechadas, cria uma nova.
    print("Nenhuma aba disponível. Criando nova página...")

    nova = context.new_page()

    if not pagina_aberta(nova):
        raise RuntimeError(
            "Não foi possível criar uma nova aba no Chrome."
        )

    return nova


def abrir_qlik(context, page):

    print("\nAbrindo endereço do QlikView...")

    page = obter_pagina_ativa(context, page)

    try:

        page.goto(
            URL,
            wait_until="domcontentloaded",
            timeout=120000
        )

    except Exception as erro:

        print("\nFalha durante a abertura do QlikView:")
        print(erro)

        print("\nVerificando abas abertas...")

        for i, aba in enumerate(context.pages):

            try:
                if not aba.is_closed():
                    print(f"Aba {i}: {aba.url}")
                else:
                    print(f"Aba {i}: fechada")

            except Exception:
                print(f"Aba {i}: indisponível")

        # Tenta recuperar a navegação uma única vez.
        page = obter_pagina_ativa(context)

        print("Tentando abrir o QlikView novamente...")

        page.goto(
            URL,
            wait_until="domcontentloaded",
            timeout=120000
        )

    page = obter_pagina_ativa(context, page)

    if not pagina_aberta(page):
        raise RuntimeError(
            "O Chrome fechou a página durante a abertura do QlikView."
        )

    print("Página do QlikView aberta.")

    return page


# ============================================================
# LOGIN AUTOMÁTICO
# ============================================================

def primeiro_visivel(frame, seletor):

    achados = frame.locator(seletor)

    for i in range(achados.count()):
        if achados.nth(i).is_visible():
            return achados.nth(i)

    return None


def painel_carregado(page):

    for frame in page.frames:
        try:
            alvo = frame.get_by_text(re.compile("Atualizado em", re.I))
            if alvo.count() > 0 and alvo.first.is_visible():
                return True
        except Exception:
            pass

    return False


def preencher_formulario(page):
    """Procura o login na página e nos frames. Retorna True se enviou."""

    for frame in page.frames:

        try:
            senha = primeiro_visivel(frame, "input[type='password']")

            if senha is None:
                continue

            # Campo de usuário: o último campo de texto ANTES da senha.
            anteriores = senha.locator(
                "xpath=preceding::input[not(@type) or @type='text' "
                "or @type='email' or @type='TEXT']"
            )

            usuario = None

            for i in reversed(range(anteriores.count())):
                if anteriores.nth(i).is_visible():
                    usuario = anteriores.nth(i)
                    break

            if usuario is None:
                continue

            print("Tela de login identificada. Preenchendo...")

            # Digita tecla a tecla: algumas telas ignoram o fill().
            for campo, texto in ((usuario, USUARIO), (senha, SENHA)):
                campo.click()
                campo.fill("")
                campo.press_sequentially(texto, delay=40)

            senha.press("Enter")
            page.wait_for_timeout(5000)

            # Se o Enter não enviou, clica no botão de entrada.
            try:
                if senha.is_visible():
                    botao = primeiro_visivel(
                        frame,
                        "input[type='submit'], button[type='submit'], "
                        "input[type='button'][value*='ntrar' i], "
                        "input[type='button'][value*='Log' i], "
                        "button:has-text('Entrar'), button:has-text('Login')"
                    )
                    if botao is not None:
                        botao.click()
            except Exception:
                pass  # A página mudou: o envio funcionou.

            return True

        except Exception as erro:
            print("Aviso ao preencher o login:", str(erro).splitlines()[0])

    return False


def fazer_login(context, page):

    print("\nVerificando autenticação do QlikView...")

    enviado = False
    limite = time.time() + 120

    while time.time() < limite:

        page = obter_pagina_ativa(context, page)

        if painel_carregado(page):
            print("Autenticado.")
            return page

        # Envia uma única vez, para não bloquear o usuário.
        if not enviado:
            enviado = preencher_formulario(page)

        page.wait_for_timeout(1000)

    raise RuntimeError(
        "Login não confirmado em 120 segundos. "
        + ("O formulário foi enviado: confira usuário e senha no .env. "
           if enviado else
           "Nenhum formulário de login foi encontrado. ")
        + "Veja o arquivo erro.png."
    )


# ============================================================
# IDENTIFICAÇÃO DOS ELEMENTOS
# ============================================================

def mais_baixo(page, texto):

    achados = page.get_by_text(
        texto,
        exact=True
    )

    caixas = []

    for i in range(achados.count()):

        caixa = achados.nth(i).bounding_box()

        if caixa:
            caixas.append(caixa)

    if not caixas:
        raise RuntimeError(
            f"Não encontrei '{texto}' na tela."
        )

    return max(
        caixas,
        key=lambda caixa: caixa["y"]
    )


def esperar_qlik(page, segundos=6):

    page.wait_for_timeout(
        segundos * 1000
    )


# ============================================================
# SELEÇÃO DO MÊS
# ============================================================

def celulas_visiveis(page, texto):
    """Elementos visíveis com esse texto, de cima para baixo."""

    achados = page.get_by_text(texto, exact=True)
    caixas = []

    for i in range(achados.count()):
        caixa = achados.nth(i).bounding_box()
        if caixa:
            caixas.append((caixa["y"], i, achados.nth(i)))

    return [elemento for _, _, elemento in sorted(caixas, key=lambda c: c[:2])]


def selecionar_mes(page, mes):
    """Clica no mês da barra superior e confere se a tabela mudou."""

    # Um mês diferente do desejado, para conferir o resultado.
    outro = "jan" if mes != "jan" else "fev"

    for tentativa in range(1, 4):

        try:
            botao = celulas_visiveis(page, mes)[0]
            botao.scroll_into_view_if_needed()
            caixa = botao.bounding_box()

            # Clique com o mouse real, como o usuário faz.
            page.mouse.move(
                caixa["x"] + caixa["width"] / 2,
                caixa["y"] + caixa["height"] / 2
            )
            page.mouse.down()
            page.wait_for_timeout(150)
            page.mouse.up()

            esperar_qlik(page, 10)

            # Filtrado: o outro mês aparece só no botão, não na tabela.
            if len(celulas_visiveis(page, outro)) <= 1:
                print(f"Mês filtrado no painel: {mes}")
                return

        except Exception as erro:
            print("Aviso:", str(erro).splitlines()[0])

        print(f"Tentativa {tentativa}: o filtro de '{mes}' não pegou.")

    print(
        "AVISO: o painel não foi filtrado. "
        "O mês será filtrado nos dados."
    )


# ============================================================
# DOWNLOAD DO EXCEL
# ============================================================

def baixar(context, page, mes):

    print("\n1/3 Abrindo o QlikView...")

    page = abrir_qlik(context, page)

    esperar_qlik(page, 5)

    page = fazer_login(context, page)

    page = obter_pagina_ativa(context, page)

    # Confirma que o painel terminou de carregar.
    page.get_by_text(
        re.compile("Atualizado em", re.I)
    ).first.wait_for(timeout=120000)

    atualizado = (
        page.get_by_text(
            re.compile("Atualizado em", re.I)
        ).first.locator("..").inner_text()
    )

    print(
        "Atualização:",
        " ".join(atualizado.split())[:100]
    )

    # --------------------------------------------------------
    # BOOKMARK
    # --------------------------------------------------------

    print(f"\n2/3 Selecionando bookmark: {BOOKMARK}")

    lista = page.locator("select").filter(
        has=page.locator(
            "option",
            has_text=BOOKMARK
        )
    )

    if lista.count() == 0:

        raise RuntimeError(
            f"Bookmark '{BOOKMARK}' não encontrado."
        )

    lista.first.select_option(
        label=BOOKMARK
    )

    esperar_qlik(page, 10)

    # --------------------------------------------------------
    # MÊS
    # --------------------------------------------------------

    selecionar_mes(page, mes)

    # --------------------------------------------------------
    # EXPORTAÇÃO
    # --------------------------------------------------------

    print("\n3/3 Exportando tabela para Excel...")

    baixados = []

    def registrar_download(download):

        baixados.append(download)

        print(
            "Download identificado:",
            download.suggested_filename
        )

    page.on(
        "download",
        registrar_download
    )

    def monitorar_nova_pagina(nova):

        nova.on(
            "download",
            registrar_download
        )

    context.on(
        "page",
        monitorar_nova_pagina
    )

    alvo = mais_baixo(
        page,
        "Pagamento RP"
    )

    page.mouse.click(
        alvo["x"] + 10,
        alvo["y"] + 40,
        button="right"
    )

    page.get_by_text(
        re.compile(
            "Send to Excel|Enviar para (o )?Excel",
            re.I
        )
    ).first.click(
        timeout=30000
    )

    limite = time.time() + 300

    while not baixados and time.time() < limite:

        page.wait_for_timeout(1000)

    if not baixados:

        raise RuntimeError(
            "O Excel não foi baixado em 5 minutos."
        )

    DOWNLOADS.mkdir(
        parents=True,
        exist_ok=True
    )

    agora = datetime.datetime.now()

    # Preserva a extensão original do QlikView.
    nome_original = baixados[0].suggested_filename

    extensao = Path(nome_original).suffix.lower()

    if not extensao:

        raise RuntimeError(
            "O QlikView não informou a extensão do arquivo."
        )

    destino = DOWNLOADS / (
        f"qlik_{mes}_{agora:%Y-%m-%d_%Hh%M}{extensao}"
    )

    baixados[0].save_as(destino)

    if not destino.exists() or destino.stat().st_size == 0:

        raise RuntimeError(
            "O arquivo foi criado, mas está vazio."
        )

    print(f"\nDownload concluído: {destino}")
    print(f"Extensão original: {extensao}")

    return destino


# ============================================================
# TRATAMENTO DOS DADOS
# ============================================================

def normalizar(texto):

    texto = unicodedata.normalize("NFKD", str(texto))
    texto = "".join(c for c in texto if not unicodedata.combining(c))

    return " ".join(texto.replace("_", " ").split()).lower()


def vazio(valor):

    return (
        valor is None
        or (not isinstance(valor, str) and pd.isna(valor))
        or str(valor).strip() in ("", "-")
    )


def numero(valor):

    if vazio(valor):
        return 0.0

    if isinstance(valor, numbers.Number):
        return float(valor)

    texto = str(valor).replace("R$", "").replace("\xa0", "").replace(" ", "")

    negativo = texto.startswith("(") and texto.endswith(")")
    texto = texto.strip("()")

    if "," in texto:
        texto = texto.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"-?\d{1,3}(\.\d{3})+", texto):
        texto = texto.replace(".", "")

    resultado = float(texto)  # texto inválido interrompe o processo

    return -resultado if negativo else resultado


def data(valor):

    if vazio(valor):
        return None

    if isinstance(valor, datetime.datetime):
        return valor

    if isinstance(valor, numbers.Number):  # número de série do Excel
        return datetime.datetime(1899, 12, 30) + datetime.timedelta(float(valor))

    texto = str(valor).strip()

    for formato in (
        "%d/%m/%Y", "%d/%m/%y", "%Y-%m-%d",
        "%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M",
        "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S",
    ):
        try:
            return datetime.datetime.strptime(texto, formato)
        except ValueError:
            pass

    raise RuntimeError(f"Data em formato não reconhecido: {texto!r}")


def ler_exportacao(arquivo):

    # dtype=object preserva códigos e documentos como vieram.
    bruto = pd.read_excel(arquivo, header=None, dtype=object)

    for indice, linha in bruto.iterrows():

        nomes = [normalizar(v) if not vazio(v) else "" for v in linha]

        if "pagamento" in nomes:

            tabela = bruto.iloc[indice + 1:].copy()
            tabela.columns = [
                str(v).strip() if not vazio(v) else f"sem_nome_{i}"
                for i, v in enumerate(linha)
            ]

            return tabela.reset_index(drop=True)

    raise RuntimeError("Não encontrei o cabeçalho com a coluna 'Pagamento'.")


def tratar(arquivo, mes):

    print("\nTratando os dados...")

    tabela = ler_exportacao(arquivo)

    colunas = {normalizar(c): c for c in tabela.columns}

    def coluna(nome):
        chave = normalizar(nome)
        if chave not in colunas:
            raise RuntimeError(
                f"Coluna '{nome}' não encontrada. "
                f"Colunas do arquivo: {list(tabela.columns)}"
            )
        return colunas[chave]

    pagamento = coluna("Pagamento")
    pagamento_rp = coluna("Pagamento RP")
    data_pagamento = coluna("Data Pagamento")
    data_rp = coluna("Data RP")
    coluna_mes = coluna("Mês")

    # 1) Excluir a linha 02 da planilha (primeira linha após o cabeçalho).
    if tabela.empty:
        raise RuntimeError("A exportação veio sem dados.")

    print(
        "Linha 2 excluída:",
        [v for v in tabela.iloc[0] if not vazio(v)][:6]
    )

    # Confere se a linha 2 é mesmo a de totais (só avisa, não interrompe).
    try:
        primeira = tabela.iloc[0]
        resto = tabela.iloc[1:]
        total_linha = numero(primeira[pagamento]) + numero(primeira[pagamento_rp])
        soma_resto = (
            resto[pagamento].map(numero).sum()
            + resto[pagamento_rp].map(numero).sum()
        )
        if abs(total_linha - soma_resto) > 0.05:
            print(
                f"AVISO: a linha 2 ({total_linha:,.2f}) não bate com a soma "
                f"das demais ({soma_resto:,.2f}). Confira se ela é mesmo "
                "a linha de totais."
            )
        else:
            print("Linha 2 confere com o total das demais.")
    except Exception as erro:
        print("AVISO: não foi possível conferir a linha 2:", erro)

    tabela = tabela.iloc[1:].copy()
    tabela = tabela[~tabela.apply(lambda l: all(map(vazio, l)), axis=1)]

    # 2) Manter somente o mês desejado (a exportação traz o ano todo).
    if Path(arquivo).suffix.lower() == ".xls" and len(tabela) >= 65000:
        raise RuntimeError(
            "A exportação atingiu o limite de linhas do .xls "
            "e pode estar incompleta."
        )

    esperados = {normalizar(v) for v in MESES_EQUIVALENTES[mes]}
    numero_mes = MESES.index(mes) + 1
    esperados |= {str(numero_mes), f"{numero_mes:02d}"}

    do_mes = tabela[coluna_mes].map(
        lambda v: not vazio(v) and normalizar(v) in esperados
    )

    print(f"Linhas do mês {mes}: {int(do_mes.sum())} de {len(tabela)}")

    if not do_mes.any():
        raise RuntimeError(f"Nenhuma linha do mês {mes} na exportação.")

    tabela = tabela[do_mes].copy()

    # 3) Excluir linhas com pagamento negativo (normal ou RP).
    valor = tabela[pagamento].map(numero)
    valor_rp = tabela[pagamento_rp].map(numero)

    negativas = (valor < 0) | (valor_rp < 0)
    print("Linhas negativas excluídas:", int(negativas.sum()))

    tabela = tabela[~negativas].copy()
    valor = valor[~negativas]
    valor_rp = valor_rp[~negativas]

    # 4) Juntar os RP positivos em Pagamento e Data Pagamento.
    tem_rp = valor_rp > 0
    ambos = tem_rp & (valor > 0)

    datas = tabela[data_pagamento].map(data).astype(object)
    datas_rp = tabela[data_rp].map(data).astype(object)

    usar_data_rp = tem_rp & (datas.isna() | (valor <= 0))
    datas[usar_data_rp] = datas_rp[usar_data_rp]

    total = (valor + valor_rp).round(2)

    tabela[pagamento] = total
    tabela[data_pagamento] = datas

    print("Linhas com RP incorporado:", int(tem_rp.sum()))

    if ambos.any():
        print(
            f"AVISO: {int(ambos.sum())} linha(s) tinham Pagamento e RP. "
            "Os valores foram somados e a Data Pagamento foi mantida."
        )

    # 5) Excluir Data RP, Pagamento RP e Mês.
    tabela = tabela.drop(columns=[data_rp, pagamento_rp, coluna_mes])

    # 6) Salvar o arquivo tratado (o original é preservado).
    TRATADOS.mkdir(parents=True, exist_ok=True)

    agora = datetime.datetime.now()
    destino = TRATADOS / f"base_{mes}_{agora:%Y-%m-%d_%Hh%M}.xlsx"

    with pd.ExcelWriter(destino, engine="openpyxl") as escritor:

        tabela.to_excel(escritor, index=False, sheet_name="Base")

        for linha in escritor.sheets["Base"].iter_rows(min_row=2):
            for celula in linha:
                if isinstance(celula.value, datetime.datetime):
                    celula.number_format = "DD/MM/YYYY"
                elif isinstance(celula.value, float):
                    celula.number_format = "#,##0.00"

    print(f"Arquivo tratado: {destino} ({len(tabela)} linhas)")

    return destino


# ============================================================
# ENVIO PARA A BASE (GOOGLE SHEETS)
# ============================================================

def montar_linhas(tabela, cabecalho):
    """Ordena as colunas como na base. Falha se faltar alguma."""

    colunas = {normalizar(c).rstrip("."): c for c in tabela.columns}
    escolhidas, faltando = [], []

    for titulo in cabecalho:

        nome = normalizar(titulo).rstrip(".")
        opcoes = [nome] + APELIDOS.get(nome, [])
        achada = next((colunas[n] for n in opcoes if n in colunas), None)

        if achada is None:
            faltando.append(titulo)
        else:
            escolhidas.append(achada)

    if faltando:
        raise RuntimeError(
            f"NADA foi apagado. A base tem colunas que o QlikView não "
            f"trouxe: {faltando}. Colunas disponíveis: {list(tabela.columns)}"
        )

    def celula(valor):
        if vazio(valor):
            return ""
        if isinstance(valor, datetime.datetime):
            return (valor - datetime.datetime(1899, 12, 30)).days
        if isinstance(valor, numbers.Number):
            return float(valor)
        return str(valor)

    return [
        [celula(v) for v in linha]
        for linha in tabela[escolhidas].itertuples(index=False, name=None)
    ]


def enviar(arquivo):

    import json
    import gspread
    from gspread.utils import rowcol_to_a1

    print("\nEnviando para a base...")

    if GOOGLE_CREDENTIALS_JSON:
        try:
            informacoes = json.loads(GOOGLE_CREDENTIALS_JSON)
        except json.JSONDecodeError as erro:
            raise RuntimeError(
                "O Secret GOOGLE_CREDENTIALS_JSON n?o cont?m um JSON v?lido."
            ) from erro

        if not isinstance(informacoes, dict):
            raise RuntimeError(
                "As credenciais do Google precisam ser um objeto JSON."
            )

        email = informacoes.get("client_email")

        if not email:
            raise RuntimeError(
                "O JSON do Google n?o cont?m o campo client_email."
            )

        cliente = gspread.service_account_from_dict(informacoes)
        print("Autentica??o Google: vari?vel de ambiente.")

    elif CREDENCIAL.is_file():
        informacoes = json.loads(
            CREDENCIAL.read_text(encoding="utf-8")
        )
        email = informacoes.get("client_email")

        cliente = gspread.service_account(
            filename=CREDENCIAL
        )
        print("Autentica??o Google: arquivo local.")

    else:
        raise RuntimeError(
            "Credenciais do Google n?o encontradas. "
            "Configure GOOGLE_CREDENTIALS_JSON no ambiente "
            "ou disponibilize o arquivo local."
        )

    print("Conta de servi?o:", email)

    try:
        planilha = cliente.open_by_key(PLANILHA_ID)
    except gspread.exceptions.SpreadsheetNotFound:
        raise RuntimeError(
            "A planilha não foi encontrada ou não está compartilhada com a "
            f"conta de serviço. Compartilhe como Editor com: {email}"
        )
    except gspread.exceptions.APIError as erro:
        raise RuntimeError(f"O Google recusou o acesso à planilha: {erro}")

    try:
        aba = planilha.get_worksheet_by_id(ABA_ID)
    except gspread.exceptions.WorksheetNotFound:
        abas = [(a.title, a.id) for a in planilha.worksheets()]
        raise RuntimeError(
            f"Não achei a aba com gid {ABA_ID}. Abas da planilha: {abas}"
        )

    cabecalho = aba.row_values(1)
    print(f"Planilha: {planilha.title} | Aba: {aba.title} (gid {aba.id})")
    print(f"Colunas na base ({len(cabecalho)}): {cabecalho}")

    tabela = pd.read_excel(arquivo, dtype=object)
    linhas = montar_linhas(tabela, cabecalho)

    if not linhas:
        raise RuntimeError("Sem linhas para enviar. NADA foi apagado.")

    # Cópia de segurança do que está na base.
    antigos = aba.get_all_values()
    agora = datetime.datetime.now()
    copia = DOWNLOADS / f"backup_base_{agora:%Y-%m-%d_%Hh%M%S}.xlsx"
    DOWNLOADS.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(antigos).to_excel(copia, index=False, header=False)
    print("Cópia de segurança:", copia)

    ultima = len(linhas) + 1

    if ultima > aba.row_count:
        aba.add_rows(ultima - aba.row_count)

    # Grava a partir da linha 2. O cabeçalho não é alterado.
    # Envia em lotes para não estourar o limite de tamanho da requisição.
    lote_tamanho = 5000

    for inicio in range(0, len(linhas), lote_tamanho):
        lote = linhas[inicio:inicio + lote_tamanho]
        aba.update(
            values=lote,
            range_name=f"A{inicio + 2}",
            value_input_option="RAW"
        )
        print(f"Enviadas {inicio + len(lote)} de {len(linhas)} linhas...")

    # Só depois apaga o que sobrou dos dados antigos.
    if aba.row_count > ultima:
        fim = rowcol_to_a1(aba.row_count, len(cabecalho))
        aba.batch_clear([f"A{ultima + 1}:{fim}"])

    for indice, titulo in enumerate(cabecalho, start=1):
        if normalizar(titulo).startswith("data"):
            letra = rowcol_to_a1(1, indice)[:-1]
            aba.format(
                f"{letra}2:{letra}{ultima}",
                {"numberFormat": {"type": "DATE", "pattern": "dd/mm/yyyy"}}
            )

    print(f"Base atualizada: {len(linhas)} linhas.")


# ============================================================
# EXECUÇÃO PRINCIPAL
# ============================================================

def main():

    sys.stdout.reconfigure(encoding="utf-8")

    print("=" * 60)
    print("AUTOMAÇÃO DE PAGAMENTOS - QLIKVIEW")
    print("=" * 60)

    print("\nVerificando configurações...")

    print("Pasta do script:", PASTA)
    print("Arquivo .env encontrado:", ARQUIVO_ENV.exists())
    print("Usuário carregado:", bool(USUARIO))
    print("Senha carregada:", bool(SENHA))

    if len(sys.argv) <= 2 and (not USUARIO or not SENHA):

        raise RuntimeError(
            "Usuario ou senha do QlikView nao configurados. "
            "Configure QLIK_USUARIO e QLIK_SENHA nas variaveis de ambiente ou no .env local."
        )

    DOWNLOADS.mkdir(
        parents=True,
        exist_ok=True
    )

    PERFIL.mkdir(
        parents=True,
        exist_ok=True
    )

    mes = (
        sys.argv[1].lower()
        if len(sys.argv) > 1
        else MESES[datetime.date.today().month - 1]
    )

    if mes not in MESES:
        raise RuntimeError(f"Mês inválido: {mes}. Use: {', '.join(MESES)}")

    if len(sys.argv) > 2:
        enviar(tratar(Path(sys.argv[2]), mes))
        return

    print(f"\nMês de referência: {mes}")
    print("Iniciando navegador...")

    with sync_playwright() as p:

        context = None
        page = None

        try:

            context = p.chromium.launch_persistent_context(
                str(PERFIL),
                headless=True,
                chromium_sandbox=False,
                accept_downloads=True,
                viewport={"width": 1920, "height": 1080},
                # Cobre o login pela janela do próprio navegador.
                http_credentials={
                    "username": USUARIO,
                    "password": SENHA,
                    "origin": ORIGEM
                },
                args=["--start-maximized"]
            )

            page = (
                context.pages[0]
                if context.pages
                else context.new_page()
            )

            # Monitora abertura e fechamento das abas.
            context.on(
                "page",
                lambda nova: print(
                    "\nNova aba aberta:",
                    nova.url
                )
            )

            page.on(
                "close",
                lambda: print(
                    "\nAVISO: a aba principal foi fechada."
                )
            )

            arquivo = baixar(
                context,
                page,
                mes
            )

            arquivo = tratar(
                arquivo,
                mes
            )

            enviar(arquivo)

            print("\n" + "=" * 60)
            print("PROCESSO CONCLUÍDO!")
            print(f"Arquivo: {arquivo}")
            print("=" * 60)

        except Exception as erro:

            print("\n" + "=" * 60)
            print("FALHA NA AUTOMAÇÃO")
            print("=" * 60)

            print(f"\nErro ({type(erro).__name__}): {erro}")

            if context is not None:

                print("\nAbas disponíveis no momento do erro:")

                try:

                    for i, aba in enumerate(context.pages):

                        if pagina_aberta(aba):
                            print(f"Aba {i}: {aba.url}")
                        else:
                            print(f"Aba {i}: fechada")

                except Exception as erro_abas:

                    print(
                        "Não foi possível consultar as abas:",
                        erro_abas
                    )

            if context is not None and context.pages:

                page = context.pages[-1]

            if pagina_aberta(page):

                try:

                    screenshot = PASTA / "erro.png"

                    page.screenshot(
                        path=str(screenshot),
                        full_page=True
                    )

                    print(
                        f"Captura salva em: {screenshot}"
                    )

                except Exception as erro_print:

                    print(
                        "Não foi possível salvar a captura:",
                        erro_print
                    )

            raise

        finally:

            if context is not None:

                try:

                    context.close()

                except Exception as erro_fechamento:

                    print(
                        "Aviso ao fechar navegador:",
                        erro_fechamento
                    )


# ============================================================
# INICIALIZAÇÃO
# ============================================================

if __name__ == "__main__":

    try:

        main()

    except Exception as erro:

        print(f"\nERRO FINAL ({type(erro).__name__}): {erro}")

        sys.exit(1)