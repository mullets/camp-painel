"""Pesquisa sobre o acervo online — quem baixou material do site (CAMP-PESQUISA-ACERVO, 29/11/2026, contrato 1.42).

Rafael: "vamos preparar outra pesquisa, sobre quem baixou acervo do site" · "10 dias é MUITO tempo, mandava no mesmo dia algumas horas
depois, e hoje vamos disparar para todos." Formulário no Tally o9GYK1 (campos escondidos download e convite; correspondência em
`pesquisa_acervo_mapa_padrao.json`, chaves a1…a20). Reaproveita tudo da pesquisa da visita (pesquisa.py):
- RESPOSTAS: o site recebe o webhook na mesma rota e diz o tipo pelo formId; a busca de pesquisa.coletar grava em pesquisa_resposta
  com tipo='acervo' (e liga ao convite daqui: respondido_em; voucher da campanha do acervo, vouchers.recompensar_acervo).
- CONVITES (painel decide; o site manda SÓ pelo Sender, POST /painel/pesquisa/convite com tipo=acervo; TR38 convite, TR39 lembrete):
  `pesquisa_acervo.atraso_horas` (3) depois do download (uso_download.recebida_em, hora de São Paulo), UM convite por e-mail a cada
  `pesquisa_acervo.intervalo_dias` (90) mesmo com vários downloads; nunca a quem pediu para sair (contato_descadastro; o site
  confere também o descadastro do Sender), nunca a download anonimizado/apagado (LGPD) nem de teste. O link é
  `pesquisa_acervo.tally_url` + ?download=<id da entrada>&convite=<token opaco>: nunca e-mail nem nome. {{material}} = o título (ou
  código) do que a pessoa baixou, o mais recente primeiro, "e mais N". Um lembrete depois de `lembrete_dias` (3; 0 = sem).
  DESLIGADO por padrão (`pesquisa_acervo.envio_ativo` = 0).
- "Enviar para todos que já baixaram": simulação primeiro (por mês, e-mails distintos, lista mascarada), depois fila em segundo plano;
  cada escrita no site passa pelo portão (uma por vez, com pausa; disjuntor). Marcados retroativo=1.
- Indicadores: usos, atendeu, o que faltou, como chegou, facilidade, caminhos, aspectos do site, UMUX-Lite (a13/a14), qualidade do
  material, NPS (a16), interesses; abertas (a5, a17, a18); "pode contatar" (a6 = Sim) com a pessoa do download (só admin e master,
  como a tela toda). n < 5: números com o aviso "poucas respostas". Nada de dado pessoal no log.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import re
import secrets
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel

from . import auth
from . import pesquisa as pq
from .db import connect
from .log_tecnico import registrar

router = APIRouter(prefix="/api/pesquisa/acervo", tags=["pesquisa"])

TEMPLATE, TEMPLATE_LEMBRETE = "TR38", "TR39"
VERSAO_SITE = "1.57.0"
POR_RODADA = 20
MAPA = json.loads((Path(__file__).with_name("pesquisa_acervo_mapa_padrao.json")).read_text(encoding="utf-8"))
JUNCAO = "LEFT JOIN item i ON i.codigo=u.material_codigo LEFT JOIN projeto p ON p.codigo=u.projeto_codigo"

TITULOS = {"a1": "Para que usa o material", "a2": "Já usou o material?", "a4": "O que faltou", "a6": "Podemos entrar em contato sobre o trabalho?",
           "a7": "Como conheceu o acervo online", "a8": "O que procurava", "a9": "Procurou em outros lugares antes?", "a11": "Como chegou ao material",
           "a19": "O que mais interessa na CAMP", "a20": "Quer receber novidades por e-mail?"}
CURTOS = {"a12_busca": "Busca", "a12_organizacao": "Organização por arquiteto, projeto e tipo", "a12_visualizacao": "Visualização das pranchas",
          "a12_informacoes": "Informações de cada folha", "a12_download": "Processo para baixar", "a12_celular": "Uso no celular",
          "a15_resolucao": "Resolução e nitidez", "a15_legibilidade": "Legibilidade", "a15_fidelidade": "Fidelidade ao original",
          "a15_informacoes": "Informações que acompanham", "a15_formato": "Formato do arquivo"}
DISTRIBUICOES = ("a1", "a2", "a4", "a7", "a8", "a9", "a11", "a19")
ABERTAS = {"a5": "O que vai produzir", "a17": "O que gostaria de encontrar no acervo", "a18": "O que melhorar"}
NOTA_METODO = ("Pesquisa autorrespondida, enviada por e-mail a quem baixou material do acervo pelo site. Os resultados descrevem quem "
               "respondeu, não todos que baixaram. Percentuais sobre quem respondeu a cada pergunta (\"Não usei\" e \"Não sei avaliar\" ficam "
               "fora da base). UMUX-Lite: índice curto de usabilidade de 0 a 100, das perguntas 13 e 14 ((p13 − 1 + p14 − 1) / 8 × 100). "
               "Com menos de 5 respostas, os números aparecem, mas são só um indício: não comparamos com o período anterior nem traçamos a série.")


# ---------------------------------------------------------------- perguntas e correspondência (mesma máquina da visita)
def _perguntas() -> dict:
    out = {}
    for k, v in MAPA.get("campos", {}).items():
        t, esc = v.get("tipo"), v.get("escala") or []
        forma = {"LINEAR_SCALE": "nps" if esc and esc[-1] == 10 else "escala5", "MATRIX_ROW": "matriz", "CHECKBOXES": "multipla",
                 "MULTIPLE_CHOICE": "escolha", "DROPDOWN": "escolha", "TEXTAREA": "texto", "INPUT_TEXT": "texto", "INPUT_EMAIL": "email",
                 "HIDDEN_FIELD": "escondido"}.get(t, "texto")
        out[k] = {"forma": forma, "rotulo": v.get("label", k), "curto": CURTOS.get(k) or TITULOS.get(k) or re.sub(r"^\d+\.\s*", "", v.get("label", k)),
                  "opcoes": list((v.get("opcoes") or {}).keys()), "pergunta": v.get("pergunta", "")}
    return out


PERGUNTAS = _perguntas()


def _indices() -> tuple[dict, dict, dict]:
    rot, lin, key = {}, {}, {}
    for k, v in MAPA.get("campos", {}).items():
        if v.get("tipo") == "MATRIX_ROW":
            lin[pq._norm(v.get("label"))] = k
            rot.setdefault(pq._norm(v.get("pergunta")), "__matriz__")
            if v.get("webhook_key"):
                key[v["webhook_key"]] = "__matriz__"
        elif v.get("tipo") != "HIDDEN_FIELD":
            rot[pq._norm(v.get("label"))] = k
            if v.get("webhook_key"):
                key[v["webhook_key"]] = k
    return rot, lin, key


ROT, LIN, KEYS = _indices()
BASE = (PERGUNTAS, ROT, LIN, KEYS)


def normalizar(campos: list, mapa: dict | None = None) -> tuple[dict, list]:
    return pq.normalizar(campos, mapa, None, base=BASE)


# ---------------------------------------------------------------- utilidades
def _cfg(con, chave: str, padrao: str = "") -> str:
    return pq._cfg(con, "pesquisa_acervo." + chave, padrao)


def _cfg_int(con, chave: str, padrao: int) -> int:
    return pq._cfg_int(con, "pesquisa_acervo." + chave, padrao)


def _estado(con, chave: str, padrao: str = "") -> str:
    return pq._estado(con, "acervo_" + chave, padrao)


def _estado_set(con, chave: str, valor: str) -> None:
    pq._estado_set(con, "acervo_" + chave, valor)


def _hash(email: str) -> str:
    return hashlib.sha256(("camp-pesquisa-acervo|" + (email or "").strip().lower()).encode()).hexdigest()


def _local_utc(s) -> datetime | None:
    """uso_download.recebida_em (hora de São Paulo, como o site grava) → UTC sem fuso."""
    d = pq._dt(str(s or "").replace("T", " ")[:19])
    if not d:
        return None
    if d.tzinfo:
        return d.astimezone(timezone.utc).replace(tzinfo=None)
    return d.replace(tzinfo=pq.FUSO).astimezone(timezone.utc).replace(tzinfo=None)


def link(con, origem_id, token: str) -> str:
    base = _cfg(con, "tally_url", "https://tally.so/r/o9GYK1").strip() or "https://tally.so/r/o9GYK1"
    return base + ("&" if "?" in base else "?") + urlencode({"download": str(origem_id), "convite": token})


def form_id(url: str) -> str:
    m = re.search(r"tally\.so/(?:r|forms)/([A-Za-z0-9]{3,20})", url or "")
    return m.group(1) if m else ""


def _sql_teste(con) -> str:
    try:
        from .rotas_uso import sql_teste
        return sql_teste(con)
    except Exception:  # noqa: BLE001
        return "0"


def _material(titulos: list[str]) -> str:
    vistos = []
    for t in titulos:
        if t and t not in vistos:
            vistos.append(t)
    if not vistos:
        return "material do acervo"
    return vistos[0][:120] + (f" e mais {len(vistos) - 1}" if len(vistos) > 1 else "")


# ---------------------------------------------------------------- quem recebe
def _por_email(con, desde: datetime, ate: datetime) -> dict:
    """Downloads válidos (com e-mail, não anonimizados, não apagados, sem teste) entre desde e ate (UTC), agrupados por e-mail:
    {email: {"ultimo": linha mais recente, "primeiro_utc", "titulos": [mais recente primeiro]}}."""
    ini = (desde.replace(tzinfo=timezone.utc).astimezone(pq.FUSO) - timedelta(days=1)).strftime("%Y-%m-%d")
    grupos: dict = {}
    sql = (f"SELECT u.id, u.origem_id, u.recebida_em, u.nome, u.email, u.material_codigo, COALESCE(i.titulo, p.titulo) AS titulo "
           f"FROM uso_download u {JUNCAO} WHERE u.apagada=0 AND u.anonimizada=0 AND u.email IS NOT NULL AND u.email<>'' "
           f"AND u.recebida_em >= ? AND NOT {_sql_teste(con)} ORDER BY u.recebida_em DESC, u.id DESC")
    for r in con.execute(sql, (ini,)):
        t = _local_utc(r["recebida_em"])
        if not t or t < desde or t > ate:
            continue
        em = r["email"].strip().lower()
        g = grupos.setdefault(em, {"ultimo": dict(r), "ultimo_utc": t, "primeiro_utc": t, "titulos": []})
        g["primeiro_utc"] = min(g["primeiro_utc"], t)
        tit = (r["titulo"] or "").strip()
        g["titulos"].append(f"{tit} — {r['material_codigo']}" if tit and r["material_codigo"] else (tit or (r["material_codigo"] or "")))
    return grupos


def _ja_convidados(con, agora: datetime) -> set:
    dias = max(1, _cfg_int(con, "intervalo_dias", 90))
    corte = pq._fmt(agora - timedelta(days=dias))
    return {r[0] for r in con.execute("SELECT email_hash FROM pesquisa_acervo_convite WHERE email_hash IS NOT NULL AND COALESCE(enviado_em, criado_em) >= ?", (corte,))}


def elegiveis(con, agora: datetime | None = None, retroativo: bool = False) -> list[dict]:
    """Quem recebe o convite agora. Automático: o primeiro download do e-mail na janela já passou de `atraso_horas`. Retroativo:
    todos os downloads dos últimos `retroativo_meses` (também respeitando o atraso). Um por e-mail (intervalo_dias), sem descadastrados.
    → [{uso_id, origem_id, email, nome, material, baixado_em, quando}] (e-mail só aqui dentro)."""
    agora = agora or pq._agora()
    atraso = timedelta(hours=max(0, _cfg_int(con, "atraso_horas", 3)))
    if retroativo:
        desde = agora - timedelta(days=round(max(1, min(120, _cfg_int(con, "retroativo_meses", 24))) * 30.44))
    else:
        desde = agora - timedelta(days=max(1, _cfg_int(con, "janela_dias", 2))) - atraso
    fora = pq._descadastrados(con)
    ja = _ja_convidados(con, agora)
    out = []
    for em, g in _por_email(con, desde, agora).items():
        if em in fora or _hash(em) in ja:
            continue
        if g["primeiro_utc"] + atraso > agora:
            continue
        u = g["ultimo"]
        out.append({"uso_id": u["id"], "origem_id": u["origem_id"], "email": em, "nome": u["nome"] or "", "material": _material(g["titulos"]),
                    "baixado_em": str(u["recebida_em"] or "")[:19], "quando": pq._fmt(g["primeiro_utc"] + atraso)})
    out.sort(key=lambda e: e["baixado_em"], reverse=True)
    return out


def lembretes(con, agora: datetime | None = None, so_retroativos: bool = False) -> list[dict]:
    agora = agora or pq._agora()
    dias = _cfg_int(con, "lembrete_dias", 3)
    if dias <= 0:
        return []
    fora = pq._descadastrados(con)
    out = []
    for r in con.execute("SELECT c.*, u.email, u.anonimizada, u.apagada FROM pesquisa_acervo_convite c LEFT JOIN uso_download u ON u.id=c.uso_id "
                         "WHERE c.situacao='enviado' AND c.respondido_em IS NULL AND c.lembrete_em IS NULL AND c.enviado_em <= ? AND c.enviado_em >= ?"
                         + (" AND c.retroativo=1" if so_retroativos else ""),
                         (pq._fmt(agora - timedelta(days=dias)), pq._fmt(agora - timedelta(days=dias + 14)))):
        em = (r["email"] or "").strip().lower()
        if not em or r["anonimizada"] or r["apagada"] or em in fora:
            continue
        out.append({"token": r["token"], "origem_id": r["origem_id"], "material": r["material"] or "", "baixado_em": r["baixado_em"] or "", "email": em})
    return out


def oferta(con) -> dict:
    try:
        from . import vouchers
        d = vouchers.oferta_pesquisa(con, "acervo")
    except Exception:  # noqa: BLE001
        d = None
    try:
        pct, val = int((d or {}).get("pct") or 0), int((d or {}).get("validade_meses") or 0)
    except (TypeError, ValueError):
        pct, val = 0, 0
    if not 1 <= pct <= 100:
        return {"ativa": False, "pct": 0, "validade_meses": 0, "desconto": "", "validade_voucher": ""}
    vt = (f"{val} mês" if val == 1 else f"{val} meses") if 1 <= val <= 36 else ""
    return {"ativa": True, "pct": pct, "validade_meses": val if vt else 0, "desconto": f"{pct}%", "validade_voucher": vt}


def _data_br(s: str) -> str:
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", s or "")
    return f"{m.group(3)}/{m.group(2)}/{m.group(1)}" if m else ""


def _post(con, wp, origem_id, url: str, material: str, baixado_em: str, lembrete: bool, of: dict) -> tuple[str, str]:
    """→ ('enviado'|'sem_email'|'descadastrado'|'nao_existe'|'sem_template'|'sem_chave'|'sem_rota'|'erro', detalhe)."""
    corpo = {"tipo": "acervo", "download": int(origem_id or 0), "link": url, "lembrete": 1 if lembrete else 0,
             "material": material[:160], "data_download": _data_br(baixado_em)}
    if of.get("ativa"):
        corpo.update(desconto_pct=of["pct"], validade_meses=of["validade_meses"])
    try:
        r = wp.h.post(pq.ROTA_CONVITE, json=corpo)
    except Exception as e:  # noqa: BLE001  (inclui SitePausado do portão)
        return "erro", type(e).__name__
    try:
        d = r.json() if callable(getattr(r, "json", None)) else {}
    except Exception:  # noqa: BLE001
        d = {}
    d = d if isinstance(d, dict) else {}
    cod = str(d.get("code") or d.get("codigo") or "")
    if r.status_code < 400 and d.get("enviado"):
        return "enviado", ""
    if r.status_code == 404 and cod in ("rest_no_route", ""):
        return "sem_rota", "O site ainda não manda o convite da pesquisa"
    if cod == "camp_pesquisa_download_nao_existe":
        return "nao_existe", "O site não tem esse download"
    if r.status_code == 404 or (r.status_code < 400 and not d.get("enviado")):
        return "sem_rota", f"O site ainda não manda o convite da pesquisa do acervo (plugin da CAMP {VERSAO_SITE} ou mais novo)"
    if cod == "camp_sender_sem_template":
        return "sem_template", (f"O modelo {TEMPLATE_LEMBRETE} (Pesquisa do acervo — lembrete) não tem ID no Sender" if lembrete
                                else f"O modelo {TEMPLATE} (Pesquisa do acervo — convite) não tem ID no Sender")
    if cod == "camp_sender_sem_chave":
        return "sem_chave", "O site está sem a chave do Sender"
    if cod == "camp_pesquisa_sem_email":
        return "sem_email", "Download sem e-mail no site"
    if cod == "camp_pesquisa_descadastrado":
        return "descadastrado", "A pessoa cancelou a inscrição no Sender"
    return "erro", f"O site respondeu {r.status_code}" + (f" ({cod})" if cod else "")


PARA = ("sem_template", "sem_chave", "sem_rota", "erro")


def _mandar(con, wp, alvos: list, agora: datetime, of: dict, retro: bool, out: dict) -> None:
    for e in alvos:
        tok = secrets.token_urlsafe(16)
        sit, det = _post(con, wp, e["origem_id"], link(con, e["origem_id"], tok), e["material"], e["baixado_em"], False, of)
        if sit in PARA:
            out["parou"] = sit
            _estado_set(con, "ultimo_problema", f"{sit}|{det}|{pq._fmt(agora)}")
            return
        con.execute("INSERT INTO pesquisa_acervo_convite (token, uso_id, origem_id, email_hash, material, baixado_em, enviado_em, situacao, erro, retroativo) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (tok, e["uso_id"], e["origem_id"], _hash(e["email"]), e["material"], e["baixado_em"], pq._fmt(agora) if sit == "enviado" else None,
                     sit if sit in ("enviado", "sem_email", "descadastrado") else "erro", det or None, 1 if retro else 0))
        con.commit()
        out["enviados" if sit == "enviado" else "pulados"] += 1


def enviar_convites(con=None, wp=None, agora: datetime | None = None, limite: int = POR_RODADA) -> dict:
    """Uma volta: fila de "Enviar para todos que já baixaram" (anda mesmo com o envio desligado), convites automáticos (só com
    envio_ativo) e lembretes. Para quando falta modelo, chave, rota ou o site recusa. Nunca levanta."""
    fechar = con is None
    con = con or connect()
    out = {"enviados": 0, "lembretes": 0, "pulados": 0, "retroativos": 0, "parou": "", "desligado": False}
    try:
        ativo = _cfg(con, "envio_ativo", "0") == "1"
        retro = _estado(con, "retro_pendente") == "1"
        out["desligado"] = not ativo
        tem_retro = con.execute("SELECT 1 FROM pesquisa_acervo_convite WHERE retroativo=1 AND situacao='enviado' AND respondido_em IS NULL AND lembrete_em IS NULL LIMIT 1").fetchone()
        if not ativo and not retro and not tem_retro:
            return out
        wp = wp or pq._wp()
        agora = agora or pq._agora()
        of = oferta(con)
        if retro:
            alvos = elegiveis(con, agora, retroativo=True)
            antes = out["enviados"] + out["pulados"]
            _mandar(con, wp, alvos[:limite], agora, of, True, out)
            out["retroativos"] = out["enviados"] + out["pulados"] - antes
            if not out["parou"] and len(alvos) <= limite:
                _estado_set(con, "retro_pendente", "")
                _estado_set(con, "retro_fim", pq._fmt(agora))
            con.commit()
        if ativo and not out["parou"]:
            _mandar(con, wp, elegiveis(con, agora)[:limite], agora, of, False, out)
        if not out["parou"]:
            for l in lembretes(con, agora, so_retroativos=not ativo)[:limite]:
                sit, det = _post(con, wp, l["origem_id"], link(con, l["origem_id"], l["token"]), l["material"], l["baixado_em"], True, of)
                if sit in PARA:
                    out["parou"] = sit
                    _estado_set(con, "ultimo_problema", f"{sit}|{det}|{pq._fmt(agora)}")
                    break
                con.execute("UPDATE pesquisa_acervo_convite SET lembrete_em=?, erro=? WHERE token=?", (pq._fmt(agora), det or None, l["token"]))
                con.commit()
                out["lembretes"] += 1 if sit == "enviado" else 0
        if not out["parou"]:
            _estado_set(con, "ultimo_problema", "")
        con.commit()
    except Exception as e:  # noqa: BLE001
        out["parou"] = "erro"
        registrar(logging.WARNING, "pesquisa_acervo_convites", "Convites da pesquisa do acervo com problema", erro=type(e).__name__)
    finally:
        if fechar:
            con.close()
    if out["enviados"] or out["lembretes"]:
        registrar(logging.INFO, "pesquisa_acervo_convites", "Convites da pesquisa do acervo enviados", enviados=out["enviados"], lembretes=out["lembretes"], retroativos=out["retroativos"])
    return out


def retroativo_previa(con, agora: datetime | None = None) -> dict:
    """Simulação de "Enviar para todos que já baixaram": por mês do download mais recente, e-mails distintos e a lista mascarada."""
    alvos = elegiveis(con, agora, retroativo=True)
    meses: dict = {}
    for e in alvos:
        k = e["baixado_em"][:7]
        meses[k] = meses.get(k, 0) + 1
    return {"meses_alcance": max(1, min(120, _cfg_int(con, "retroativo_meses", 24))), "total": len(alvos),
            "por_mes": [{"mes": k, "rotulo": f"{k[5:7]}/{k[:4]}", "n": v} for k, v in sorted(meses.items(), reverse=True)],
            "lista": [{"email": pq._mascara(e["email"]), "material": e["material"], "baixado_em": _data_br(e["baixado_em"])} for e in alvos[:300]],
            "pendente": _estado(con, "retro_pendente") == "1",
            "ja_enviados": con.execute("SELECT COUNT(*) FROM pesquisa_acervo_convite WHERE retroativo=1 AND situacao='enviado'").fetchone()[0],
            "oferta": oferta(con)}   # CAMP-MELHORIAS-9: a simulação (POST) também diz a oferta


def enviar_retroativo_fundo() -> None:
    """Fila em segundo plano, em lotes de 10 (cada escrita no site espera o portão). Para quando acaba ou o site recusa."""
    for _ in range(1000):
        con = connect()
        try:
            if _estado(con, "retro_pendente") != "1":
                return
            r = enviar_convites(con, limite=10)
            if r.get("parou") or not r.get("retroativos"):
                return
        finally:
            con.close()


# ---------------------------------------------------------------- indicadores
def _respostas(con, de: str, ate: str) -> list[dict]:
    ini = datetime.fromisoformat(de + "T00:00:00").replace(tzinfo=pq.FUSO).astimezone(timezone.utc).replace(tzinfo=None)
    fim = datetime.fromisoformat(ate + "T00:00:00").replace(tzinfo=pq.FUSO).astimezone(timezone.utc).replace(tzinfo=None) + timedelta(days=1)
    mapa = pq._mapa_editado(con)
    out = []
    for r in con.execute("SELECT * FROM pesquisa_resposta WHERE tipo='acervo' AND teste=0 AND duplicada=0 AND respondida_em >= ? AND respondida_em < ? ORDER BY respondida_em",
                         (pq._fmt(ini), pq._fmt(fim))):
        v, _ = normalizar(json.loads(r["campos"] or "[]"), mapa)
        local = (pq._dt(r["respondida_em"]) or pq._agora()).replace(tzinfo=timezone.utc).astimezone(pq.FUSO)
        out.append({"id": r["id"], "dia": local.date(), "quando": local.strftime("%d/%m/%Y %H:%M"), "convite": r["convite"] or "", "v": v})
    return out


def _contagem(rs: list, ch: str) -> dict:
    p = PERGUNTAS[ch]
    cont = {o: 0 for o in p["opcoes"]}
    outros = n = 0
    for r in rs:
        v = r["v"].get(ch)
        if v in (None, "", []):
            continue
        n += 1
        for x in (v if isinstance(v, list) else [v]):
            alvo = next((o for o in cont if pq._norm(o) == pq._norm(x)), None)
            if alvo:
                cont[alvo] += 1
            else:
                outros += 1
    itens = [{"rotulo": o, "n": c, "pct": pq._pct(c, n)} for o, c in cont.items()]
    if outros:
        itens.append({"rotulo": "Outras respostas", "n": outros, "pct": pq._pct(outros, n)})
    return {"chave": ch, "titulo": TITULOS.get(ch, p["curto"]), "pergunta": p["rotulo"], "n": n, "multipla": p["forma"] == "multipla", "itens": itens}


def _escala(rs: list, ch: str) -> dict:
    vs = [r["v"][ch] for r in rs if isinstance(r["v"].get(ch), int)]
    return {"n": len(vs), "media": pq._media(vs), "pct45": pq._pct(sum(1 for x in vs if x >= 4), len(vs)), "dist": [sum(1 for x in vs if x == k) for k in range(1, 6)]}


def _matriz(rs: list, prefixo: str) -> list:
    out = []
    for ch in [k for k in PERGUNTAS if k.startswith(prefixo)]:
        vs = [r["v"][ch] for r in rs if isinstance(r["v"].get(ch), int)]
        out.append({"chave": ch, "rotulo": PERGUNTAS[ch]["curto"], "texto": PERGUNTAS[ch]["rotulo"], "n": len(vs), "media": pq._media(vs),
                    "pct45": pq._pct(sum(1 for x in vs if x >= 4), len(vs)), "na": sum(1 for r in rs if r["v"].get(ch) == "na")})
    return out


def umux(rs: list) -> dict:
    """UMUX-Lite (escala de 5 pontos): por pessoa ((a13 − 1) + (a14 − 1)) / 8 × 100; média de quem respondeu as duas."""
    vs = [((r["v"]["a13"] - 1) + (r["v"]["a14"] - 1)) / 8 * 100 for r in rs if isinstance(r["v"].get("a13"), int) and isinstance(r["v"].get("a14"), int)]
    return {"n": len(vs), "valor": round(sum(vs) / len(vs), 1) if vs else None}


def _nps(rs: list) -> dict:
    vs = [r["v"]["a16"] for r in rs if isinstance(r["v"].get("a16"), int)]
    pr, ne, de = sum(1 for x in vs if x >= 9), sum(1 for x in vs if 7 <= x <= 8), sum(1 for x in vs if x <= 6)
    return {"n": len(vs), "valor": pq._nps_valor(vs), "promotores": pr, "neutros": ne, "detratores": de,
            "pct_promotores": pq._pct(pr, len(vs)), "pct_neutros": pq._pct(ne, len(vs)), "pct_detratores": pq._pct(de, len(vs))}


def calcular(rs: list, convites: int | None = None, respondidos: int | None = None) -> dict:
    n = len(rs)
    contato = _contagem(rs, "a6")
    sim = next((i for i in contato["itens"] if pq._norm(i["rotulo"]) == "sim"), {"n": 0, "pct": None})
    out = {"n": n, "insuficiente": n < pq.N_MIN, "poucas": 0 < n < pq.N_MIN, "atendeu": _escala(rs, "a3"), "facilidade": _escala(rs, "a10"), "umux": umux(rs), "nps": _nps(rs),
           "aspectos_site": _matriz(rs, "a12_"), "qualidade": _matriz(rs, "a15_"), "distribuicoes": [_contagem(rs, ch) for ch in DISTRIBUICOES],
           "contato": {"n": contato["n"], "sim": sim["n"], "pct": sim["pct"]}}
    if convites is not None:
        out["taxa_resposta"] = {"convites": convites, "respondidos": respondidos or 0, "pct": pq._pct(respondidos or 0, convites)}
    return out


def _kpis(a: dict) -> dict:
    return {"n": a["n"], "atendeu_media": a["atendeu"]["media"], "facilidade_media": a["facilidade"]["media"], "umux": a["umux"]["valor"],
            "nps": a["nps"]["valor"], "taxa_resposta": (a.get("taxa_resposta") or {}).get("pct")}


def _taxa(con, de: str, ate: str) -> tuple[int, int]:
    ini = datetime.fromisoformat(de + "T00:00:00").replace(tzinfo=pq.FUSO).astimezone(timezone.utc).replace(tzinfo=None)
    fim = datetime.fromisoformat(ate + "T00:00:00").replace(tzinfo=pq.FUSO).astimezone(timezone.utc).replace(tzinfo=None) + timedelta(days=1)
    r = con.execute("SELECT COUNT(*), SUM(CASE WHEN respondido_em IS NOT NULL THEN 1 ELSE 0 END) FROM pesquisa_acervo_convite "
                    "WHERE situacao='enviado' AND enviado_em >= ? AND enviado_em < ?", (pq._fmt(ini), pq._fmt(fim))).fetchone()
    return int(r[0] or 0), int(r[1] or 0)


def _serie(rs: list, de: date, ate: date, n_min: int = pq.N_MIN) -> dict:
    mensal = (ate - de).days > 120
    grupos: dict = {}
    for r in rs:
        k = r["dia"].strftime("%Y-%m") if mensal else (r["dia"] - timedelta(days=r["dia"].weekday())).isoformat()
        grupos.setdefault(k, []).append(r)
    pontos = []
    cur = de.replace(day=1) if mensal else de - timedelta(days=de.weekday())
    while cur <= ate:
        k = cur.strftime("%Y-%m") if mensal else cur.isoformat()
        g = grupos.get(k, [])
        ok = len(g) >= n_min                         # ponto da série só com respostas suficientes
        pontos.append({"chave": k, "rotulo": cur.strftime("%m/%Y") if mensal else cur.strftime("%d/%m"), "n": len(g),
                       "nps": _nps(g)["valor"] if ok else None, "umux": umux(g)["valor"] if ok else None,
                       "atendeu": _escala(g, "a3")["media"] if ok else None})
        cur = (cur.replace(day=28) + timedelta(days=4)).replace(day=1) if mensal else cur + timedelta(days=7)
    return {"escala": "mes" if mensal else "semana", "pontos": pontos}


def trechos(rs: list, n: int = 6) -> list:
    cands = []
    for r in rs:
        for ch in ("a18", "a17", "a5"):
            t = r["v"].get(ch) or ""
            if len(t) >= 20:
                cands.append({"campo": ABERTAS[ch], "texto": pq.limpar_pii(t)[:400]})
    cands.sort(key=lambda c: -min(len(c["texto"]), 240))
    vistos, out = set(), []
    for c in cands:
        if c["texto"] not in vistos:
            vistos.add(c["texto"])
            out.append(c)
        if len(out) >= n:
            break
    return out


def painel(con, preset: str = "trimestre", de: str = "", ate: str = "", comparar: bool = True) -> dict:
    d1, d2 = pq.periodo(preset, de, ate)
    nm = pq.n_minimo(con)
    rs = _respostas(con, d1.isoformat(), d2.isoformat())
    cv, rp = _taxa(con, d1.isoformat(), d2.isoformat())
    atual = calcular(rs, cv, rp)
    atual["poucas"] = 0 < atual["n"] < nm
    out = {"tipo": "acervo", "periodo": {"de": d1.isoformat(), "ate": d2.isoformat(), "preset": preset or "personalizado"}, "atual": atual,
           "serie": _serie(rs, d1, d2, nm), "n_min": nm, "nota_metodo": NOTA_METODO, "trechos": trechos(rs), "kpis": _kpis(atual),
           "total_guardadas": con.execute("SELECT COUNT(*) FROM pesquisa_resposta WHERE tipo='acervo'").fetchone()[0]}
    if comparar:
        dias = (d2 - d1).days + 1
        p2, p1 = d1 - timedelta(days=1), d1 - timedelta(days=dias)
        ra = _respostas(con, p1.isoformat(), p2.isoformat())
        ant = calcular(ra, *_taxa(con, p1.isoformat(), p2.isoformat()))
        out["anterior"] = {"de": p1.isoformat(), "ate": p2.isoformat(), "n": ant["n"], "kpis": _kpis(ant)}
        out["deltas"] = pq.deltas(out["kpis"], out["anterior"]["kpis"], atual["n"], ant["n"], nm)
    return out


def abertas(con, preset="trimestre", de="", ate="", q="") -> dict:
    d1, d2 = pq.periodo(preset, de, ate)
    out = []
    for r in _respostas(con, d1.isoformat(), d2.isoformat()):
        txts = {ch: r["v"][ch] for ch in ABERTAS if r["v"].get(ch)}
        if not txts or (q and pq._norm(q) not in pq._norm(" ".join(txts.values()))):
            continue
        out.append({"id": r["id"], "quando": r["quando"], "nps": r["v"].get("a16"), "atendeu": r["v"].get("a3"),
                    "textos": [{"campo": ABERTAS[ch], "chave": ch, "texto": t} for ch, t in txts.items()]})
    out.reverse()
    return {"itens": out[:500], "total": len(out)}


def contatos(con, preset="trimestre", de="", ate="") -> dict:
    """Quem respondeu "Sim" em "podemos entrar em contato sobre o trabalho" (a6): a pessoa vem do download ligado ao convite.
    Só admin e master (a tela toda). Sem convite (resposta pelo link aberto) ou download anonimizado: aparece sem a pessoa."""
    d1, d2 = pq.periodo(preset, de, ate)
    out = []
    for r in _respostas(con, d1.isoformat(), d2.isoformat()):
        if pq._norm(r["v"].get("a6") or "") != "sim":
            continue
        p = None
        if r["convite"]:
            p = con.execute("SELECT u.nome, u.email, u.instituicao, u.anonimizada, u.apagada FROM pesquisa_acervo_convite c JOIN uso_download u ON u.id=c.uso_id "
                            "WHERE c.token=?", (r["convite"],)).fetchone()
        ok = p and not p["anonimizada"] and not p["apagada"]
        out.append({"id": r["id"], "quando": r["quando"], "nome": (p["nome"] or "") if ok else "", "email": (p["email"] or "") if ok else "",
                    "instituicao": (p["instituicao"] or "") if ok else "", "producao": r["v"].get("a5") or "", "usos": r["v"].get("a1") or [],
                    "sem_pessoa": not ok})
    out.reverse()
    return {"itens": out, "total": len(out)}


# ---------------------------------------------------------------- rotas (só admin e master)
def _situacao(con) -> dict:
    prob = _estado(con, "ultimo_problema")
    sit, det, quando = (prob.split("|") + ["", "", ""])[:3] if prob else ("", "", "")
    return {"envio_ativo": _cfg(con, "envio_ativo", "0") == "1", "problema": sit, "problema_texto": det, "problema_em": quando,
            "convites": con.execute("SELECT COUNT(*) FROM pesquisa_acervo_convite WHERE situacao='enviado'").fetchone()[0],
            "respostas": con.execute("SELECT COUNT(*) FROM pesquisa_resposta WHERE tipo='acervo'").fetchone()[0],
            "ultima_busca": pq._estado(con, "ultima_busca"), "ultimo_erro": pq._estado(con, "ultimo_erro"),
            "versao_site": VERSAO_SITE, "template": TEMPLATE, "template_lembrete": TEMPLATE_LEMBRETE, "tally_url": _cfg(con, "tally_url", "")}


@router.get("")
def ver_painel(preset: str = "trimestre", de: str = "", ate: str = "", comparar: int = 1, u: dict = Depends(auth.exige("admin"))) -> dict:
    con = connect()
    try:
        out = painel(con, preset, de, ate, bool(comparar))
        out["situacao"] = _situacao(con)
        return out
    finally:
        con.close()


@router.get("/abertas")
def ver_abertas(preset: str = "trimestre", de: str = "", ate: str = "", q: str = "", u: dict = Depends(auth.exige("admin"))) -> dict:
    con = connect()
    try:
        return abertas(con, preset, de, ate, q)
    finally:
        con.close()


@router.get("/contatos")
def ver_contatos(preset: str = "trimestre", de: str = "", ate: str = "", u: dict = Depends(auth.exige("admin"))) -> dict:
    con = connect()
    try:
        return contatos(con, preset, de, ate)
    finally:
        con.close()


@router.get("/convites")
def ver_convites(u: dict = Depends(auth.exige("admin"))) -> dict:
    """Quem receberia agora (simulação; e-mail mascarado), lembretes e os últimos convites."""
    con = connect()
    try:
        prev = [{"email": pq._mascara(e["email"]), "material": e["material"], "baixado_em": _data_br(e["baixado_em"]), "quando": e["quando"]} for e in elegiveis(con)]
        lem = [{"email": pq._mascara(l["email"]), "material": l["material"]} for l in lembretes(con)]
        ult = [dict(retroativo=bool(r["retroativo"]), material=r["material"] or "", baixado_em=_data_br(r["baixado_em"] or ""), enviado_em=r["enviado_em"],
                    lembrete_em=r["lembrete_em"], situacao=r["situacao"], respondido=bool(r["respondido_em"]), erro=r["erro"] or "")
               for r in con.execute("SELECT * FROM pesquisa_acervo_convite ORDER BY COALESCE(enviado_em, criado_em) DESC LIMIT 100")]
        return {"receberiam": prev, "lembretes": lem, "oferta": oferta(con), "ultimos": ult, "situacao": _situacao(con)}
    finally:
        con.close()


class Retroativo(BaseModel):
    enviar: bool = False


@router.get("/retroativo")
def ver_retroativo(u: dict = Depends(auth.exige("admin"))) -> dict:
    con = connect()
    try:
        return dict(retroativo_previa(con), oferta=oferta(con))
    finally:
        con.close()


@router.post("/retroativo")
def pedir_retroativo(corpo: Retroativo, tarefas: BackgroundTasks, u: dict = Depends(auth.exige("admin"))) -> dict:
    """Sem `enviar`: simulação (nada sai). Com `enviar`: fila em segundo plano (TR38 agora, TR39 depois de lembrete_dias)."""
    con = connect()
    try:
        prev = retroativo_previa(con)
        if not corpo.enviar:
            return dict(prev, simulado=True)
        if not pq._tem_site(con):
            raise HTTPException(409, "O painel ainda não tem a senha do site")
        if not prev["total"]:
            return dict(prev, simulado=False, na_fila=0)
        _estado_set(con, "retro_pendente", "1")
        _estado_set(con, "retro_inicio", pq._fmt(pq._agora()))
        con.commit()
        registrar(logging.INFO, "pesquisa_acervo_retroativo", "Convites a quem já baixou na fila", total=prev["total"])
    finally:
        con.close()
    tarefas.add_task(enviar_retroativo_fundo)
    return dict(prev, simulado=False, na_fila=prev["total"], pendente=True)


CFG = {"envio_ativo": "bool", "atraso_horas": "int", "intervalo_dias": "int", "lembrete_dias": "int", "janela_dias": "int", "retroativo_meses": "int", "tally_url": "url"}
LIMITES = {"atraso_horas": (0, 168), "intervalo_dias": (1, 730), "lembrete_dias": (0, 30), "janela_dias": (1, 60), "retroativo_meses": (1, 120)}


def _cfg_tudo(con) -> dict:
    out = {}
    for k, t in CFG.items():
        v = _cfg(con, k, "")
        out[k] = (v == "1") if t == "bool" else (int(v) if t == "int" and v.strip().isdigit() else v)
    return out


@router.get("/config")
def ver_config(u: dict = Depends(auth.exige("admin"))) -> dict:
    con = connect()
    try:
        out = {"config": _cfg_tudo(con), "situacao": _situacao(con), "site": None, "oferta": oferta(con)}
        if pq._tem_site(con):
            try:
                r = pq._wp().h.get(pq.ROTA_CONFIG)
                if r.status_code == 404:
                    out["site"] = {"sem_rota": True}
                elif r.status_code < 400:
                    d = r.json()
                    fid = form_id(out["config"].get("tally_url") or "")
                    fos = d.get("formularios") if isinstance(d.get("formularios"), list) else None
                    out["site"] = {"segredo_configurado": bool(d.get("segredo_configurado")), "webhook_url": str(d.get("webhook_url") or ""),
                                   "convite_configurado": bool(d.get("acervo_convite_configurado")), "lembrete_configurado": bool(d.get("acervo_lembrete_configurado")),
                                   "site_novo": fos is not None,
                                   "formulario_reconhecido": bool(fos and any(f.get("id") == fid and f.get("tipo") == "acervo" for f in fos))}
            except Exception as e:  # noqa: BLE001
                out["site"] = {"erro": type(e).__name__}
        return out
    finally:
        con.close()


class Config(BaseModel):
    envio_ativo: bool | None = None
    atraso_horas: int | None = None
    intervalo_dias: int | None = None
    lembrete_dias: int | None = None
    janela_dias: int | None = None
    retroativo_meses: int | None = None
    tally_url: str | None = None


@router.put("/config")
def salvar_config(corpo: Config, u: dict = Depends(auth.exige("admin"))) -> dict:
    d = corpo.model_dump(exclude_none=True)
    con = connect()
    try:
        for k, v in d.items():
            t = CFG[k]
            if t == "int":
                lo, hi = LIMITES[k]
                if not lo <= int(v) <= hi:
                    raise HTTPException(400, f"{k}: use um número de {lo} a {hi}")
                v = str(int(v))
            elif t == "bool":
                v = "1" if v else "0"
            else:
                v = str(v).strip()
                p = urlsplit(v)
                if v and (p.scheme != "https" or not p.netloc or "@" in v):
                    raise HTTPException(400, f"{k}: use um endereço https")
            con.execute("INSERT OR IGNORE INTO configuracao (chave, valor, descricao, sensivel) VALUES (?, '', '', 0)", ("pesquisa_acervo." + k,))
            con.execute("UPDATE configuracao SET valor=? WHERE chave=?", (v, "pesquisa_acervo." + k))
        con.commit()
        site = None
        fid = form_id(d.get("tally_url") or "")
        if fid and pq._tem_site(con):          # o site passa a reconhecer o formulário novo como "acervo" (contrato 1.42, opcional)
            try:
                r = pq._wp().h.post(pq.ROTA_CONFIG, json={"formulario": {"id": fid, "tipo": "acervo"}})
                site = {"formulario_reconhecido": r.status_code < 400}
            except Exception as e:  # noqa: BLE001
                site = {"erro": type(e).__name__}
        registrar(logging.INFO, "pesquisa_acervo_config", "Configuração da pesquisa do acervo alterada", campos=",".join(sorted(d)))
        return {"ok": True, "config": _cfg_tudo(con), "site": site}
    finally:
        con.close()


def desligar_pessoa(con, email: str) -> int:
    """LGPD (apagar pessoa): some o hash do e-mail dos convites (o vínculo com o download fica, mas o download é anonimizado). Sem commit."""
    em = (email or "").strip().lower()
    if not em:
        return 0
    try:
        return con.execute("UPDATE pesquisa_acervo_convite SET email_hash=NULL WHERE email_hash=?", (_hash(em),)).rowcount
    except Exception:  # noqa: BLE001  (banco sem a migração 273)
        return 0


# ---------------------------------------------------------------- exportações
def _linhas(p: dict) -> list:
    a, c = p["atual"], pq._cel
    L = [("Período", f"{p['periodo']['de']} a {p['periodo']['ate']}", "", ""), ("Respostas (n)", a["n"], "", ""),
         ("O material atendeu (média 1–5)", c(a["atendeu"]["media"]), a["atendeu"]["n"], ""), ("O material atendeu: % notas 4 e 5", c(a["atendeu"]["pct45"]), a["atendeu"]["n"], ""),
         ("Facilidade de encontrar (média 1–5)", c(a["facilidade"]["media"]), a["facilidade"]["n"], ""),
         ("UMUX-Lite (0–100)", c(a["umux"]["valor"]), a["umux"]["n"], "perguntas 13 e 14"),
         ("NPS do acervo", c(a["nps"]["valor"]), a["nps"]["n"], f"promotores {a['nps']['promotores']} · neutros {a['nps']['neutros']} · detratores {a['nps']['detratores']}"),
         ("Aceitam contato sobre o trabalho (%)", c(a["contato"]["pct"]), a["contato"]["n"], f"{a['contato']['sim']} responderam sim")]
    if a.get("poucas"):
        L.insert(2, ("Aviso", f"poucas respostas (n={a['n']}): ainda é só um indício", "", ""))
    if a.get("taxa_resposta"):
        L.append(("Taxa de resposta (%)", c(a["taxa_resposta"]["pct"]), a["taxa_resposta"]["convites"], f"{a['taxa_resposta']['respondidos']} responderam"))
    for x in a["aspectos_site"]:
        L.append((f"Site: {x['rotulo']} (média)", c(x["media"]), x["n"], f"não usei: {x['na']}"))
    for x in a["qualidade"]:
        L.append((f"Material: {x['rotulo']} (média)", c(x["media"]), x["n"], f"não sei avaliar: {x['na']}"))
    for d in a["distribuicoes"]:
        for i in d["itens"]:
            L.append((f"{d['titulo']}: {i['rotulo']}", c(i["pct"]), d["n"], f"{i['n']} respostas"))
    return L


@router.get("/agregados.csv")
def agregados_csv(preset: str = "trimestre", de: str = "", ate: str = "", u: dict = Depends(auth.exige("admin"))):
    con = connect()
    try:
        p = painel(con, preset, de, ate, False)
    finally:
        con.close()
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["Indicador", "Valor", "Base (n)", "Observação"])
    w.writerows(_linhas(p))
    w.writerow([])
    w.writerow(["Nota de método", NOTA_METODO, "", ""])
    return Response("﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="pesquisa-acervo-indicadores-{p["periodo"]["de"]}-{p["periodo"]["ate"]}.csv"'})


@router.get("/respostas.csv")
def respostas_csv(preset: str = "trimestre", de: str = "", ate: str = "", u: dict = Depends(auth.exige("admin"))):
    """Uma linha por resposta, nas chaves a1…a19. Sem e-mail e sem o token do convite."""
    con = connect()
    try:
        d1, d2 = pq.periodo(preset, de, ate)
        rs = _respostas(con, d1.isoformat(), d2.isoformat())
    finally:
        con.close()
    chaves = [k for k, p in PERGUNTAS.items() if p["forma"] not in ("escondido", "email")]
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["respondida_em", *chaves, "umux_lite"])
    for r in rs:
        n13, n14 = r["v"].get("a13"), r["v"].get("a14")
        w.writerow([r["quando"], *[("; ".join(v) if isinstance(v := r["v"].get(k, ""), list) else ("Não usei / não sei avaliar" if v == "na" else v)) for k in chaves],
                    str(round(((n13 - 1) + (n14 - 1)) / 8 * 100, 1)).replace(".", ",") if isinstance(n13, int) and isinstance(n14, int) else ""])
    return Response("﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="pesquisa-acervo-respostas-{d1}-{d2}.csv"'})
