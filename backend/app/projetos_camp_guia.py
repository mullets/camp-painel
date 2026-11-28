"""Projetos da CAMP · página guiada (CAMP-PROJ, 28/11/2026).

Rafael: "melhore muito o UX e UI, nunca fizemos um projeto e precisamos de toda facilidade possível para fazer".
- fases(): o passo a passo do projeto (Proposta → Admissibilidade e enquadramento → Captação → Execução → Prestação de contas → Encerrado);
  a fase vem da coluna projeto_camp.fase ou, vazia, da situação.
- guia(): o que fazer em cada fase (docs/rouanet/guia-fases.json, editável). O painel só guarda o que a equipe marcou (feita / não se aplica).
  O guia não cria regra: onde há regra, manda conferir na norma vigente e no SALIC.
- captacao(): meta (valor da proposta ou orçamento), captado (aportes registrados na lista + patrocínios ligados + entradas do projeto),
  confirmado, % e a contagem até o prazo de captação.
- proximos_passos(): UM próximo passo principal (com a ação que resolve) e até 3 secundários, a partir dos dados.
- CAMPOS: o que cada campo "a preencher" quer dizer e onde achar no SALIC (edição direto na página).
Nada é inventado: sem dado, o campo fica "a preencher".
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

GUIA_JSON = Path(__file__).resolve().parents[2] / "docs" / "rouanet" / "guia-fases.json"
FASE_DA_SITUACAO = {"planejamento": "proposta", "captacao": "captacao", "execucao": "execucao", "prestacao": "prestacao",
                    "concluido": "encerrado", "arquivado": "encerrado"}
SIT_GUIA = {"a_fazer": "A fazer", "feita": "Feito", "nao_se_aplica": "Não se aplica"}
SIT_CAPTACAO = {"a_contatar": "A contatar", "em_conversa": "Em conversa", "proposta_enviada": "Proposta enviada", "confirmado": "Confirmado",
                "recebido": "Recebido", "nao_vai": "Não vai apoiar"}
ABERTAS_CAPTACAO = ("a_contatar", "em_conversa", "proposta_enviada", "confirmado")

# o que cada campo quer dizer (edição na própria página) ----------------------------------------------------------
CAMPOS = {
    "objetivo_geral": {"rotulo": "Objetivo geral", "tipo": "texto_longo", "dica": "O que o projeto quer alcançar, em uma ou duas frases. Está na proposta do SALIC, em Objetivos."},
    "responsavel": {"rotulo": "Responsável", "tipo": "texto", "dica": "Quem responde pelo projeto na CAMP (o proponente ou quem ele indicar)."},
    "inicio": {"rotulo": "Início", "tipo": "data", "dica": "Quando o projeto começou de fato na CAMP (pode ser a data de envio da proposta)."},
    "fim": {"rotulo": "Fim", "tipo": "data", "dica": "Quando o projeto deve terminar, com a prestação de contas entregue."},
    "prazo_captacao": {"rotulo": "Prazo de captação", "tipo": "data", "dica": "A data-limite para captar recursos, que aparece no SALIC depois da autorização para captar. O painel avisa 30 dias antes."},
    "prazo_execucao": {"rotulo": "Fim da execução", "tipo": "data", "dica": "Até quando o projeto pode ser executado, conforme o SALIC."},
    "prazo_prestacao": {"rotulo": "Prestação de contas", "tipo": "data", "dica": "A data-limite para entregar a prestação de contas, conforme o SALIC e a norma vigente."},
    "inicio_execucao": {"rotulo": "Início da execução", "tipo": "data", "dica": "Quando a execução começa (depois que a captação libera a movimentação). Com ela, as etapas do cronograma ganham datas."},
    "codigo_externo": {"rotulo": "Código", "tipo": "texto", "dica": "O número do projeto (PRONAC) ou do edital."},
    "locais": {"rotulo": "Locais", "tipo": "texto", "dica": "Cidades onde o projeto acontece, como na proposta."},
}
CAMPO_DE_FALTA = {"Objetivo geral": "objetivo_geral", "Responsável": "responsavel", "Início e fim": "inicio", "Prazo de captação": "prazo_captacao",
                  "Fim da execução": "prazo_execucao", "Prestação de contas": "prazo_prestacao", "Início da execução": "inicio_execucao"}
# qual campo importa em qual fase (o resto não vira "próximo passo" antes da hora)
CAMPOS_DA_FASE = {"proposta": ("objetivo_geral", "responsavel", "inicio"), "admissibilidade": ("objetivo_geral", "responsavel"),
                  "captacao": ("prazo_captacao", "responsavel", "objetivo_geral"), "execucao": ("inicio_execucao", "prazo_execucao", "prazo_prestacao"),
                  "prestacao": ("prazo_prestacao",), "encerrado": ()}


def _r2(v) -> float:
    try:
        return round(float(v or 0), 2)
    except (TypeError, ValueError):
        return 0.0


def carregar_guia() -> dict:
    try:
        g = json.loads(GUIA_JSON.read_text(encoding="utf-8"))
        if isinstance(g.get("fases"), list) and g["fases"]:
            return g
    except (OSError, ValueError):
        pass
    return {"versao": 0, "fases": [{"chave": k, "nome": n, "situacao": s, "resumo": "", "itens": []} for k, n, s in (
        ("proposta", "Proposta", "planejamento"), ("admissibilidade", "Admissibilidade e enquadramento", "planejamento"), ("captacao", "Captação", "captacao"),
        ("execucao", "Execução", "execucao"), ("prestacao", "Prestação de contas", "prestacao"), ("encerrado", "Encerrado", "concluido"))]}


def chaves_fase() -> list[str]:
    return [f["chave"] for f in carregar_guia()["fases"]]


def fase_atual(p) -> str:
    f = (p["fase"] if "fase" in p.keys() else None) or ""
    if f in chaves_fase():
        return f
    return FASE_DA_SITUACAO.get(p["situacao"], "proposta")


def _marcados(con, pid: int) -> dict[str, dict]:
    try:
        return {r["chave"]: {"situacao": r["situacao"], "tarefa_id": r["tarefa_id"], "alterado_em": r["alterado_em"], "alterado_por": r["alterado_por"] or ""}
                for r in con.execute("SELECT * FROM projeto_camp_guia WHERE projeto_id=?", (pid,))}
    except Exception:  # noqa: BLE001  (banco sem a migração 269)
        return {}


def _feito_automatico(item: dict, p, captacao: dict | None, obrig: list[dict]) -> bool:
    """Item que o próprio dado já resolve (campo preenchido, lista de patrocinadores começada, conta ligada)."""
    onde = item.get("onde") or {}
    if onde.get("tipo") == "campo" and onde.get("alvo") in p.keys() and p[onde["alvo"]]:
        return True
    k = item["chave"]
    if k == "cap_conta" and p["conta_id"]:
        return True
    if k == "cap_lista" and captacao and captacao["potenciais"]:
        return True
    if k == "adm_enquadramento" and "enquadramento" in p.keys() and p["enquadramento"]:
        return True
    if k == "proposta_documentos" and obrig:
        docs = [o for o in obrig if o["grupo"] == "Documentos enviados ao SALIC"]
        if docs and all(o["situacao"] in ("feita", "nao_se_aplica") for o in docs):
            return True
    return False


def _data_marco(fase: dict, etapas: list[dict]) -> str:
    alvo = (fase.get("marco") or "").lower()
    if not alvo:
        return ""
    for e in etapas:
        if e["marco"] and alvo in e["nome"].lower() and e["situacao"] == "feita":
            return e["feita_em"][:10] if e["feita_em"] else (e["prazo"] or "")
    return ""


def fases(p, etapas: list[dict]) -> dict:
    g, atual = carregar_guia(), fase_atual(p)
    ks = [f["chave"] for f in g["fases"]]
    i = ks.index(atual) if atual in ks else 0
    out = []
    for n, f in enumerate(g["fases"]):
        out.append({"chave": f["chave"], "nome": f["nome"], "resumo": f.get("resumo", ""), "estado": "feita" if n < i else "atual" if n == i else "futura",
                    "data": _data_marco(f, etapas) if n < i else ""})
    prox = g["fases"][i + 1] if i + 1 < len(g["fases"]) else None
    return {"atual": atual, "indice": i, "lista": out, "proxima": {"chave": prox["chave"], "nome": prox["nome"]} if prox else None}


def guia(con, p, captacao: dict | None, obrig: list[dict]) -> dict:
    g, marc = carregar_guia(), _marcados(con, p["id"])
    atual = fase_atual(p)
    out = []
    for f in g["fases"]:
        itens = []
        for it in f.get("itens", []):
            m = marc.get(it["chave"]) or {}
            auto = _feito_automatico(it, p, captacao, obrig)
            sit = m.get("situacao") or ("feita" if auto else "a_fazer")
            itens.append({"chave": it["chave"], "titulo": it["titulo"], "explicacao": it.get("explicacao", ""), "onde": it.get("onde") or {},
                          "confira": bool(it.get("confira")), "situacao": sit, "automatico": auto and not m.get("situacao"),
                          "tarefa_id": m.get("tarefa_id"), "alterado_por": m.get("alterado_por", "")})
        feitos = sum(1 for x in itens if x["situacao"] in ("feita", "nao_se_aplica"))
        out.append({"chave": f["chave"], "nome": f["nome"], "resumo": f.get("resumo", ""), "itens": itens, "feitos": feitos, "total": len(itens),
                    "atual": f["chave"] == atual})
    return {"versao": g.get("versao", 0), "nota": g.get("nota", ""), "fases": out, "atual": atual}


def lista_captacao(con, pid: int) -> list[dict]:
    try:
        rows = con.execute("SELECT * FROM projeto_camp_captacao WHERE projeto_id=? AND apagado_em IS NULL ORDER BY "
                           "CASE situacao WHEN 'recebido' THEN 0 WHEN 'confirmado' THEN 1 WHEN 'proposta_enviada' THEN 2 WHEN 'em_conversa' THEN 3 "
                           "WHEN 'a_contatar' THEN 4 ELSE 5 END, id", (pid,)).fetchall()
    except Exception:  # noqa: BLE001
        return []
    return [{"id": r["id"], "empresa": r["empresa"], "contato": r["contato"] or "", "situacao": r["situacao"],
             "situacao_nome": SIT_CAPTACAO.get(r["situacao"], r["situacao"]), "valor_previsto": _r2(r["valor_previsto"]) if r["valor_previsto"] is not None else None,
             "valor_confirmado": _r2(r["valor_confirmado"]) if r["valor_confirmado"] is not None else None,
             "valor_recebido": _r2(r["valor_recebido"]) if r["valor_recebido"] is not None else None, "proximo_passo": r["proximo_passo"] or "",
             "proximo_em": r["proximo_em"] or "", "nota": r["nota"] or "", "patrocinio_site_id": r["patrocinio_site_id"]} for r in rows]


def captacao(con, p, orc_total_previsto: float, patrocinios: list[dict], receitas: list[dict], ref: date) -> dict:
    lista = lista_captacao(con, p["id"])
    ligados = {x["site_id"] for x in patrocinios}
    # um potencial que virou proposta em Patrocínios e está ligado ao projeto conta lá (não soma duas vezes)
    rec_lista = _r2(sum(x["valor_recebido"] or 0 for x in lista if not (x["patrocinio_site_id"] and x["patrocinio_site_id"] in ligados)))
    rec_pat = _r2(sum(x["valor_pago"] for x in patrocinios))
    rec_ent = _r2(sum(r["valor"] for r in receitas))
    captado = _r2(rec_lista + rec_pat + rec_ent)
    confirmado = _r2(sum((x["valor_confirmado"] or 0) - (x["valor_recebido"] or 0) for x in lista if x["situacao"] == "confirmado"))
    em_conversa = _r2(sum(x["valor_previsto"] or 0 for x in lista if x["situacao"] in ("em_conversa", "proposta_enviada")))
    meta = _r2(p["valor_proposta"] if "valor_proposta" in p.keys() and p["valor_proposta"] else orc_total_previsto)
    dias = None
    if p["prazo_captacao"]:
        try:
            dias = (date.fromisoformat(p["prazo_captacao"][:10]) - ref).days
        except ValueError:
            dias = None
    return {"meta": meta, "captado": captado, "confirmado": max(confirmado, 0.0), "em_conversa": em_conversa, "falta": _r2(max(meta - captado, 0)),
            "pct": round(captado / meta, 4) if meta else None, "prazo": p["prazo_captacao"] or "", "dias": dias, "lista": lista,
            "potenciais": len(lista), "abertos": sum(1 for x in lista if x["situacao"] in ABERTAS_CAPTACAO),
            "partes": {"lista": rec_lista, "patrocinios": rec_pat, "entradas": rec_ent}, "situacoes": SIT_CAPTACAO}


def _quando(d: int) -> str:
    if d < 0:
        return f"atrasado há {-d} dia{'s' if d != -1 else ''}"
    if d == 0:
        return "vence hoje"
    return f"vence em {d} dia{'s' if d != 1 else ''}"


def proximos_passos(p, fase: str, falta: list[str], prazos: list[dict], g: dict, cap: dict | None, ref: date) -> list[dict]:
    """Do mais urgente ao menos: o primeiro é o "Próximo passo" (com a ação que resolve). Cada um: titulo, porque, acao {tipo, alvo, rotulo}."""
    out: list[dict] = []
    vistos: set[str] = set()

    def add(chave, titulo, porque, tipo, alvo="", rotulo=""):
        if chave in vistos:
            return
        vistos.add(chave)
        out.append({"chave": chave, "titulo": titulo, "porque": porque, "acao": {"tipo": tipo, "alvo": alvo, "rotulo": rotulo or "Resolver"}})

    for x in prazos:                                           # 1. atrasado
        if x.get("dias") is not None and x["dias"] < 0 and x["tipo"] in ("tarefa", "etapa", "marco"):
            add(f"atraso-{x['tipo']}-{x.get('id')}", f"Resolver: {x['nome']}", f"{_quando(x['dias'])}. Marque como feito ou mude o prazo.",
                "tarefa" if x["tipo"] == "tarefa" else "etapa", str(x.get("id") or ""), "Abrir")
    for x in prazos:                                           # 2. prazo institucional perto
        if x["tipo"] == "institucional" and x.get("dias") is not None and x["dias"] <= 30:
            if x["nome"] == "Prazo de captação":
                add(f"prazo-{x['nome']}", f"{x['nome']}: {_quando(x['dias'])}", "Prazo do SALIC. Veja quanto falta captar e com quem falar.", "ir", "pc-captacao", "Ver a captação")
            else:
                add(f"prazo-{x['nome']}", f"{x['nome']}: {_quando(x['dias'])}", "Prazo do SALIC. Confira o que falta para cumprir.", "aba", "cronograma", "Ver o cronograma")
    campos_fase = CAMPOS_DA_FASE.get(fase, ())
    faltando = [CAMPO_DE_FALTA[f] for f in falta if f in CAMPO_DE_FALTA]
    for c in campos_fase:                                      # 3. campo que esta fase precisa
        if c in faltando:
            info = CAMPOS[c]
            add(f"campo-{c}", f"Preencher: {info['rotulo'].lower()}", info["dica"], "campo", c, "Preencher agora")
    if fase == "captacao" and cap is not None:                 # 4. captação
        if not cap["potenciais"]:
            add("captacao-primeiro", "Registrar o primeiro patrocinador em potencial",
                "A captação começa com uma lista: quem pode apoiar, quanto e o próximo passo com cada um.", "captacao_novo", "", "Adicionar patrocinador")
        else:
            for x in cap["lista"]:
                if x["situacao"] in ABERTAS_CAPTACAO and x["proximo_em"]:
                    try:
                        d = (date.fromisoformat(x["proximo_em"][:10]) - ref).days
                    except ValueError:
                        continue
                    if d <= 7:
                        add(f"captacao-{x['id']}", f"{x['empresa']}: {x['proximo_passo'] or 'próximo contato'}", _quando(d) + ".", "captacao", str(x["id"]), "Abrir")
    for f in g["fases"]:                                       # 5. o guia da fase atual
        if f["chave"] != fase:
            continue
        for it in f["itens"]:
            if it["situacao"] == "a_fazer":
                o = it["onde"] or {}
                if (o.get("tipo") == "campo" and f"campo-{o.get('alvo')}" in vistos) or (it["chave"] == "cap_lista" and "captacao-primeiro" in vistos):
                    continue                                   # o mesmo passo já está na lista, dito de outro jeito
                add(f"guia-{it['chave']}", it["titulo"], it["explicacao"], "guia", it["chave"], o.get("rotulo") or "Ver como fazer")
    for c in faltando:                                         # 6. o resto que falta preencher
        if c not in campos_fase and c in CAMPOS:
            add(f"campo-{c}", f"Preencher: {CAMPOS[c]['rotulo'].lower()}", CAMPOS[c]["dica"], "campo", c, "Preencher")
    return out
