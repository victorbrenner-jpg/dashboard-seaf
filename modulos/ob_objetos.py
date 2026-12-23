"""Tela Pagamentos (OB): valor pago por objeto, com detalhe por fonte e grupo.

Lista expansível com busca. Os valores seguem os filtros já aplicados na tela.
"""
import json

import streamlit.components.v1 as components


def _objetos(df):
    return (df["OBJETO"].fillna("").astype(str).str.strip()
            .replace({"": "NÃO INFORMADO", "nan": "NÃO INFORMADO"}))


def aplicar_clique(df):
    """A tabela não filtra mais a tela; mantida porque o app.py a chama."""
    return df


def montar(df):
    """Soma Valor_Limpo por objeto, fonte e grupo; objetos de maior total primeiro."""
    dados = df.assign(Objeto=_objetos(df),
                      Fonte=df["Fonte_Tratada"].fillna("NÃO INFORMADO").astype(str),
                      Grupo=df["Grupo_Tratado"].fillna("NÃO INFORMADO").astype(str))
    linhas = dados.groupby(["Objeto", "Fonte", "Grupo"], as_index=False)["Valor_Limpo"].sum()
    linhas["Total_Objeto"] = linhas.groupby("Objeto")["Valor_Limpo"].transform("sum")
    return linhas.sort_values(["Total_Objeto", "Objeto", "Fonte", "Grupo"],
                              ascending=[False, True, True, True])


def dados_da_lista(df):
    """Um dicionário por objeto, na ordem de exibição."""
    lista = []
    for nome, grupo in montar(df).groupby("Objeto", sort=False):
        codigo, separador, descricao = nome.partition(" - ")
        if not (separador and codigo.strip().isdigit()):
            codigo, descricao = "", nome
        lista.append({
            "codigo": codigo.strip(), "descricao": descricao.strip(),
            "total": round(float(grupo["Valor_Limpo"].sum()), 2),
            "itens": [{"fonte": r.Fonte, "grupo": r.Grupo, "valor": round(float(r.Valor_Limpo), 2)}
                      for r in grupo.itertuples()],
        })
    return lista


MODELO = r"""<!DOCTYPE html><html><head><meta charset="utf-8"><style>
*{box-sizing:border-box}
body{margin:0;font-family:"Source Sans Pro","Segoe UI",Arial,sans-serif;color:#1e293b}
.card{border:1px solid #e2e8f0;border-radius:16px;padding:18px;background:#fff}
.topo{display:flex;gap:10px;align-items:center;justify-content:space-between;flex-wrap:wrap;margin-bottom:14px}
.ajuda{font-size:12px;color:#64748b}
.acoes{display:flex;gap:10px}
input{width:300px;padding:9px 12px;border:1px solid #e2e8f0;border-radius:12px;background:#f8fafc;font-size:13px;outline:none}
input:focus{border-color:#14b8a6;box-shadow:0 0 0 3px #14b8a633}
#todos{padding:8px 14px;border:1px solid #e2e8f0;border-radius:12px;background:#fff;font-weight:600;font-size:12px;cursor:pointer;color:#334155}
.quadro{border:1px solid #e2e8f0;border-radius:12px;overflow:hidden}
.grade{display:grid;grid-template-columns:7fr 2fr 3fr;align-items:center;padding:12px 16px}
.cab{background:#0B253A;color:#fff;font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:.05em}
#lista{max-height:540px;overflow:auto}
.obj{width:100%;border:0;border-bottom:1px solid #e2e8f0;background:#fff;text-align:left;cursor:pointer;font:inherit;color:inherit}
.obj:hover{background:#f8fafc}
.obj.aberto{background:#f0fdfa}
.nome{display:flex;align-items:center;gap:10px;font-weight:600;font-size:14px}
.seta{width:24px;height:24px;border-radius:6px;background:#f1f5f9;color:#64748b;display:inline-flex;align-items:center;justify-content:center;flex:none}
.aberto .seta{background:#ccfbf1;color:#115e59}
.cod{padding:2px 8px;border:1px solid #e2e8f0;border-radius:6px;background:#f1f5f9;font-size:12px;font-weight:700;flex:none}
.qtd{justify-self:center;font-size:11px;background:#f1f5f9;color:#475569;border-radius:99px;padding:3px 10px}
.total{text-align:right;font-weight:700;font-size:14px;font-variant-numeric:tabular-nums}
.det{background:#f8fafc;border-bottom:1px solid #e2e8f0;padding:12px 40px}
table{width:100%;border-collapse:collapse;font-size:12px;background:#fff;border:1px solid #e2e8f0}
th{background:#f1f5f9;color:#64748b;font-size:10px;text-transform:uppercase;text-align:left;padding:8px 12px}
td{padding:10px 12px;border-top:1px solid #f1f5f9}
.d{text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}
.gr{background:#f0fdfa;color:#115e59;border:1px solid #99f6e4;border-radius:4px;padding:2px 8px;font-size:11px;white-space:nowrap}
.vazio{padding:40px;text-align:center;color:#64748b;font-size:14px}
.rodape{display:flex;justify-content:space-between;background:#0f172a;color:#fff;padding:14px 16px;font-weight:700;font-size:14px}
#soma{color:#fdba74}
</style></head><body>
<div class="card">
<div class="topo"><span class="ajuda">Clique em um objeto para detalhar a composição por fonte de recurso e grupo de despesa</span>
<div class="acoes"><input id="busca" placeholder="Buscar objeto, fonte ou grupo..."><button id="todos" type="button"></button></div></div>
<div class="quadro"><div class="grade cab"><div>Objeto</div><div style="text-align:center">Fontes</div><div style="text-align:right">Total do objeto</div></div>
<div id="lista"></div><div class="rodape"><span id="rotulo"></span><span id="soma"></span></div></div></div>
<script>
const DADOS = __DADOS__;
const abertos = new Set(DADOS.length ? [0] : []);
const $ = id => document.getElementById(id);
const moeda = v => v.toLocaleString("pt-BR", {style:"currency", currency:"BRL"});
function el(tag, classe, texto){const e=document.createElement(tag); if(classe)e.className=classe; if(texto!==undefined)e.textContent=texto; return e;}
function filtrados(){
  const t=$("busca").value.trim().toLowerCase();
  return DADOS.map((o,i)=>[o,i]).filter(([o])=>!t ||
    (o.codigo+" - "+o.descricao).toLowerCase().includes(t) ||
    o.itens.some(x=>(x.fonte+" "+x.grupo).toLowerCase().includes(t)));
}
function detalhe(o){
  const caixa=el("div","det"), tab=el("table"), cab=el("tr");
  [["Fonte de recurso"],["Grupo de despesa"],["% obj.","d"],["Valor","d"]].forEach(([t,c])=>cab.append(el("th",c,t)));
  tab.append(cab);
  o.itens.forEach(x=>{
    const tr=el("tr"), g=el("td"); g.append(el("span","gr",x.grupo));
    const p=o.total>0 ? (x.valor/o.total*100).toFixed(1).replace(".",",")+"%" : "—";
    tr.append(el("td","",x.fonte), g, el("td","d",p), el("td","d",moeda(x.valor))); tab.append(tr);
  });
  caixa.append(tab); return caixa;
}
function desenhar(){
  const vis=filtrados(), lista=$("lista"), rolagem=lista.scrollTop; lista.textContent="";
  vis.forEach(([o,i])=>{
    const aberto=abertos.has(i), b=el("button","grade obj"+(aberto?" aberto":"")), nome=el("div","nome");
    b.type="button"; nome.append(el("span","seta",aberto?"▾":"▸"));
    if(o.codigo) nome.append(el("span","cod",o.codigo));
    nome.append(el("span","",o.descricao));
    const n=new Set(o.itens.map(x=>x.fonte)).size;
    b.append(nome, el("span","qtd",n+(n===1?" fonte":" fontes")), el("span","total",moeda(o.total)));
    b.onclick=()=>{abertos.has(i)?abertos.delete(i):abertos.add(i); desenhar();};
    lista.append(b); if(aberto) lista.append(detalhe(o));
  });
  if(!vis.length) lista.append(el("div","vazio","Nenhum registro encontrado."));
  lista.scrollTop=rolagem;
  $("todos").textContent = vis.length && vis.every(([,i])=>abertos.has(i)) ? "⇕ Recolher todos" : "⇕ Expandir todos";
  $("rotulo").textContent="TOTAL "+($("busca").value.trim()?"FILTRADO":"CONSOLIDADO")+" ("+vis.length+(vis.length===1?" objeto)":" objetos)");
  $("soma").textContent=moeda(vis.reduce((s,[o])=>s+o.total,0));
}
$("busca").oninput=desenhar;
$("todos").onclick=()=>{
  const vis=filtrados(), todos=vis.every(([,i])=>abertos.has(i));
  vis.forEach(([,i])=>todos?abertos.delete(i):abertos.add(i)); desenhar();
};
desenhar();
</script></body></html>"""


def gerar_html(df):
    # "<" escapado para nenhum texto da base conseguir fechar o <script>.
    dados = json.dumps(dados_da_lista(df), ensure_ascii=False).replace("<", "\\u003c")
    return MODELO.replace("__DADOS__", dados)


def renderizar(df, formatar=None):
    components.html(gerar_html(df), height=720, scrolling=True)
