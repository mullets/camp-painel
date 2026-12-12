"""Fonte ÚNICA do que espera alguém (cartão H6b): painel inicial, contadores do menu e Filas contam com ESTAS funções.

Regras (nenhuma é nova; só juntadas num lugar para os números baterem entre as telas):
- fase de cada lote = filas_fase.fase_da_lista, sobre os MESMOS lotes da Fila (lista_processamento sem descartado_em);
- "pronto para publicar" = lote na fase publicar cujo projeto passa no plano da publicação guiada sem bloqueio (a mesma regra do botão Publicar, P0-9);
- "travado por direitos" = fundo cujo direitos_permitem_publicar recusa e que tem folhas esperando para ir ao site;
- erro que bloqueia, pedido aguardando e decisão pendente: as mesmas consultas de /api/painel, /api/erros, /api/solicitacoes e /api/decisoes.
Proibido recalcular estes números no navegador.
"""
from __future__ import annotations
from .formato import num_br   # UX-33: "11.880 GB", nunca "11880 GB"

import json
import re
from collections import Counter
from datetime import date, datetime, timedelta

from .filas_fase import fase_da_lista
from .publicacao import TRAVA_SQL

_PREFIXO_PASTA = re.compile(r"^(?:lote\s+)?[A-Za-z]{1,3}\d{1,5}[_ -]+", re.I)


def titulo_limpo(t: str | None) -> str:
    """O nome que uma pessoa reconhece: sem o prefixo de pasta do scanner ("T098_", "P2 ") e sem sublinhados."""
    s = (t or "").strip()
    s2 = _PREFIXO_PASTA.sub("", s)
    s = (s2 or s).replace("_", " ")
    return re.sub(r"\s+", " ", s).strip()


def _horas_desde(ts: str | None) -> float | None:
    if not ts:
        return None
    try:
        return max(0.0, (datetime.utcnow() - datetime.fromisoformat(str(ts).replace("T", " ")[:19])).total_seconds() / 3600)
    except ValueError:
        return None


def texto_espera(horas: float | None) -> str:
    if horas is None:
        return ""
    if horas < 1:
        return "chegou agora há pouco"
    if horas < 48:
        return f"esperando há {round(horas)} h"
    return f"esperando há {round(horas / 24)} dias"


_RE_COMPLEMENTO = re.compile(r"complemento de (\d{1,2}/\d{1,2})", re.I)


def _dia_mes(ts: str | None) -> str:
    """'2026-10-19 13:00:00' (UTC, como o banco grava) → '19/10' no fuso do servidor (o mesmo do date(...,'localtime') das consultas)."""
    if not ts:
        return ""
    try:
        from datetime import timezone
        d = datetime.fromisoformat(str(ts).replace("T", " ")[:19]).replace(tzinfo=timezone.utc).astimezone()
        return d.strftime("%d/%m")
    except ValueError:
        return ""


def identificador_lote(nome: str | None, criado_em: str | None = None, complemento: bool = False) -> str:
    """UX-04: o que distingue um lote dos outros do MESMO projeto ("complemento de 19/10", "lote de 14/10").
    O "(19 folhas)" que o nome do complemento trazia era a contagem do pacote no dia em que o lote nasceu (documentos que o painel ainda
    não tinha), nunca atualizada: a contagem do lote é a das folhas reais (item.lote_id), por isso não entra aqui."""
    m = _RE_COMPLEMENTO.search(nome or "")
    if m:
        return f"complemento de {m.group(1)}"
    dm = _dia_mes(criado_em)
    if complemento:
        return f"complemento de {dm}" if dm else "complemento"
    return f"lote de {dm}" if dm else "lote"


def _e_complemento(resultado) -> bool:
    try:
        return bool((json.loads(resultado or "{}") or {}).get("complemento"))
    except (ValueError, TypeError, AttributeError):
        return False


# ---------------- UX-09: estado travado e idade do lote ----------------
LEITURA_SEM_SINAL_H = 2          # "sendo lido" há mais que isto sem o CAMP Vision dizer que lê este projeto = leitura interrompida


def projetos_lendo_agora(con) -> tuple[set, bool]:
    """(projetos que o CAMP Vision disse estar lendo nas últimas 2 h, algum heartbeat 'processando' recente SEM projeto?).
    Lê só o banco (o último heartbeat de cada máquina): nunca o QNAP."""
    proj, sem_projeto = set(), False
    try:
        for (pc,) in con.execute("SELECT projeto_codigo FROM estacao_heartbeat WHERE estado='processando' AND atualizado_em >= datetime('now', ?)",
                                 (f"-{LEITURA_SEM_SINAL_H} hours",)):
            if pc:
                proj.add(str(pc).strip().upper())
            else:
                sem_projeto = True
    except Exception:  # noqa: BLE001  (banco sem a tabela: ninguém está lendo)
        pass
    return proj, sem_projeto


def texto_parado(horas: float | None) -> str:
    if horas is None:
        return ""
    if horas < 48:
        return f"parado há {max(1, round(horas))} h"
    return f"parado há {round(horas / 24)} dias"


def _ha(horas: float | None) -> str:
    return "agora" if horas is None or horas < 1 else texto_parado(horas).replace("parado ", "")


def marcar_parado(d: dict, lendo: tuple[set, bool]) -> dict:
    """Campos novos (opcionais) no lote: parado_h (horas na MESMA etapa, de etapa_desde: a varredura do QNAP regrava atualizado_em a cada
    passada, então ele não serve de idade), parado ("parado há 16 dias") e leitura_interrompida: etapa 'processando' há mais de 2 h sem
    heartbeat do CAMP Vision dizendo que lê este projeto. Conservador: se uma máquina diz que está lendo sem dizer o quê, não marca."""
    h = _horas_desde(d.get("parado_desde") or d.get("etapa_desde") or d.get("criado_em"))
    d["parado_h"] = round(h, 1) if h is not None else None
    d["parado"] = texto_parado(h)
    proj, sem_projeto = lendo
    d["leitura_interrompida"] = bool(d.get("etapa") == "processando" and h is not None and h > LEITURA_SEM_SINAL_H
                                     and str(d.get("projeto_codigo") or "").upper() not in proj and not sem_projeto)
    return d


def releituras_abertas(con) -> dict:
    """{projeto: pedido_em} dos pedidos de releitura do projeto inteiro ainda abertos (o "Ler de novo" já clicado)."""
    try:
        return {r[0]: r[1] for r in con.execute("SELECT projeto_codigo, MIN(pedido_em) FROM pedido_releitura WHERE item_codigo IS NULL AND estado IN ('pedido','em_andamento') GROUP BY projeto_codigo")}
    except Exception:  # noqa: BLE001
        return {}


def marcar_destino(con, d: dict, resultado=None) -> dict:
    """UX-01 (Home = Material novo): o lote em "importar" cuja pasta não parece deste projeto (destino_lote.avaliar: suspeito e não
    liberado) NÃO é "para importar": é "Verificar destino" (ou "movendo para…", UX-43). A MESMA regra de /api/filas (destino_suspeito)
    e do botão Importar (destino_lote.bloqueio). Campos: destino_suspeito, destino_motivo (frase curta), destino_movendo (UX-43)."""
    d["destino_suspeito"], d["destino_motivo"], d["destino_movendo"] = False, None, None
    if d.get("fase") != "importar":
        return d
    from .destino_lote import avaliar
    a = avaliar(con, {**d, "resultado": resultado}, completo=False)
    if a["suspeito"] and not a["liberado"]:
        d["destino_suspeito"], d["destino_motivo"], d["destino_movendo"] = True, a["motivo_curto"] or a["motivo"], a.get("automatico")
    return d


def lotes(con) -> list[dict]:
    """Os lotes da Fila (os mesmos de /api/filas), cada um com a fase. UX-05: folhas do lote = as que ainda estão no projeto do lote
    (a mesma conta de /api/filas; uma folha que foi para outro projeto não conta mais neste lote)."""
    saida = []
    lendo = projetos_lendo_agora(con)
    from .dispensa_lote import validas
    dispensados = validas(con)                       # UX-35: lote com erro dispensado (para todos) enquanto o erro for o mesmo
    from .filas_fase import SQL_FORA_DO_SITE, SQL_PENDENTES_LOTE
    for r in con.execute(f"""SELECT l.id, l.nome, l.pasta_qnap, l.etapa, l.aprovado_em, l.resultado, l.atualizado_em, l.criado_em, l.projeto_codigo, l.folhas_esperadas, l.folhas_encontradas,
                                   {SQL_FORA_DO_SITE} AS fora_do_site,
                                   COALESCE(l.etapa_desde, l.criado_em) AS parado_desde,
                                   p.titulo AS projeto_titulo, p.fundo_codigo, p.status_site,
                                   (SELECT COUNT(*) FROM item i WHERE i.lote_id=l.id AND i.projeto_codigo=l.projeto_codigo) AS itens_total,
                                   {SQL_PENDENTES_LOTE} AS itens_pendentes
                              FROM lista_processamento l JOIN projeto p ON p.codigo=l.projeto_codigo
                             WHERE l.descartado_em IS NULL AND p.mesclado_em IS NULL AND p.descartado_em IS NULL"""):
        d = dict(r)
        d["identificador"] = identificador_lote(d["nome"], d["criado_em"], _e_complemento(d.get("resultado")))   # UX-04
        marcar_parado(d, lendo)                                                                                  # UX-09
        res = d.pop("resultado", None)
        d["fase"] = fase_da_lista(d["etapa"], d["itens_total"], d["itens_pendentes"], d.get("aprovado_em"), res,
                                  d["status_site"] == "no_ar", d.pop("fora_do_site"))   # UX-36
        d["dispensado"] = dispensados.get(d["id"])                                                               # UX-35
        marcar_destino(con, d, res)                                                                              # UX-01
        d.pop("pasta_qnap", None)
        saida.append(d)
    return saida


def _plano_projeto(con, codigo: str, cache: dict) -> dict | None:
    if codigo not in cache:
        from .publicacao_guiada import plano
        p = con.execute("SELECT * FROM projeto WHERE codigo=?", (codigo,)).fetchone()
        cache[codigo] = plano(con, p) if p else None
    return cache[codigo]


def _situacao_publicar(pl: dict | None) -> dict:
    """pronto | parcial (algumas folhas já no site) | travado (com o que falta, em frase)."""
    if not pl:
        return {"estado": "travado", "falta": "projeto não encontrado"}
    if pl["bloqueios"]:
        b = pl["bloqueios"][0]
        return {"estado": "travado", "falta": b.get("detalhe") or b.get("texto"), "acao": b.get("acao")}
    if not pl["folhas_a_publicar"]:
        return {"estado": "travado", "falta": "nenhuma folha pronta para ir ao site"}
    no_site = pl["folhas_a_publicar"] - pl["folhas_a_enviar"]
    if pl["folhas_a_enviar"] and no_site > 0:
        return {"estado": "parcial", "no_site": no_site, "total": pl["folhas_a_publicar"], "faltam": pl["folhas_a_enviar"]}
    return {"estado": "pronto", "total": pl["folhas_a_publicar"], "faltam": pl["folhas_a_enviar"]}


def fundos_travados(con) -> list[dict]:
    """Fundos que a regra de direitos impede de publicar e que têm folhas esperando para ir ao site."""
    from .rotas_gestao import direitos_permitem_publicar
    out = []
    for f in con.execute("""SELECT f.codigo, f.sigla, f.titulo, COUNT(DISTINCT p.codigo) AS projetos
                              FROM fundo f JOIN projeto p ON p.fundo_codigo=f.codigo
                             WHERE f.ativo=1 AND f.codigo<>'F000' AND p.status_site!='no_ar' AND p.mesclado_em IS NULL AND p.descartado_em IS NULL
                               AND EXISTS (SELECT 1 FROM item i WHERE i.projeto_codigo=p.codigo)
                             GROUP BY f.codigo ORDER BY projetos DESC, f.codigo"""):
        msg = direitos_permitem_publicar(con, f["codigo"])
        if msg:
            out.append({"codigo": f["codigo"], "sigla": f["sigla"], "titulo": f["titulo"], "projetos": f["projetos"], "motivo": msg})
    return out


def _decisoes(con) -> list[dict]:
    out = []
    for d in con.execute("""SELECT d.*, (SELECT COUNT(*) FROM decisao_chave c WHERE c.decisao_id=d.id) AS chaves_extra
                              FROM decisao d WHERE d.situacao='pendente' AND COALESCE(d.fundo_codigo,'')<>'F000' ORDER BY d.criada_em, d.id"""):   # 11/11: Convidado não pede decisão
        try:
            ctx = json.loads(d["contexto"] or "{}")
        except ValueError:
            ctx = {}
        cand = (ctx.get("candidatos") or [{}])[0] if ctx.get("candidatos") and d["tipo"] == "projeto_parecido" else {}
        from .decisoes import pergunta
        out.append({"id": d["id"], "tipo": d["tipo"], "pergunta": pergunta(d, ctx), "titulo": d["titulo"], "fundo": d["fundo_codigo"], "origem": d["origem"], "criada_em": d["criada_em"],
                    "vezes": 1 + (d["chaves_extra"] or 0), "pasta": (ctx.get("pedido") or {}).get("identificacao_original"),
                    "candidato": {"codigo": cand.get("codigo"), "titulo": cand.get("titulo")} if cand else None})
    return out


def chave_adiar_lote(lote_id) -> str:
    """23/10 ("quero poder clicar para ignorar e sair da contagem"): o "Agora não" de um lote em Para conferir (tarefa_adiada, 7 dias, por pessoa)."""
    return f"lote:{lote_id}"


def contar_pendencias(con, *, com_listas: bool = False, usuario_id: int | None = None) -> dict:
    """{decisoes, decisoes_pastas, decisoes_estacao, lotes_importar, lotes_conferir, folhas_conferir, lotes_aprovar, lotes_publicar,
    prontos_publicar, publicando_parcial, travados_direitos, travados_projetos, erros_bloqueantes, pedidos_aguardando,
    lotes_processando, lotes_lendo, lotes_na_fila, lotes_erro, publicando, material_novo, esperam_admin,
    folhas_aprovar, folhas_publicar, folhas_esperam_admin}.
    decisoes = perguntas abertas; decisoes_pastas = quantas vezes elas chegaram (a mesma pergunta repetida pela estação vira UMA decisão, com várias chaves)."""
    L = [l for l in lotes(con) if not l.get("dispensado") and l.get("fundo_codigo") != "F000"]   # UX-35: o lote dispensado sai das listas e das contagens de TODOS; 11/11: Convidado também
    if usuario_id:                                  # os lotes que ESTA pessoa adiou ("Agora não") saem da lista e das contagens dela
        from .qualidade_base import adiadas
        fora = adiadas(con, usuario_id)
        L = [l for l in L if chave_adiar_lote(l["id"]) not in fora]
    por = {}
    for l in L:
        por.setdefault(l["fase"], []).append(l)
    planos: dict = {}
    publicar = por.get("publicar", [])
    for l in publicar:
        l["publicar"] = _situacao_publicar(_plano_projeto(con, l["projeto_codigo"], planos))
    from . import contagens as cg
    dec = _decisoes(con)
    trav = fundos_travados(con)
    q = lambda sql: con.execute(sql).fetchone()[0]  # noqa: E731
    n = {
        "decisoes": len(dec),
        "decisoes_pastas": sum(d["vezes"] for d in dec),
        "decisoes_estacao": sum(1 for d in dec if d["origem"] == "estacao"),
        "lotes_importar": sum(1 for l in por.get("importar", []) if not l["destino_suspeito"]),   # UX-01: "Verificar destino" não é "para importar"
        "lotes_verificar_destino": sum(1 for l in por.get("importar", []) if l["destino_suspeito"]),
        "lotes_movendo_destino": sum(1 for l in por.get("importar", []) if l["destino_suspeito"] and (l["destino_movendo"] or {}).get("estado") == "movendo"),
        "lotes_conferir": len(por.get("conferir", [])),
        "folhas_conferir": sum(l["itens_pendentes"] for l in por.get("conferir", [])),
        "lotes_aprovar": len(por.get("aprovar", [])),
        "lotes_publicar": len(publicar),
        "prontos_publicar": sum(1 for l in publicar if l["publicar"]["estado"] in ("pronto", "parcial")),
        "publicando_parcial": sum(1 for l in publicar if l["publicar"]["estado"] == "parcial"),
        "travados_direitos": len(trav),
        "travados_projetos": sum(f["projetos"] for f in trav),
        # UX-05: as definições ficam em contagens.py (a mesma regra em todas as rotas)
        "erros_bloqueantes": cg.erros_bloqueantes(con),   # 21/10 (4.1)
        "pedidos_aguardando": cg.pedidos_esperando(con),
        "erros_abertos": cg.erros_abertos(con),             # a aba "Abertos" de Erros
        "pedidos_abertos": cg.pedidos_abertos(con),  # a aba "Abertas" de Solicitações
        "lotes_processando": len(por.get("processando", [])),
        "lotes_lendo": sum(1 for l in por.get("processando", []) if l["etapa"] == "processando" and not l.get("leitura_interrompida")),   # UX-09
        "leituras_interrompidas": sum(1 for l in por.get("processando", []) if l.get("leitura_interrompida")),
        "lotes_na_fila": sum(1 for l in por.get("processando", []) if l["etapa"] == "enviado"),
        "lotes_erro": len(por.get("erro", [])),
        "publicando": q("SELECT COUNT(*) FROM tarefa_publicacao WHERE estado='rodando' AND tipo='publicar'"),
    }
    from .rotas_emprestimos import contar_atrasados
    n["emprestimos_atrasados"] = contar_atrasados(con)                       # originais fora com o prazo vencido (tela Empréstimos)
    # contador do menu: o que é de operador (UX-09: + "Ler de novo"; UX-01: + "Verificar destino", como na aba "Precisam de você" do Material novo)
    n["material_novo"] = n["lotes_importar"] + n["lotes_verificar_destino"] + n["lotes_conferir"] + n["leituras_interrompidas"]
    # UX-70: o número do menu "Material novo" é o da aba que ele abre ("Precisam de você"): todo lote que depende de uma pessoa
    # (importar, conferir, aprovar, publicar, com erro, ler de novo). Antes o menu contava só importar + conferir (16) e a aba, 17.
    n["lotes_precisam_de_voce"] = sum(1 for l in L if l["fase"] in cg.FASES_PEDEM_PESSOA or l.get("leitura_interrompida"))
    n["esperam_admin"] = n["lotes_aprovar"] + n["lotes_publicar"]
    # CAMP-HOME-UX (decisão do Rafael, 22/11/2026): os cartões da Home mostram folhas E lotes. Campos novos, opcionais: as folhas
    # (as que ainda estão no projeto do lote, a mesma conta de "itens_total") dos lotes que esperam aprovação e publicação.
    n["folhas_aprovar"] = sum(l["itens_total"] or 0 for l in por.get("aprovar", []))
    n["folhas_publicar"] = sum(l["itens_total"] or 0 for l in publicar)
    n["folhas_esperam_admin"] = n["folhas_aprovar"] + n["folhas_publicar"]
    # UX-19 + UX-03 + UX-05: "itens que pedem ação de você" (os números do menu, a saudação e a Home), com o que esta pessoa
    # escondeu por 7 dias fora da conta dela: UMA regra, em contagens.pedem_acao
    cg.pedem_acao(con, n, dec, usuario_id)
    if com_listas:
        n["_lotes"], n["_decisoes"], n["_travados"] = L, dec, trav
    return n


# ---------------- tarefas do painel inicial (o que fazer agora, agrupado e com dono) ----------------
FINALIDADE = {"publicacao": "publicação", "pesquisa": "pesquisa", "editorial": "uso editorial", "familia": "a família", "exposicao": "exposição"}


def _acao(rotulo: str, tipo: str, alvo) -> dict:
    return {"rotulo": rotulo, "tipo": tipo, "alvo": alvo}


def tarefas(con, papel: str, n: dict | None = None, por_grupo: int = 3, usuario_id: int | None = None, ordem: str = "padrao", com_base: bool = True) -> list[dict]:
    """Grupos na ordem Decidir → Conferir → Aprovar e publicar → Problemas que bloqueiam → Pedidos. Cada linha: sev (r|a|b), titulo, codigo, detalhe, acao."""
    n = n or contar_pendencias(con, com_listas=True)
    admin = papel in ("admin", "master")
    leitura = papel == "leitura"
    L, dec = n["_lotes"], n["_decisoes"]
    grupos: list[dict] = []
    from .qualidade_base import adiadas
    fora = adiadas(con, usuario_id)                 # UX-03: o que esta pessoa escondeu por 7 dias (todo item tem a chave em "adiar")
    vis = lambda linhas: [x for x in linhas if x.get("adiar") not in fora]  # noqa: E731

    # 1) decidir: o CAMP Vision pode estar parado esperando
    linhas = []
    for d in dec:
        c = d.get("candidato") or {}
        tit = d["pergunta"]
        partes = [f"chegou {d['vezes']} vezes" if d["vezes"] > 1 else None, texto_espera(_horas_desde(d["criada_em"])),
                  "o CAMP Vision está parado nesta pasta" if d["origem"] == "estacao" else None]
        linhas.append({"sev": "r" if d["origem"] == "estacao" else "a", "titulo": tit, "codigo": c.get("codigo") or d["fundo"],
                       "detalhe": " · ".join(p for p in partes if p), "adiar": f"decisao:{d['id']}", "acao": _acao("Decidir" if admin else "Ver", "decisao", d["id"]),
                       "espera_h": _horas_desde(d["criada_em"]),   # Redesenho §8 (campos novos, opcionais): tempo de espera e o motivo da urgência
                       **({"urgente": "o CAMP Vision está parado nesta pasta, esperando a resposta"} if d["origem"] == "estacao" else {})})
    linhas = vis(linhas)
    if linhas:
        grupos.append({"id": "decidir", "titulo": "Decidir", "quem": "admin", "total": len(linhas), "itens": linhas[:por_grupo],
                       "ver_todos": {"rotulo": f"Ver as {len(linhas)} decisões", "rota": "decisoes"}})

    # 2) trazer e conferir folhas (operador): o maior lote primeiro, depois o mais antigo
    conf = sorted([l for l in L if l["fase"] in ("importar", "conferir")],      # importar primeiro (um clique e destrava a conferência), depois o maior lote, depois o mais antigo
                  key=lambda l: (0 if l["fase"] == "importar" else 1, -(l["itens_pendentes"] or 0), str(l["atualizado_em"] or "")))
    maior = max((l["itens_pendentes"] or 0 for l in conf if l["fase"] == "conferir"), default=0)
    marcou_maior = False                            # 23/10: com empate, "o maior lote da fila" aparecia em todos (1 de 1, 1 de 4…)
    faria = None                                    # UX-43: a prévia do painel, calculada uma vez só (e só se houver lote em "Verificar destino")
    linhas = []
    for l in conf:
        parado = l["parado"] if (l.get("parado_h") or 0) >= 24 else None      # UX-09: idade na etapa (etapa_desde), não o atualizado_em que a varredura regrava
        if l["fase"] == "conferir":
            e_maior = l["itens_pendentes"] == maior and len(conf) > 1 and not marcou_maior and sum(1 for x in conf if x["fase"] == "conferir" and x["itens_pendentes"] == maior) == 1
            marcou_maior = marcou_maior or e_maior
            det = [f"{l['itens_pendentes']} de {l['itens_total']} folhas a conferir", "o maior lote da fila" if e_maior else None,
                   parado]
            linhas.append({"sev": "a", "titulo": titulo_limpo(l["projeto_titulo"]), "codigo": l["projeto_codigo"], "detalhe": " · ".join(p for p in det if p),
                           "parado_h": l.get("parado_h"), "espera_h": l.get("parado_h"), "lote": l["identificador"], "adiar": chave_adiar_lote(l["id"]), "acao": {**_acao("Conferir", "conferir", l["projeto_codigo"]), "lote": l["id"]}})   # Redesenho §8 (opcional): o lote certo
        elif l.get("destino_suspeito"):              # UX-01: a pasta não parece deste projeto: "Verificar destino" (a gaveta do Material novo), nunca "Importar"
            mov = l.get("destino_movendo") or {}
            if not mov and faria is None:
                faria = _painel_faria(con)
            pf = None if mov else faria.get(l["id"])
            det = [l["destino_motivo"], f"o painel faria: {_texto_faria(pf)}" if pf else None, parado]
            linhas.append({"sev": "b" if mov.get("estado") == "movendo" else "a", "titulo": titulo_limpo(l["projeto_titulo"]), "codigo": l["projeto_codigo"],
                           "detalhe": " · ".join(p for p in det if p), "destino": True,
                           **({"apagar": l["id"], "apagar_arquivos": l.get("folhas_encontradas") or 0} if not (l["itens_total"] or 0) and not l.get("aprovado_em") else {}),   # 28/10 (campo novo, opcional): lote sem folhas no painel → "Apagar este lote"
                           "parado_h": l.get("parado_h"), "espera_h": l.get("parado_h"), "lote": l["identificador"], "adiar": chave_adiar_lote(l["id"]), "acao": _acao("Verificar destino", "destino", l["id"])})
        else:
            linhas.append({"sev": "b", "titulo": titulo_limpo(l["projeto_titulo"]), "codigo": l["projeto_codigo"],
                           "detalhe": "o CAMP Vision terminou a leitura; falta trazer as folhas para o painel" + (f" · {parado}" if parado else ""),
                           **({"apagar": l["id"], "apagar_arquivos": l.get("folhas_encontradas") or 0} if not (l["itens_total"] or 0) and not l.get("aprovado_em") else {}),   # 28/10 (campo novo, opcional): lote sem folhas no painel → "Apagar este lote"
                           "parado_h": l.get("parado_h"), "espera_h": l.get("parado_h"), "lote": l["identificador"], "adiar": chave_adiar_lote(l["id"]), "acao": _acao("Importar", "importar", l["id"])})
    linhas = _por_idade(vis(linhas), ordem)
    if linhas:
        grupos.append({"id": "conferir", "titulo": "Para conferir", "quem": "operador", "total": len(linhas), "itens": linhas[:por_grupo],
                       "ver_todos": {"rotulo": f"Ver os {len(linhas)} lotes para importar e conferir", "rota": "filas/operador"},
                       "destino": sum(1 for x in linhas if x.get("destino"))})   # UX-01 (campo novo, opcional): quantos estão em "Verificar destino"

    # 3) aprovar e publicar (admin; CAMP-148: com publicacao.publicar_um_passo, o operador também, e "aprovar" já é publicar)
    from .publicacao_guiada import publicar_um_passo
    um_passo = publicar_um_passo()
    linhas = []
    lote_txt = lambda l: l["identificador"] + (f" · {l['itens_total']} {'folha' if l['itens_total'] == 1 else 'folhas'}" if l["itens_total"] else "")  # noqa: E731  (UX-04: folhas REAIS do lote)
    for l in sorted([l for l in L if l["fase"] == "aprovar"], key=lambda l: str(l["atualizado_em"] or "")):
        linhas.append({"sev": "b", "titulo": titulo_limpo(l["projeto_titulo"]), "codigo": l["projeto_codigo"],
                       "detalhe": f"as {l['itens_total']} folhas já foram conferidas · " + ("pronto para publicar (o clique aprova o lote junto)" if um_passo else "falta aprovar o lote")
                       + (f" · {l['parado']}" if (l.get("parado_h") or 0) >= 24 else ""),
                       "parado_h": l.get("parado_h"), "espera_h": l.get("parado_h"), "lote": lote_txt(l), "_lote": l, "adiar": chave_adiar_lote(l["id"]),
                       "acao": _acao("Publicar", "publicar", l["projeto_codigo"]) if um_passo else _acao("Aprovar", "aprovar", l["id"])})
    ordem = {"parcial": 0, "pronto": 1, "travado": 2}
    for l in sorted([l for l in L if l["fase"] == "publicar"], key=lambda l: (ordem[l["publicar"]["estado"]], str(l["atualizado_em"] or ""))):
        s = l["publicar"]
        if s["estado"] == "parcial":
            det, rot, sev = f"{s['no_site']} de {s['total']} folhas já no site · falta {s['faltam']} e publicar", "Terminar de publicar", "b"
        elif s["estado"] == "pronto":
            det, rot, sev = f"{s['total']} folhas prontas · nada impede publicar", "Publicar", "b"
        else:
            det, rot, sev = f"travado: {s['falta']}", "Ver o que falta", "a"
        if (l.get("parado_h") or 0) >= 24:
            det += f" · {l['parado']}"
        linhas.append({"sev": sev, "titulo": titulo_limpo(l["projeto_titulo"]), "codigo": l["projeto_codigo"], "detalhe": det, "adiar": chave_adiar_lote(l["id"]),
                       "parado_h": l.get("parado_h"), "espera_h": l.get("parado_h"), "lote": lote_txt(l), "_lote": l, "acao": _acao(rot, "publicar" if s["estado"] != "travado" else "projeto", l["projeto_codigo"])})
    linhas = _por_idade(_juntar_lotes_do_projeto(vis(linhas)), ordem)
    if linhas and (admin or (um_passo and papel == "operador")):
        grupos.append({"id": "aprovar_publicar", "titulo": "Pronto para publicar", "quem": "operador" if um_passo else "admin", "total": len(linhas), "itens": linhas[:por_grupo],
                       "ver_todos": {"rotulo": f"Ver os {sum(x.get('lotes', 1) for x in linhas)} lotes que esperam um admin", "rota": "filas/admin"}})

    # 4) problemas que bloqueiam: erro bloqueante aberto e lote parado com erro no CAMP Vision
    linhas = []
    from .contagens import SEM_CONVIDADO_ERRO
    for e in con.execute(f"""SELECT id, codigo, descricao, criado_em FROM erro WHERE situacao IN ('aberto','em_correcao') AND {TRAVA_SQL} AND {SEM_CONVIDADO_ERRO}
                            ORDER BY criado_em"""):      # 21/10 (4.1): só o que trava um projeto; problema de folha deixa só a folha de fora
        no_ar = con.execute("SELECT 1 FROM projeto WHERE status_site='no_ar' AND (?=codigo OR ? LIKE codigo||'-%')", (e["codigo"], e["codigo"])).fetchone()
        linhas.append({"sev": "r", "titulo": e["descricao"], "codigo": e["codigo"],
                       "detalhe": " · ".join(p for p in ("o projeto está no site com este problema" if no_ar else "impede publicar", texto_espera(_horas_desde(e["criado_em"]))) if p),
                       "adiar": f"erro:{e['id']}", "ignorar": {"erro": e["id"], "bloqueia": True},   # UX-03: bloqueio pede justificativa
                       "espera_h": _horas_desde(e["criado_em"]), "urgente": "o projeto está no site com este problema" if no_ar else "impede publicar o projeto",
                       "acao": _acao("Ver o problema", "erro", e["id"])})
    for l in [l for l in L if l["fase"] == "erro"]:
        try:     # UX-08: o que aconteceu, em linguagem de gente, antes do tempo de espera
            from .rotas_operacao import _erro_do_cv_explicado
            bruto = con.execute("SELECT status_json, resultado FROM lista_processamento WHERE id=?", (l["id"],)).fetchone()
            exp = _erro_do_cv_explicado(dict(bruto)) if bruto else None
        except Exception:  # noqa: BLE001
            exp = None
        o_que = exp["texto"][:160] if exp and exp.get("tipo") != "erro" and exp.get("texto") else None
        linhas.append({"sev": "r", "titulo": f"O CAMP Vision parou com erro em {titulo_limpo(l['projeto_titulo'])}", "codigo": l["projeto_codigo"],
                       "detalhe": " · ".join(p for p in (o_que, texto_espera(_horas_desde(l["atualizado_em"]))) if p), "lote": l["identificador"], "adiar": chave_adiar_lote(l["id"]),
                       "dispensar": l["id"],                     # UX-35 (campo novo, opcional): "Dispensar este lote (para todos)" no Ignorar ▾
                       "espera_h": _horas_desde(l["atualizado_em"]), "urgente": "o CAMP Vision parou neste lote",
                       "acao": _acao("Ver o erro", "fila_erro", l["id"])})
    pedidos = releituras_abertas(con)
    for l in [l for l in L if l.get("leitura_interrompida")]:       # UX-09: "sendo lido" há mais de 2 h sem sinal do CAMP Vision deste projeto
        ped = pedidos.get(l["projeto_codigo"])
        det = [f"o CAMP Vision começou a ler e não dá sinal deste lote há mais de {LEITURA_SEM_SINAL_H} h", l["parado"],
               f"releitura pedida {_ha(_horas_desde(ped))}: esperando o CAMP Vision" if ped else None]
        linhas.append({"sev": "a", "titulo": f"Leitura interrompida: {titulo_limpo(l['projeto_titulo'])}", "codigo": l["projeto_codigo"],
                       "detalhe": " · ".join(p for p in det if p), "lote": l["identificador"], "parado_h": l.get("parado_h"), "adiar": chave_adiar_lote(l["id"]),
                       "dispensar": l["id"],                     # UX-39 (campo novo, opcional): "Dispensar este lote (para todos)" também aqui
                       "espera_h": l.get("parado_h"),
                       "acao": _acao("Ver na Fila", "rota", "filas/gente") if ped else _acao("Ler de novo", "reler", l["projeto_codigo"])})
    for h in con.execute("""SELECT estacao_id, detalhe, atualizado_em FROM estacao_heartbeat
                            WHERE estado='erro' AND detalhe IS NOT NULL AND atualizado_em >= datetime('now','-1 day') ORDER BY atualizado_em DESC"""):
        try:
            alerta = (json.loads(h["detalhe"]) or {}).get("alerta")
        except (ValueError, TypeError):
            alerta = None
        if isinstance(alerta, str) and alerta.strip():     # CAMP-046/CV2 2.4: o CV2 avisa lote incompleto pelo heartbeat (o /aviso exige código de projeto)
            linhas.append({"sev": "r", "titulo": "O CAMP Vision avisou: " + alerta.strip()[:200], "codigo": None, "detalhe": f"estação {h['estacao_id']}",
                           "adiar": f"alerta:{h['estacao_id']}", "espera_h": _horas_desde(h["atualizado_em"]), "urgente": "aviso do CAMP Vision",
                           "acao": _acao("Ver a Fila", "fila_erro", None)})
    try:     # CAMP-017: lote que a estação enviou há mais de 1 h e o CAMP Vision não processou
        from .estacao_eventos import sem_processar
        for e in sem_processar(con):
            linhas.append({"sev": "a", "titulo": f"Lote enviado pela estação e sem processar: {titulo_limpo(e['projeto_titulo'] or e['projeto_codigo'])}", "codigo": e["projeto_codigo"],
                           "detalhe": f"enviado há {round(e['horas'])} h" + (f" por {e['operador']}" if e["operador"] else ""),
                           "adiar": f"sem_processar:{e['projeto_codigo']}", "espera_h": e["horas"], "acao": _acao("Ver a Fila", "fila_erro", None)})
    except Exception:  # noqa: BLE001
        pass
    linhas = vis(linhas)
    if linhas:
        grupos.append({"id": "problemas", "titulo": "Com problema", "quem": "operador", "total": len(linhas), "itens": linhas[:por_grupo],
                       "ver_todos": {"rotulo": f"Ver os {len(linhas)} problemas", "rota": "erros"}})

    # 5) pedidos esperando resposta
    linhas = []
    for s in con.execute("SELECT id, solicitante, situacao, recebida_em, finalidade FROM solicitacao WHERE situacao IN ('aguarda_resposta','aguarda_orcamento') ORDER BY recebida_em"):
        fin = FINALIDADE.get(s["finalidade"])
        linhas.append({"sev": "a", "titulo": f"{s['solicitante']} pediu material" + (f" para {fin}" if fin else ""), "codigo": None,
                       "detalhe": " · ".join(p for p in ("aguarda a sua resposta" if s["situacao"] == "aguarda_resposta" else "aguarda o orçamento",
                                                         texto_espera(_horas_desde(s["recebida_em"]))) if p),
                       "adiar": f"pedido:{s['id']}", "espera_h": _horas_desde(s["recebida_em"]), "acao": _acao("Responder", "pedido", s["id"])})
    linhas = vis(linhas)
    if linhas:
        grupos.append({"id": "pedidos", "titulo": "Pedidos esperando resposta", "quem": "operador", "total": len(linhas), "itens": linhas[:por_grupo],
                       "ver_todos": {"rotulo": f"Ver os {len(linhas)} pedidos", "rota": "solicitacoes"}})

    # 6) originais emprestados que já deviam ter voltado
    from .rotas_emprestimos import atrasados
    linhas = []
    for e in atrasados(con):
        dias = e["dias_atraso"] or 0
        o_que = " · ".join(e.get("resumo") or []) or None
        linhas.append({"sev": "a" if dias < 7 else "r", "titulo": f"{e['nome']} está com originais da CAMP e o prazo venceu", "codigo": None,
                       "detalhe": " · ".join(p for p in (f"devia ter devolvido em {e['prazo'][8:10]}/{e['prazo'][5:7]}",
                                                         f"{dias} {'dia' if dias == 1 else 'dias'} de atraso", o_que) if p),
                       "adiar": f"emprestimo:{e['id']}", "espera_h": dias * 24,
                       **({"urgente": f"o prazo venceu há {dias} dias"} if dias >= 7 else {}), "acao": _acao("Ver", "emprestimo", e["id"])})
    linhas = vis(linhas)
    if linhas:
        grupos.append({"id": "emprestimos", "titulo": "Originais com prazo vencido", "quem": "operador", "total": len(linhas), "itens": linhas[:por_grupo],
                       "ver_todos": {"rotulo": f"Ver os {len(linhas)} empréstimos atrasados", "rota": "emprestimos/atrasado"}})

    # CAMP-SERV (12/12/2026): pedidos novos do site que ainda ninguém pegou (Casas para produções e Serviços institucionais) — só admin
    if admin:
        from . import producoes as _prod, servicos as _serv
        linhas = []
        for qtd_, um_, varios_, rota_, chave_ in ((_prod.novos(con), "pedido novo de Casas para produções", "pedidos novos de Casas para produções", "producoes", "producoes:novos"),
                                                  (_serv.novos(con), "pedido novo de Serviços institucionais", "pedidos novos de Serviços institucionais", "servicos", "servicos:novos")):
            if qtd_:
                linhas.append({"sev": "a", "titulo": f"{qtd_} {um_ if qtd_ == 1 else varios_}", "codigo": None,
                               "detalhe": "chegaram pelo site e ainda estão na etapa Novo", "adiar": chave_, "espera_h": 0,
                               "acao": _acao("Ver", "rota", rota_)})
        linhas = vis(linhas)
        if linhas:
            grupos.append({"id": "pedidos_site", "titulo": "Pedidos novos do site", "quem": "admin", "total": len(linhas), "itens": linhas[:por_grupo],
                           "ver_todos": {"rotulo": "Abrir Serviços institucionais", "rota": "servicos"}})

    # CAMP-FIN (24/11/2026): despesas importadas do Mercado Pago/extrato sem categoria, justificativa ou comprovante — só admin, prioridade baixa
    if admin:
        try:
            from .despesas import pendentes_total
            nd = pendentes_total(con)
        except Exception:  # noqa: BLE001
            nd = 0
        try:      # alertas do Financeiro (cobrança repetida, valor fora do usual, sem comprovante antigo): prioridade baixa, cada um com o porquê
            from .financeiro_ia import alertas as _alertas
            h0 = date.today()
            al = [x for x in _alertas(con, (h0 - timedelta(days=60)).isoformat(), h0.isoformat()) if x["tipo"] in ("duplicada", "fora_do_usual", "sem_comprovante", "orcamento")]
        except Exception:  # noqa: BLE001
            al = []
        linhas_al = [{"sev": "b", "titulo": x["titulo"], "codigo": None, "detalhe": x["motivo"], "adiar": f"fin:{x['tipo']}:{','.join(map(str, x.get('ids') or []))}",
                      "espera_h": 0, "acao": _acao("Ver", "rota", "financeiro")} for x in al[:3]]
        linhas = vis([{"sev": "b", "titulo": f"Justificar {nd} {'despesa' if nd == 1 else 'despesas'}", "codigo": None,
                       "detalhe": "saídas da conta sem categoria, justificativa ou comprovante", "adiar": "despesas:justificar", "espera_h": 0,
                       "acao": _acao("Justificar", "rota", "financeiro/justificar")}] if nd else [])
        try:      # CAMP-FIN pedir nota fiscal: notas pedidas há N dias (notas.lembrete_dias) que não chegaram — prioridade baixa
            from .notas_fiscais import atrasadas as _nf_atrasadas
            nnf = _nf_atrasadas(con)
        except Exception:  # noqa: BLE001
            nnf = 0
        linhas_nf = vis([{"sev": "b", "titulo": f"{nnf} {'nota fiscal pedida ainda não chegou' if nnf == 1 else 'notas fiscais pedidas ainda não chegaram'}", "codigo": None,
                          "detalhe": "pedidas ao fornecedor há mais tempo que o lembrete; anexe a nota quando chegar ou use Pedir de novo",
                          "adiar": "despesas:notas", "espera_h": 0, "acao": _acao("Ver", "rota", "financeiro/notas")}] if nnf else [])
        linhas += linhas_nf
        nd += len(linhas_nf)   # entra no total do grupo (nd_tot), depois do título "Justificar N despesas"
        linhas += vis(linhas_al)
        nd_tot = nd + len(vis(linhas_al))
        try:      # CAMP-FIN contas fixas: vencimento + 3 dias sem a saída no Mercado Pago. Pessoal sem o nome da pessoa (salário é sensível)
            from .contas_fixas import atrasadas as _cf_atrasadas
            from .financeiro import brl as _brl
            cfa = _cf_atrasadas(con)
        except Exception:  # noqa: BLE001
            cfa = []
        if len(cfa) == 1:
            x = cfa[0]
            linhas_cf = vis([{"sev": "a", "titulo": f"Conta fixa atrasada: {x['rotulo']}", "codigo": None,
                              "detalhe": f"venceu em {x['vence'][8:10]}/{x['vence'][5:7]} · esperado {_brl(x['esperado'])} · sem a saída na conta do Mercado Pago",
                              "adiar": f"contafixa:{x['id']}:{x['competencia']}", "espera_h": 0, "acao": _acao("Ver", "rota", "financeiro/contas-fixas")}])
        elif cfa:   # várias: uma linha só, com o nome de cada conta (pessoal pela categoria)
            rot = list(dict.fromkeys(x["rotulo"] for x in cfa))
            linhas_cf = vis([{"sev": "a", "titulo": f"{len(cfa)} contas fixas atrasadas", "codigo": None,
                              "detalhe": ", ".join(rot) + f" · {_brl(sum(x['esperado'] for x in cfa))} sem a saída na conta do Mercado Pago",
                              "adiar": "contafixa:" + ",".join(f"{x['id']}:{x['competencia']}" for x in cfa), "espera_h": 0,
                              "acao": _acao("Ver", "rota", "financeiro/contas-fixas")}])
        else:
            linhas_cf = []
        linhas = linhas_cf + linhas
        nd_tot += len(linhas_cf)
        if linhas:
            grupos.append({"id": "despesas", "titulo": "Financeiro", "quem": "admin", "total": nd_tot, "itens": linhas[:por_grupo + 1],
                           "ver_todos": {"rotulo": "Abrir o Financeiro", "rota": "financeiro/justificar"}})

    # 6) melhorar a base (qualidade_base): fila única com prioridade; "Agora não" esconde por 7 dias só para esta pessoa
    from . import qualidade_base as qb
    tq = qb.tarefas_qualidade(con, usuario_id) if com_base else []   # 11/11: para só contar "Precisa de você" a base não entra
    if tq:
        fila = qb.fila_do_dia(tq)
        linhas = [{"sev": "b", "titulo": t["titulo"], "codigo": t["codigo"], "detalhe": t["detalhe"], "adiar": t["id"],
                   "acao": _acao(t["rotulo"], "rota", t["rota"])} for t in fila]
        grupos.append({"id": "base", "titulo": "Melhorar a base", "quem": "qualquer", "total": len(tq), "itens": linhas[:por_grupo],
                       "ver_todos": {"rotulo": "Ver quanto falta em cada fundo", "rota": "painel/qualidade"},
                       "tipos": qb.resumo_tipos(tq)})

    if leitura:                                       # quem só lê vê o que está acontecendo, sem botão de ação: a linha abre a página
        for g in grupos:
            for i in g["itens"]:
                i["acao"] = None
    return grupos


def _painel_faria(con) -> dict:
    """{lote_id: plano} do "O painel faria" (UX-43), como na Fila; vazio com o destino automático desligado."""
    from .destino_auto import modo, planejar
    return {p["lote_id"]: p for p in planejar(con)} if modo(con) != "desligado" else {}


def _texto_faria(p: dict) -> str:
    """O mesmo texto do Material novo (daFaria)."""
    if p.get("acao") == "mover":
        return f"mover para {p.get('para')} “{p.get('para_titulo') or ''}”" + (" (o projeto que o painel vai criar)" if p.get("para_previsto") else "")
    if p.get("acao") == "criar":
        anos = f" ({p['ano']}{'–' + str(p['ano_fim']) if p.get('ano_fim') else ''})" if p.get("ano") else ""
        return f"criar {p.get('para')} “{p.get('titulo') or ''}”{anos}"
    return f"deixar para uma pessoa: {p.get('motivo') or ''}"


def _juntar_lotes_do_projeto(linhas: list[dict]) -> list[dict]:
    """UX-04: dois lotes do MESMO projeto prontos para publicar apareciam como duas linhas iguais (parecia duplicata). Publicar é do
    projeto (o mesmo clique leva os lotes juntos), então eles viram UMA linha: "2 lotes prontos · complemento de 19/10 · …" e o botão
    "Publicar projeto". Só junta linhas cujo botão age no projeto (Publicar, Terminar de publicar, Ver o que falta); o "Aprovar" de um
    admin continua por lote. O "Agora não" da linha junta esconde todos os lotes dela (chave "lote:1,2")."""
    out: list[dict] = []
    por_proj: dict = {}
    for x in linhas:
        lote = x.pop("_lote", None)
        a = x.get("acao") or {}
        if lote is None or a.get("tipo") not in ("publicar", "projeto"):
            out.append(x)
            continue
        chave = (x["codigo"], a.get("tipo"), a.get("rotulo"))
        if chave not in por_proj:
            por_proj[chave] = {**x, "_lotes": [lote]}
            out.append(por_proj[chave])
        else:
            por_proj[chave]["_lotes"].append(lote)
    for x in out:
        ls = x.pop("_lotes", None)
        if not ls or len(ls) < 2:
            continue
        x["lotes"] = len(ls)
        x["lote"] = f"{len(ls)} lotes prontos · " + " · ".join(l["identificador"] for l in ls)
        x["adiar"] = "lote:" + ",".join(str(l["id"]) for l in ls)
        x["parado_h"] = max((l.get("parado_h") or 0) for l in ls)
        x["espera_h"] = x["parado_h"]
        if all(l["fase"] == "aprovar" for l in ls):
            tot = sum(l["itens_total"] or 0 for l in ls)
            x["detalhe"] = f"as {tot} folhas dos {len(ls)} lotes já foram conferidas · pronto para publicar (o clique aprova os lotes junto)"
        if x["acao"]["rotulo"] == "Publicar":
            x["acao"] = {**x["acao"], "rotulo": "Publicar projeto"}
    return out


def _por_idade(linhas: list[dict], ordem: str) -> list[dict]:
    """UX-09: "Mais parado primeiro" (?ordem=parado no /api/painel): a linha que está há mais tempo na mesma etapa sobe."""
    if ordem != "parado":
        return linhas
    return sorted(linhas, key=lambda x: -(x.get("parado_h") or 0))


# ---------------- Redesenho §5/§7/§8: a fila "O que fazer agora" numa lista só, com filtros, prioridade e ordem explícitas ----------------
FILA_MAX = 200          # linhas por grupo enviadas à Home (o resto fica na tela própria de cada fila; nada some sem aviso: "total" diz quantas há)
# grupo → filtro rápido da Home (Todas · Decidir · Conferir · Publicar · Resolver · Responder · Melhorar a base)
FILA_FILTRO = {"decidir": "decidir", "conferir": "conferir", "aprovar_publicar": "publicar", "problemas": "resolver",
               "pedidos": "responder", "emprestimos": "responder", "base": "base"}
FILA_FILTROS = [("todas", "Para fazer"), ("decidir", "Decidir"), ("conferir", "Conferir"), ("publicar", "Publicar"), ("resolver", "Resolver"),
                ("responder", "Responder"), ("base", "Melhorar a base")]
# o tipo de cada linha, em uma palavra (o botão já diz a ação: aqui é a natureza do trabalho)
_TIPO_ACAO = {"decisao": "Decisão", "conferir": "Conferir", "importar": "Importar", "destino": "Verificar destino", "aprovar": "Aprovar",
              "publicar": "Publicar", "projeto": "Publicar", "erro": "Problema", "fila_erro": "Problema", "reler": "Leitura interrompida",
              "pedido": "Pedido", "emprestimo": "Empréstimo"}
FILA_ORDENS = ("urgente", "antigo", "recente", "tipo", "prioridade")   # CAMP-HOME-UX: "prioridade" = a nota 0–100 explicável (home_trabalho.prioridade)
FILA_REGRA = ("Mais urgente primeiro: 1º o que é da sua função (o que outro papel faz vem no fim); 2º o que está marcado Urgente "
              "(o CAMP Vision parado esperando, problema que impede publicar ou já está no site, lote parado com erro, empréstimo vencido há 7 dias ou mais); "
              "3º o resto do trabalho; por último, Melhorar a base. Dentro de cada nível, o que espera há mais tempo vem antes.")
_RE_ESPERA = re.compile(r"^(chegou agora há pouco|esperando há .+|parado há .+|enviado há .+)$")


def _prioridade(i: dict, grupo: str) -> dict:
    from .home_trabalho import prioridade
    return prioridade(i, grupo)


def _papel_faz(papel: str, quem: str) -> bool:
    """O mesmo de iniGrupoMeu (UX-21): quem só lê não executa nada, então nada é "de outro papel" para ele."""
    nivel = {"leitura": 0, "operador": 1, "admin": 2, "master": 3}
    if papel == "leitura" or papel not in nivel:
        return True
    return nivel[papel] >= (nivel["admin"] if quem == "admin" else nivel["operador"] if quem == "operador" else 0)


def fila_da_home(grupos: list[dict], papel: str, ordem: str = "urgente") -> dict:
    """A fila da Home numa lista só. Cada linha leva (campos novos, opcionais): grupo, filtro, tipo_tarefa, meu, espera_h,
    urgente (o motivo, só nas urgentes), contexto (o detalhe sem o tempo de espera, que tem coluna própria) e nivel (0 urgente,
    1 trabalho, 2 base). Os contadores dos filtros são os totais REAIS dos grupos (o "total" de cada um), não as linhas enviadas.
    `pedem_atencao` = linhas da função desta pessoa, fora "Melhorar a base": é o número da saudação ("N coisas pedem sua atenção hoje")
    e, desde 11/11, também o do menu "Precisa de você" (contagens.medir com o papel). "Para fazer" (o antigo "Todas") = tudo menos a base."""
    ordem = ordem if ordem in FILA_ORDENS else "urgente"
    itens, cont = [], {k: 0 for k, _ in FILA_FILTROS}
    pedem, outro = 0, 0
    for gi, g in enumerate(grupos):
        filtro = FILA_FILTRO.get(g["id"], "resolver")
        meu = _papel_faz(papel, g.get("quem") or "")
        cont[filtro] += g["total"]
        if filtro != "base":                        # 11/11 (Rafael: "só fala em 1 e tem vários itens na lista"): "Para fazer" não soma a base
            cont["todas"] += g["total"]
            if meu:
                pedem += g["total"]
            else:
                outro += g["total"]
        for ii, i in enumerate(g["itens"]):
            a = i.get("acao") or {}
            tipo = "Melhorar a base" if filtro == "base" else _TIPO_ACAO.get(a.get("tipo"), g["titulo"])
            if g["id"] == "problemas" and a.get("tipo") == "rota":
                tipo = "Leitura interrompida"
            urg = (i.get("urgente") or "").lower()       # o motivo da urgência já aparece ao lado do "Urgente": não repete no contexto
            ctx = " · ".join(p for p in str(i.get("detalhe") or "").split(" · ")
                             if p and not _RE_ESPERA.match(p.strip()) and not (urg and p.strip().lower() in urg))
            nivel = 2 if filtro == "base" else (0 if i.get("urgente") else 1)
            itens.append({**i, "grupo": g["id"], "filtro": filtro, "tipo_tarefa": tipo, "meu": meu, "quem": g.get("quem"), "nivel": nivel, "contexto": ctx,
                          "prioridade": _prioridade(i, g["id"]),   # CAMP-HOME-UX (campo novo, opcional): nota 0–100, nível e o porquê
                          "_ordem": (gi, ii)})
    esp = lambda x: x.get("espera_h") if x.get("espera_h") is not None else -1  # noqa: E731  (sem tempo conhecido: depois dos que têm)
    ordem_tipo = [k for k, _ in FILA_FILTROS]
    if ordem == "antigo":
        chave = lambda x: (not x["meu"], x["nivel"] == 2, -esp(x), x["_ordem"])  # noqa: E731
    elif ordem == "recente":
        chave = lambda x: (not x["meu"], x["nivel"] == 2, x.get("espera_h") is None, esp(x), x["_ordem"])  # noqa: E731
    elif ordem == "tipo":
        chave = lambda x: (not x["meu"], ordem_tipo.index(x["filtro"]), x["nivel"], -esp(x), x["_ordem"])  # noqa: E731
    elif ordem == "prioridade":                     # CAMP-HOME-UX: a da função primeiro, a base no fim; dentro, a maior nota (empate: a mais antiga)
        chave = lambda x: (not x["meu"], x["nivel"] == 2, -x["prioridade"]["nota"], -esp(x), x["_ordem"])  # noqa: E731
    else:
        chave = lambda x: (not x["meu"], x["nivel"], -esp(x), x["_ordem"])  # noqa: E731
    itens.sort(key=chave)
    for x in itens:
        x.pop("_ordem", None)
    resto = {g["id"]: {"total": g["total"], "enviadas": len(g["itens"]), **(g.get("ver_todos") or {}), **({"tipos": g["tipos"]} if g.get("tipos") else {})}
             for g in grupos}
    return {"itens": itens, "contagens": cont, "filtros": [{"id": k, "rotulo": r, "n": cont[k]} for k, r in FILA_FILTROS],
            "pedem_atencao": pedem, "de_outro_papel": outro, "ordem": ordem, "regra": FILA_REGRA, "grupos": resto}


_RE_COD_FUNDO = re.compile(r"^(F\d{3})(?:-|$)")


def com_nome_do_fundo(con, fila: dict) -> dict:
    """19/11 (Rafael: "vamos pôr o nome do arquiteto embaixo, do lado do fundo dele"): cada linha da fila com código de fundo ou projeto
    ganha `fundo_nome` (campo novo, opcional), o nome do fundo (arquiteto/escritório), para a Home mostrar ao lado do código."""
    itens = (fila or {}).get("itens") or []
    cods = {m.group(1) for i in itens if (m := _RE_COD_FUNDO.match(str(i.get("codigo") or "")))}
    if not cods:
        return fila
    q = ",".join("?" * len(cods))
    nomes = {r[0]: r[1] for r in con.execute(f"SELECT codigo, titulo FROM fundo WHERE codigo IN ({q})", sorted(cods))}
    for i in itens:
        m = _RE_COD_FUNDO.match(str(i.get("codigo") or ""))
        if m and nomes.get(m.group(1)):
            i["fundo_nome"] = nomes[m.group(1)]
    return fila


def tarefas_resumidas(grupos: list[dict], por_grupo: int = 3) -> list[dict]:
    """O campo antigo "tarefas" do /api/painel, igual a antes (3 linhas por grupo), a partir dos grupos completos."""
    return [{**g, "itens": g["itens"][:por_grupo]} for g in grupos]


def caminho(con, n: dict) -> list[dict]:
    """Os 7 passos do material com a quantidade em cada um. 'acumula' = o passo de gente com mais trabalho; 'pronto' = pode avançar."""
    from . import qnap_coletor
    snap = qnap_coletor.ultima(con)
    entrada = (snap or {}).get("entrada_bruta")
    cv = n["lotes_processando"] + n["decisoes_estacao"] + n["lotes_erro"]
    cv_partes = [f"{n['lotes_lendo']} lendo" if n["lotes_lendo"] else None, f"{n['lotes_na_fila']} na fila" if n["lotes_na_fila"] else None,
                 f"{n['decisoes_estacao']} {'decisão' if n['decisoes_estacao'] == 1 else 'decisões'}" if n["decisoes_estacao"] else None,
                 f"{n['lotes_erro']} com erro" if n["lotes_erro"] else None]
    passos = [
        {"id": "digitalizar", "nome": "Digitalizar", "q": None, "detalhe": "estações de captura", "rota": "estacoes"},
        {"id": "qnap", "nome": "No QNAP", "q": entrada, "detalhe": "pastas na entrada" if entrada is not None else "sem leitura do QNAP", "rota": "estacoes"},
        {"id": "campvision", "nome": "CAMP Vision", "q": cv, "detalhe": " · ".join(p for p in cv_partes if p) or "nada em leitura", "rota": "filas/processando"},
        {"id": "importar", "nome": "Importar", "q": n["lotes_importar"], "rota": "filas/importar",
         "detalhe": ("lote para trazer" if n["lotes_importar"] == 1 else "lotes para trazer")
                    + (f" · {n['lotes_verificar_destino']} para verificar destino" if n.get("lotes_verificar_destino") else "")},
        {"id": "conferir", "nome": "Conferir", "q": n["lotes_conferir"], "detalhe": f"{'lote' if n['lotes_conferir'] == 1 else 'lotes'} · {n['folhas_conferir']} folhas", "rota": "filas/conferir"},
        {"id": "aprovar", "nome": "Aprovar", "q": n["lotes_aprovar"], "detalhe": "lote conferido" if n["lotes_aprovar"] == 1 else "lotes conferidos", "rota": "filas/aprovar"},
        {"id": "publicar", "nome": "Publicar", "q": n["lotes_publicar"],
         "detalhe": (f"{n['prontos_publicar']} {'pronto' if n['prontos_publicar'] == 1 else 'prontos'}" + (f" · {n['lotes_publicar'] - n['prontos_publicar']} {'travado' if n['lotes_publicar'] - n['prontos_publicar'] == 1 else 'travados'}" if n["lotes_publicar"] > n["prontos_publicar"] else "")) if n["lotes_publicar"] else "nada aprovado esperando", "rota": "filas/publicar"},
    ]
    gente = [p for p in passos if p["id"] in ("importar", "conferir", "aprovar", "publicar") and p["q"]]
    pior = max(gente, key=lambda p: p["q"], default=None)
    for p in passos:
        p["estado"] = "acumula" if p is pior else ("pronto" if p["id"] in ("aprovar", "publicar") and p["q"] else "")
    # Redesenho §10 (campos OPCIONAIS; a tela antiga ignora): a unidade contada em cada passo (nunca se somam unidades diferentes),
    # a próxima ação de gente (o 1º passo de gente, na ordem do caminho, com algo esperando) e o que é bloqueio de verdade (vermelho).
    unidades = {"digitalizar": ("estação ligada", "estações ligadas"), "qnap": ("pasta", "pastas"), "campvision": ("pasta", "pastas")}
    for p in passos:
        p["unidade"], p["unidade_plural"] = unidades.get(p["id"], ("lote", "lotes"))
        p["proxima"] = p is (gente[0] if gente else None)
        p["bloqueio"] = None
    if n["lotes_erro"]:
        passos[2]["bloqueio"] = f"{n['lotes_erro']} {'pasta parou' if n['lotes_erro'] == 1 else 'pastas pararam'} com erro"
        if not n["lotes_processando"] and not n["decisoes_estacao"]:
            passos[2]["rota"] = "filas/erro"
    passos[4]["folhas"] = n["folhas_conferir"]
    # CAMP-HOME-UX (§3 "destacar o gargalo por espera acumulada, não só volume bruto"; campos novos, opcionais): para cada passo de gente,
    # a soma das horas que os lotes estão parados nele (etapa_desde) e a do mais antigo. Gargalo = o passo com a MAIOR espera somada.
    # Sem a lista de lotes (n sem "_lotes") ou sem a hora de entrada na etapa, nada é afirmado (fica sem "aguardando há").
    L = n.get("_lotes")
    if L is not None:
        fase_de = {"importar": "importar", "conferir": "conferir", "aprovar": "aprovar", "publicar": "publicar"}
        for p in passos:
            f = fase_de.get(p["id"])
            if not f:
                continue
            hs = [l.get("parado_h") for l in L if l.get("fase") == f]
            med = [float(h) for h in hs if isinstance(h, (int, float))]
            p["espera_total_h"] = round(sum(med), 1) if med else 0
            p["espera_max_h"] = round(max(med), 1) if med else None
            p["espera_medida"] = len(med) == len(hs)
        cand = [p for p in passos if (p.get("espera_total_h") or 0) > 0]
        g = max(cand, key=lambda p: p["espera_total_h"], default=None)
        for p in passos:
            p["gargalo"] = p is g
    return passos


def no_site(con) -> dict:
    """Quanto do acervo já está no site (substitui "Acervo em números"). UX-05: a definição única fica em contagens.no_site."""
    from .contagens import no_site as _no_site
    return _no_site(con)


# ---------------- "Hoje": até 6 frases do dia, com os eventos repetidos juntos ----------------
_VERBOS = {
    "site_publicar": "publicou", "site_despublicar": "despublicou", "revisao_aprovada": "aprovou o lote de", "revisao_reaberta": "reabriu a revisão de",
    "folhas_importadas_do_lote": "importou as folhas de", "criado": "criou o projeto", "projeto_mesclado": "juntou", "lote_movido": "moveu um lote de",
    "lote_descartado": "descartou um lote de", "publicacao_guiada": "publicou", "releitura_pedida": "pediu nova leitura de",
}


def _nome(con, ator: str, cache: dict) -> str:
    if ator not in cache:
        r = con.execute("SELECT nome FROM usuario WHERE email=?", (ator,)).fetchone()
        cache[ator] = r[0].split()[0] if r and r[0] else ("CAMP Vision" if (ator or "").startswith("campvision") else (ator or "alguém").split("@")[0])
    return cache[ator]


def _horas_entre(a: str | None, b: str | None) -> float:
    try:
        return abs((datetime.fromisoformat(str(a).replace("T", " ")[:19]) - datetime.fromisoformat(str(b).replace("T", " ")[:19])).total_seconds()) / 3600
    except ValueError:
        return 1e9


def atividade_hoje(con, limite: int = 6) -> list[dict]:
    """[{quando, texto, codigo}] mais recente primeiro. Em `texto`, {codigo} marca onde o código entra (a tela o mostra como código)."""
    evs = con.execute("""SELECT id, entidade, codigo, tipo, ator, quando, detalhe FROM evento
                          WHERE date(quando,'localtime')=date('now','localtime') AND tipo NOT IN ('login','login_falhou','visto') ORDER BY id DESC LIMIT 400""").fetchall()
    nomes: dict = {}
    grupos: dict = {}
    ordem: list = []
    ultimo: dict = {}
    for e in evs:
        cod = e["codigo"] or ""
        proj = "-".join(cod.split("-")[:2]) if e["entidade"] == "item" and cod.count("-") >= 2 else cod
        if e["entidade"] == "item" and e["tipo"] in ("revisao", "site_item_criado", "giro", "editado", "folha_retida", "folha_liberada", "ajuste_imagem"):
            chave = ("item", e["tipo"], e["ator"], proj)
        elif e["tipo"] in ("material_novo_pronto", "folhas_importadas_do_lote") and (e["ator"] or "").startswith("campvision"):
            chave = ("cv", proj.split("-")[0])
        elif e["tipo"] == "revisao_em_lote":
            chave = ("rev_lote", e["ator"], proj)
        elif e["entidade"] in ("projeto", "lista") and _VERBOS.get(e["tipo"]):
            # UX-04: a MESMA ação da mesma pessoa no mesmo projeto em até 10 min vira UMA frase ("(2×)" quando repetiu de verdade).
            # Publicar pelo Próximo passo grava 'site_publicar' E 'publicacao_guiada' (os dois "publicou"): eram 2 frases iguais às 16:16.
            sig = (e["entidade"], e["codigo"], _VERBOS[e["tipo"]], e["ator"])
            ult = ultimo.get(sig)
            if ult and _horas_entre(grupos[ult]["evs"][-1]["quando"], e["quando"]) <= 1 / 6:
                chave = ult
            else:
                chave = ("ev", e["id"])
                ultimo[sig] = chave
        else:
            chave = ("ev", e["id"])
        if chave not in grupos:
            grupos[chave] = {"evs": [], "proj": proj}
            ordem.append(chave)
        grupos[chave]["evs"].append(e)
    out = []
    for chave in ordem:
        g = grupos[chave]
        e0 = g["evs"][0]
        quem = _nome(con, e0["ator"], nomes)
        n = len(g["evs"])
        projs = sorted({ev["codigo"] for ev in g["evs"]})
        if chave[0] == "item":
            o_que = {"revisao": "conferiu", "site_item_criado": "enviou ao site (escondida)", "giro": "girou", "editado": "editou",
                     "folha_retida": "reteve", "folha_liberada": "liberou", "ajuste_imagem": "recortou/alinhou"}[chave[1]]
            if chave[1] == "site_item_criado":
                texto = f"{quem} enviou {n} {'folha' if n == 1 else 'folhas'} de {{codigo}} ao site (ainda escondidas)"
            else:
                texto = f"{quem} {o_que} {n} {'folha' if n == 1 else 'folhas'} de {{codigo}}"
            cod = g["proj"]
        elif chave[0] == "cv":
            if len(projs) == 1:
                texto, cod = "CAMP Vision entregou {codigo}; as folhas vieram para o painel", projs[0]
            else:
                f = con.execute("SELECT titulo FROM fundo WHERE codigo=?", (chave[1],)).fetchone()
                texto, cod = f"CAMP Vision entregou {len(projs)} projetos do {{codigo}}" + (f" ({f[0]})" if f else ""), chave[1]
        elif chave[0] == "rev_lote":
            tot = 0
            for ev in g["evs"]:
                try:
                    tot += int((json.loads(ev["detalhe"] or "{}") or {}).get("conferidas") or 0)
                except (ValueError, TypeError, AttributeError):
                    pass
            texto, cod = f"{quem} conferiu {tot or 'as'} {'folha' if tot == 1 else 'folhas'} de {{codigo}} de uma vez", g["proj"]
        else:
            verbo = _VERBOS.get(e0["tipo"]) if e0["entidade"] in ("projeto", "lista") else None
            if verbo:
                titulo = ""
                if e0["entidade"] == "projeto":
                    p = con.execute("SELECT titulo FROM projeto WHERE codigo=?", (e0["codigo"],)).fetchone()
                    titulo = f" {titulo_limpo(p[0])}" if p and p[0] else ""
                vezes = max(Counter(ev["tipo"] for ev in g["evs"]).values())      # 'site_publicar' + 'publicacao_guiada' = 1 publicação
                texto, cod = f"{quem} {verbo} {{codigo}}{titulo}" + (f" ({vezes}×)" if vezes > 1 else ""), e0["codigo"]
            else:
                continue                                # evento técnico sem frase: fica no histórico completo, não no resumo do dia
        out.append({"quando": e0["quando"], "texto": texto, "codigo": cod})
        if len(out) >= limite:
            break
    return out


def ritmo(con, dias: int = 14) -> dict:
    """Folhas conferidas, importadas e enviadas ao site por dia (horário de São Paulo), últimos N dias, com a média e a previsão."""
    dias = max(1, min(int(dias), 90))
    base = {r[0]: {"dia": r[0], "conferidas": 0, "importadas": 0, "publicadas": 0}
            for r in con.execute(f"WITH RECURSIVE d(n) AS (SELECT 0 UNION ALL SELECT n+1 FROM d WHERE n<{dias - 1}) SELECT date('now','-3 hours', '-' || n || ' days') FROM d")}
    for dia, n in con.execute("SELECT date(revisado_em,'-3 hours'), COUNT(*) FROM item WHERE revisado_em IS NOT NULL AND revisao IN ('conferida','corrigida') AND revisado_em >= datetime('now', ?) GROUP BY 1", (f"-{dias + 1} days",)):
        if dia in base: base[dia]["conferidas"] = n
    for dia, n in con.execute("SELECT date(criado_em,'-3 hours'), COUNT(*) FROM item WHERE lote_id IS NOT NULL AND criado_em >= datetime('now', ?) GROUP BY 1", (f"-{dias + 1} days",)):
        if dia in base: base[dia]["importadas"] = n
    for dia, n in con.execute("SELECT date(quando,'-3 hours'), COUNT(*) FROM evento WHERE tipo='site_item_criado' AND quando >= datetime('now', ?) GROUP BY 1", (f"-{dias + 1} days",)):
        if dia in base: base[dia]["publicadas"] = n
    serie = sorted(base.values(), key=lambda x: x["dia"])
    com_trabalho = [x["conferidas"] for x in serie if x["conferidas"] > 0]
    media = round(sum(com_trabalho) / len(com_trabalho), 1) if com_trabalho else 0
    falta = contar_pendencias(con)["folhas_conferir"]
    # CAMP-HOME-UX (campo novo, opcional): as folhas conferidas nos N dias ANTERIORES ao período, para a variação. Mesmo critério
    # (revisado_em de folha conferida/corrigida, dia de São Paulo). A tela só compara quando há base (anterior > 0).
    ini = serie[0]["dia"] if serie else None
    ant = con.execute("""SELECT COUNT(*) FROM item WHERE revisado_em IS NOT NULL AND revisao IN ('conferida','corrigida')
                         AND date(revisado_em,'-3 hours') >= date(?, ?) AND date(revisado_em,'-3 hours') < ?""", (ini, f"-{dias} days", ini)).fetchone()[0] if ini else 0
    return {"dias": serie, "media_conferidas": media, "folhas_a_conferir": falta,
            "dias_para_zerar": (round(falta / media) if media else None), "anterior_conferidas": ant, "periodo_dias": dias}


def alertas_criticos(con) -> list[dict]:
    """Só o que PARA o trabalho (faixa vermelha do painel): QNAP crítico, CAMP Vision sem sinal há mais de 1 h, site sem resposta 2 vezes seguidas.
    Mesmas regras do e-mail (alertas.avaliar); o site usa a última medição em cache (nunca espera a rede)."""
    from . import alertas, qnap_coletor
    from .rotas_gestao import site_em_cache
    av = alertas.avaliar(con, medir_site=site_em_cache, estado_backup=lambda: {})
    out = []
    if av.get("qnap", {}).get("critico"):
        snap = qnap_coletor.ultima(con) or {}
        _, pct = qnap_coletor.nivel_espaco(con, snap.get("total_gb"), snap.get("livre_gb"))
        _, dias = qnap_coletor._tendencia(con, snap.get("livre_gb"))
        ritmo_txt = f" No ritmo desta semana, enche em cerca de {dias} {'dia' if dias == 1 else 'dias'}." if dias else ""
        out.append({"id": "qnap", "titulo": f"QNAP quase cheio: {num_br(round(snap.get('livre_gb') or 0), 0)} GB livres ({str(pct).replace('.', ',')}%).",
                    "texto": (ritmo_txt + " Libere espaço antes de digitalizar mais.").strip(), "acao": {"rotulo": "Ver o que ocupa espaço", "rota": "estacoes"}})
    cv = av.get("campvision") or {}
    if cv.get("parado"):
        out.append({"id": "campvision", "titulo": f"CAMP Vision sem dar sinal há {cv['parado_h']} h.",
                    "texto": "Os lotes novos não estão sendo lidos. Confira se o computador do CAMP Vision está ligado.", "acao": {"rotulo": "Ver as máquinas", "rota": "estacoes"}})
    if (av.get("replica") or {}).get("critico"):            # cartão 149: o acervo ficou com uma cópia só
        out.append({"id": "replica", "titulo": "A cópia do acervo parou.", "texto": av["replica"]["texto"].replace("A réplica do acervo parou: ", "").strip(),
                    "acao": {"rotulo": "Ver a cópia do acervo", "rota": "estacoes"}})
    if (av.get("site") or {}).get("critico"):
        out.append({"id": "site", "titulo": "O site não respondeu em duas verificações seguidas.",
                    "texto": "Confira se camp.arq.br abre; se não abrir, avise a hospedagem.", "acao": {"rotulo": "Ver o site", "rota": "estacoes"}})
    return out
