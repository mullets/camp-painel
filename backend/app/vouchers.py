"""Vouchers de desconto (CAMP-VOUCHER, 29/11/2026; contrato 1.41).

Rafael: "Quem responde [a pesquisa de visita] ganha desconto em alguma próxima atividade nossa. Cria um código de desconto único pra cada
um, válido somente uma vez. Um painel de vouchers de desconto onde colocamos a % de desconto e o porquê. Esse é 'resposta visita João
Marino'. Pode ser 7%." Padrões decididos: 7%, validade 6 meses depois de emitido, não acumula com o desconto de Amigo (vale o maior).

- Campanha = o porquê (motivo) + o % + onde vale (contrato 1.41: lista com ingressos de visitas, cursos e inscrições pagas, cobranças
  avulsas de atividade — nunca Amigos, doações nem patrocínios) + validade (datas e/ou N dias depois de emitido) + limite por pessoa + prefixo do código + acumula.
- Código: PREFIXO-XXXX-XXXX em base32 Crockford (8 caracteres = 40 bits, sem I/L/O/U), único, de uso único. O painel guarda o código (para
  mostrar e mandar por e-mail); ao site vai só o hash sha256('camp-voucher|' + código normalizado) — a mesma conta do site
  (Camp_AAP_Vouchers::hash). O site valida na compra mesmo com o painel desligado e devolve o uso (GET …/vouchers/uso).
- Pesquisa de visita: recompensar_pesquisa() emite UM código por convite (origem_ref 'pesquisa:<convite>') da campanha configurada
  (vouchers.campanha_pesquisa), só se ela estiver ativa, e pede ao SITE o e-mail TR37 "Voucher de desconto" pelo Sender (como os
  outros TR). Sem o modelo no site: o código fica emitido e a tela diz "falta o modelo TR37". oferta_pesquisa() diz ao convite o % e a
  validade; recompensar_resposta(con, convite, ingresso_id) é o que a pesquisa chama.
- LGPD: e-mail e nome só aqui; apagar pessoa anonimiza; log técnico sem e-mail (só mascarado).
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
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from . import auth
from .db import connect

router = APIRouter(prefix="/api/vouchers", tags=["vouchers"])
log = logging.getLogger("camp.vouchers")
SP = ZoneInfo("America/Sao_Paulo")
CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
ONDE = {"ingressos": "Ingressos de visitas", "cursos": "Cursos e inscrições pagas", "cobrancas": "Cobranças avulsas"}   # contrato 1.41: lista
ONDE_EMAIL = {"ingressos": "visitas guiadas", "cursos": "cursos e inscrições pagas", "cobrancas": "outras atividades pagas"}
ONDE_TODOS = "visitas, cursos e outras atividades pagas da CAMP"


def lugares(vale) -> list[str]:
    """'ingressos,cursos' | ['cursos'] | 'todas' (antigo) → lista na ordem de ONDE."""
    if isinstance(vale, str):
        vale = list(ONDE) if vale.strip() in ("", "todas") else re.split(r"[\s,]+", vale)
    v = {str(x) for x in (vale or [])}
    return [k for k in ONDE if k in v]


def onde_vale_texto(vale) -> str:
    """{{onde_vale}}: as três → "visitas, cursos e outras atividades pagas da CAMP"; senão as partes ("visitas guiadas da CAMP")."""
    ls = lugares(vale)
    if len(ls) == len(ONDE):
        return ONDE_TODOS
    p = [ONDE_EMAIL[k] for k in ls] or [ONDE_EMAIL["ingressos"]]
    return (", ".join(p[:-1]) + " e " + p[-1] if len(p) > 1 else p[0]) + " da CAMP"


ROTA = "/wp-json/camp/v1/painel/vouchers"
SITE_ANTIGO = "O site ainda não aceita códigos de desconto: avise quem cuida do site (plugin da CAMP 1.56.0 ou mais novo)."


# ---------------------------------------------------------------- códigos
def normalizar(c: str) -> str:
    c = re.sub(r"[\s\-_.]+", "", str(c or "")).upper()
    return c.translate(str.maketrans({"O": "0", "I": "1", "L": "1"}))


def hash_codigo(c: str) -> str:
    return hashlib.sha256(("camp-voucher|" + normalizar(c)).encode()).hexdigest()


def gerar_codigo(prefixo: str = "CAMP") -> str:
    """PREFIXO-XXXX-XXXX: 8 caracteres Crockford ao acaso (40 bits) do gerador do sistema."""
    p = re.sub(r"[^A-Z0-9]", "", str(prefixo or "CAMP").upper())[:8] or "CAMP"
    s = "".join(secrets.choice(CROCKFORD) for _ in range(8))
    return f"{p}-{s[:4]}-{s[4:]}"


def mascarar_email(e: str | None) -> str:
    e = str(e or "")
    if "@" not in e or e.startswith("@"):
        return "" if not e else "***"
    return e[0] + "***" + e[e.index("@"):]


def _hoje() -> date:
    return datetime.now(SP).date()


def _cfg(con, chave: str, padrao: str = "") -> str:
    r = con.execute("SELECT valor FROM configuracao WHERE chave=?", (chave,)).fetchone()
    return (r[0] if r and r[0] is not None else "") or padrao


def _estado(con, chave: str, padrao: str = "") -> str:
    r = con.execute("SELECT valor FROM voucher_estado WHERE chave=?", (chave,)).fetchone()
    return (r[0] if r and r[0] is not None else "") or padrao


def _estado_set(con, chave: str, valor: str) -> None:
    con.execute("INSERT INTO voucher_estado (chave, valor) VALUES (?,?) ON CONFLICT(chave) DO UPDATE SET valor=excluded.valor", (chave, valor))


def _campanha(con, cid=None, slug: str | None = None) -> dict:
    r = (con.execute("SELECT * FROM voucher_campanha WHERE slug=?", (slug,)).fetchone() if slug
         else con.execute("SELECT * FROM voucher_campanha WHERE id=?", (cid,)).fetchone())
    if not r:
        raise HTTPException(404, "Campanha não existe")
    return dict(r)


def situacao_efetiva(row: dict, hoje: date | None = None) -> str:
    s = row.get("situacao") or "emitido"
    if s in ("emitido", "reservado") and row.get("valido_ate") and str(row["valido_ate"]) < (hoje or _hoje()).isoformat():
        return "expirado"
    return s


def valido_ate(camp: dict, emitido: date | None = None) -> str | None:
    """A data final de um código: o menor entre o fim da campanha e N dias depois de emitido (vazio = sem fim)."""
    emitido = emitido or _hoje()
    datas = []
    if camp.get("fim"):
        datas.append(str(camp["fim"]))
    if camp.get("dias_validade"):
        datas.append((emitido + timedelta(days=int(camp["dias_validade"]))).isoformat())
    return min(datas) if datas else None


def _ts_inicio(d: str | None) -> int:
    if not d:
        return 0
    return int(datetime.fromisoformat(d).replace(tzinfo=SP).timestamp())


def _ts_fim(d: str | None) -> int:
    if not d:
        return 0
    return int((datetime.fromisoformat(d).replace(tzinfo=SP) + timedelta(days=1) - timedelta(seconds=1)).timestamp())


# ---------------------------------------------------------------- emitir
class LimitePessoa(Exception):
    pass


def emitir(con, camp: dict, email: str | None = None, nome: str | None = None, origem: str = "manual", origem_ref: str | None = None,
           por: str | None = None) -> dict:
    """Um código novo da campanha. Respeita o limite por pessoa (pelo e-mail) e a origem única (um por convite). Não faz commit."""
    if origem_ref:
        ja = con.execute("SELECT * FROM voucher_codigo WHERE origem_ref=?", (origem_ref,)).fetchone()
        if ja:
            return dict(ja) | {"ja_existia": True}
    em = (email or "").strip().lower() or None
    if em and int(camp.get("limite_pessoa") or 0) > 0:
        n = con.execute("SELECT COUNT(*) FROM voucher_codigo WHERE campanha_id=? AND lower(email)=? AND situacao!='cancelado'",
                        (camp["id"], em)).fetchone()[0]
        if n >= int(camp["limite_pessoa"]):
            raise LimitePessoa(f"{mascarar_email(em)} já tem {n} código(s) desta campanha (limite {camp['limite_pessoa']})")
    for _ in range(20):
        cod = gerar_codigo(camp.get("prefixo") or "CAMP")
        h = hash_codigo(cod)
        if not con.execute("SELECT 1 FROM voucher_codigo WHERE hash=?", (h,)).fetchone():
            break
    else:  # pragma: no cover — 40 bits: colisão em 20 tentativas não acontece
        raise RuntimeError("não consegui gerar um código único")
    cur = con.execute("""INSERT INTO voucher_codigo (campanha_id, codigo, hash, email, nome, origem, origem_ref, emitido_por, valido_ate)
                         VALUES (?,?,?,?,?,?,?,?,?)""",
                      (camp["id"], cod, h, em, (nome or "").strip()[:120] or None, origem, origem_ref, por, valido_ate(camp)))
    return dict(con.execute("SELECT * FROM voucher_codigo WHERE id=?", (cur.lastrowid,)).fetchone())


# ---------------------------------------------------------------- e-mail TR37 "Voucher de desconto" (sai pelo SITE, via Sender)
MODELO_EMAIL = ("TR37", "Voucher de desconto")


def textos_email(con, camp: dict, cod: dict) -> dict:
    """As 7 variáveis do TR37: nome (primeiro), codigo, desconto ("7%"), validade (dd/mm/aaaa), onde_vale, motivo, link_atividades."""
    v = cod.get("valido_ate")
    return {"nome": ((cod.get("nome") or "").strip().split(" ") or [""])[0], "codigo": cod["codigo"], "desconto": f"{int(camp['pct'])}%",
            "validade": datetime.fromisoformat(v).strftime("%d/%m/%Y") if v else "sem data de vencimento",
            "onde_vale": onde_vale_texto(camp.get("vale")),
            "motivo": (camp.get("motivo_email") or "").strip(),
            "link_atividades": _cfg(con, "vouchers.link_atividades", "https://camp.arq.br/")}


def enviar_email(con, cod: dict, camp: dict | None = None, wp=None) -> dict:
    """Pede ao site para mandar o código pelo Sender (TR37, POST …/vouchers/email). Antes, garante que o site já tem o hash. Sem o modelo
    no site, sem e-mail ou site antigo: não manda e grava o motivo na linha do código (a tela mostra). Não levanta, não faz commit."""
    camp = camp or _campanha(con, cod["campanha_id"])
    if not cod.get("email"):
        return {"ok": False, "erro": "sem e-mail"}
    wp = wp or _wp()

    def falhou(msg: str) -> dict:
        con.execute("UPDATE voucher_codigo SET email_erro=? WHERE id=?", (msg[:300], cod["id"]))
        log.warning("voucher %s: e-mail TR37 não saiu (%s)", cod["id"], msg[:120])
        return {"ok": False, "erro": msg}

    try:
        atual = con.execute("SELECT * FROM voucher_codigo WHERE id=?", (cod["id"],)).fetchone()
        if atual and not atual["enviado_site"]:
            r = wp.h.post(ROTA, json={"codigos": _payload(con, [atual])})
            if r.status_code == 404:
                return falhou(SITE_ANTIGO)
            if r.status_code >= 400:
                return falhou(f"o site recusou o código ({r.status_code})")
            con.execute("UPDATE voucher_codigo SET enviado_site=1 WHERE id=?", (cod["id"],))
        r = wp.h.post(f"{ROTA}/email", json={"codigo": cod["codigo"], "para": cod["email"], "nome": cod.get("nome") or "",
                                             "variaveis": textos_email(con, camp, cod)})
    except Exception as e:  # noqa: BLE001
        return falhou(f"o site não respondeu ({type(e).__name__})")
    try:
        j = r.json() or {}
    except Exception:  # noqa: BLE001
        j = {}
    if r.status_code == 404 and j.get("code") != "camp_vch_nao_existe":
        return falhou(SITE_ANTIGO)
    if r.status_code >= 400:
        if j.get("code") == "camp_sender_sem_template":
            return falhou("falta o modelo TR37 (Voucher de desconto) do Sender: E-mails → Modelos do Sender")
        if j.get("code") == "camp_sender_sem_chave":
            return falhou("o site não tem a chave do Sender (Configurações → E-mail e avisos)")
        return falhou(str(j.get("message") or f"o site recusou ({r.status_code})").replace(cod["email"], mascarar_email(cod["email"])))
    con.execute("UPDATE voucher_codigo SET email_enviado_em=datetime('now'), email_erro=NULL, email_sender_id=? WHERE id=?",
                (str((j.get("sender") or {}).get("id") or "") or None, cod["id"]))
    return {"ok": True}


# ---------------------------------------------------------------- pesquisa de visita (interface usada pela pesquisa)
def _campanha_pesquisa(con, tipo: str = "visita") -> dict | None:
    """Campanha da pesquisa: visita (vouchers.campanha_pesquisa) ou acervo online (vouchers.campanha_pesquisa_acervo, CAMP-PESQUISA-ACERVO)."""
    slug = (_cfg(con, "vouchers.campanha_pesquisa_acervo", "pesquisa-acervo-online") if tipo == "acervo"
            else _cfg(con, "vouchers.campanha_pesquisa", "pesquisa-visita-jm"))
    try:
        r = con.execute("SELECT * FROM voucher_campanha WHERE slug=?", (slug,)).fetchone()
    except Exception:  # noqa: BLE001  (banco sem a migração 271)
        return None
    return dict(r) if r and int(r["ativa"]) else None


def oferta_pesquisa(con, tipo: str = "visita") -> dict | None:
    """O que o convite da pesquisa anuncia: {pct, validade_meses} (validade_meses None = sem prazo em dias). None se a campanha da pesquisa
    não está ativa (aí o convite não promete nada). tipo = visita | acervo."""
    c = _campanha_pesquisa(con, tipo)
    if not c:
        return None
    d = c.get("dias_validade")
    return {"pct": int(c["pct"]), "validade_meses": max(1, round(int(d) / 30)) if d else None}


def recompensar_pesquisa(con, convite: str, email: str | None, nome: str | None = None, teste: bool = False, wp=None, tipo: str = "visita") -> dict:
    """Uma resposta VÁLIDA da pesquisa, com convite: emite UM código (por convite) da campanha da pesquisa e pede ao site o e-mail TR37.
    Sem convite, resposta de teste, campanha desligada ou sem e-mail: nada. Idempotente. Faz commit."""
    if teste or not (convite or "").strip():
        return {"emitido": False, "motivo": "resposta de teste ou sem convite"}
    camp = _campanha_pesquisa(con, tipo)
    if not camp:
        return {"emitido": False, "motivo": "campanha da pesquisa desligada"}
    if not (email or "").strip():
        return {"emitido": False, "motivo": "convite sem e-mail"}
    try:
        cod = emitir(con, camp, email, nome, origem="pesquisa", origem_ref=f"pesquisa:{convite.strip()}",
                     por="pesquisa do acervo online" if tipo == "acervo" else "pesquisa de visita")
    except LimitePessoa as e:
        con.commit()
        return {"emitido": False, "motivo": str(e)}
    if cod.get("ja_existia"):
        return {"emitido": False, "motivo": "este convite já ganhou o código", "codigo_id": cod["id"]}
    con.commit()   # o código vale mesmo se o e-mail falhar
    env = enviar_email(con, cod, camp, wp=wp)
    con.commit()
    return {"emitido": True, "codigo_id": cod["id"], "email": env}


def recompensar_resposta(con, convite: str, ingresso_id, wp=None) -> dict:
    """Chamado pela pesquisa ao gravar uma resposta válida: o e-mail e o nome vêm do ingresso (site_id). Idempotente por convite."""
    try:
        r = con.execute("SELECT nome, email, anonimizado FROM ingresso WHERE site_id=?", (int(ingresso_id),)).fetchone()
    except Exception:  # noqa: BLE001
        r = None
    if not r or (r["anonimizado"] if "anonimizado" in r.keys() else 0):
        return {"emitido": False, "motivo": "ingresso sem comprador"}
    return recompensar_pesquisa(con, convite, r["email"], r["nome"], wp=wp)


def recompensar_acervo(con, convite: str, uso_id, wp=None) -> dict:
    """CAMP-PESQUISA-ACERVO: resposta válida da pesquisa do acervo online com convite → código da campanha do acervo. E-mail e nome
    vêm do download (uso_download); anonimizado ou apagado: nada. Idempotente por convite."""
    try:
        r = con.execute("SELECT nome, email, anonimizada, apagada FROM uso_download WHERE id=?", (int(uso_id),)).fetchone()
    except Exception:  # noqa: BLE001
        r = None
    if not r or r["anonimizada"] or r["apagada"] or not (r["email"] or "").strip():
        return {"emitido": False, "motivo": "download sem e-mail"}
    return recompensar_pesquisa(con, convite, r["email"], r["nome"], wp=wp, tipo="acervo")


# ---------------------------------------------------------------- cobrança avulsa (contrato 1.41): a equipe aplica um código ao criar
LUGAR_COBRANCA = {"curso": "cursos", "servico": "cobrancas", "outro": "cobrancas"}   # doação, doação de acervo e patrocínio: nunca


def conferir_para_cobranca(con, codigo: str, finalidade: str) -> dict:
    """Confere no painel o código digitado pela equipe numa cobrança nova. Devolve a linha do código ou levanta HTTPException(400) com a
    frase. Quem decide de verdade (reserva) é o site; aqui é para dizer cedo o que está errado."""
    lugar = LUGAR_COBRANCA.get(finalidade)
    if not lugar:
        raise HTTPException(400, "Código de desconto não vale para doações e patrocínios")
    try:
        r = con.execute("SELECT c.*, k.vale, k.pct FROM voucher_codigo c JOIN voucher_campanha k ON k.id=c.campanha_id WHERE c.hash=?",
                        (hash_codigo(codigo),)).fetchone()
    except Exception:  # noqa: BLE001  (banco sem a migração 271)
        r = None
    if not r:
        raise HTTPException(400, "Código de desconto não encontrado: confira as letras e números")
    s = situacao_efetiva(dict(r))
    if s != "emitido":
        raise HTTPException(400, {"usado": "Este código de desconto já foi usado", "cancelado": "Este código de desconto foi cancelado",
                                  "expirado": "Este código de desconto venceu", "reservado": "Este código de desconto está sendo usado numa compra agora"}.get(s, "Código indisponível"))
    if lugar not in lugares(r["vale"]):
        raise HTTPException(400, f"Este código de desconto não vale para {ONDE[lugar].lower()}")
    return dict(r)


def garantir_no_site(con, cod_id: int, wp=None) -> str | None:
    """Manda ao site o hash deste código se ainda não foi. None = ok; senão a frase do erro."""
    r = con.execute("SELECT * FROM voucher_codigo WHERE id=?", (cod_id,)).fetchone()
    if not r or r["enviado_site"]:
        return None
    try:
        resp = (wp or _wp()).h.post(ROTA, json={"codigos": _payload(con, [r])})
    except Exception as e:  # noqa: BLE001
        return f"o site não respondeu ({type(e).__name__})"
    if resp.status_code == 404:
        return SITE_ANTIGO
    if resp.status_code >= 400:
        return f"o site recusou o código ({resp.status_code})"
    con.execute("UPDATE voucher_codigo SET enviado_site=1 WHERE id=?", (cod_id,))
    return None


def anonimizar_por_email(con, email: str) -> int:
    """LGPD: tira e-mail e nome dos códigos dessa pessoa (o código, a situação e o valor do desconto ficam). Sem commit."""
    em = (email or "").strip().lower()
    if not em:
        return 0
    return con.execute("UPDATE voucher_codigo SET email=NULL, nome=NULL WHERE lower(email)=?", (em,)).rowcount


# ---------------------------------------------------------------- site (contrato 1.41)
def _wp():
    return __import__("app.wp", fromlist=["WP"]).WP()


def _payload(con, rows) -> list[dict]:
    camps: dict = {}
    out = []
    for r in rows:
        c = camps.get(r["campanha_id"]) or camps.setdefault(r["campanha_id"], _campanha(con, r["campanha_id"]))
        out.append({"hash": r["hash"], "final": r["codigo"][-4:], "campanha": c["slug"], "nome": c["nome"], "pct": int(c["pct"]),
                    "vale": lugares(c["vale"]), "inicio": _ts_inicio(c.get("inicio")), "fim": _ts_fim(r["valido_ate"]),
                    "acumula": int(c.get("acumula") or 0), "cancelado": 1 if r["situacao"] == "cancelado" else 0})
    return out


def sincronizar(con, wp=None) -> dict:
    """Manda ao site os códigos novos/cancelados (só o hash) e lê os usos. Site antigo (404): avisa, não quebra. Faz commit."""
    wp = wp or _wp()
    res = {"enviados": 0, "usos": 0, "erro": None}
    pend = con.execute("SELECT * FROM voucher_codigo WHERE enviado_site=0 ORDER BY id LIMIT 500").fetchall()
    for i in range(0, len(pend), 200):
        lote = pend[i:i + 200]
        try:
            r = wp.h.post(ROTA, json={"codigos": _payload(con, lote)})
        except Exception as e:  # noqa: BLE001
            res["erro"] = f"o site não respondeu ({type(e).__name__})"
            break
        if r.status_code == 404:
            res["erro"] = SITE_ANTIGO
            break
        if r.status_code >= 400:
            res["erro"] = f"o site recusou ({r.status_code})"
            break
        con.executemany("UPDATE voucher_codigo SET enviado_site=1 WHERE id=?", [(x["id"],) for x in lote])
        res["enviados"] += len(lote)
    if not res["erro"]:
        desde = _estado(con, "uso_desde", "2000-01-01T00:00:00Z")
        try:
            r = wp.h.get(f"{ROTA}/uso", params={"desde": desde})
            if r.status_code == 200:
                j = r.json() or {}
                for u in j.get("itens") or []:
                    row = con.execute("SELECT id, situacao FROM voucher_codigo WHERE hash=?", (str(u.get("hash") or ""),)).fetchone()
                    if not row or row["situacao"] == "cancelado":
                        continue
                    s = str(u.get("situacao") or "")
                    if s == "usado":
                        con.execute("UPDATE voucher_codigo SET situacao='usado', usado_em=?, usado_ref=?, valor_desconto=? WHERE id=?",
                                    (u.get("em"), u.get("ref"), float(u.get("valor_desconto") or 0), row["id"]))
                    elif s == "reservado" and row["situacao"] != "usado":
                        con.execute("UPDATE voucher_codigo SET situacao='reservado', usado_ref=? WHERE id=?", (u.get("ref"), row["id"]))
                    elif s == "liberado" and row["situacao"] == "reservado":
                        con.execute("UPDATE voucher_codigo SET situacao='emitido', usado_ref=NULL WHERE id=?", (row["id"],))
                    res["usos"] += 1
                if j.get("agora"):
                    _estado_set(con, "uso_desde", str(j["agora"]))
            elif r.status_code == 404:
                res["erro"] = SITE_ANTIGO
        except Exception as e:  # noqa: BLE001
            res["erro"] = f"o site não respondeu ({type(e).__name__})"
    _estado_set(con, "ultima_sinc", datetime.now(timezone.utc).isoformat())
    _estado_set(con, "ultimo_erro", res["erro"] or "")
    con.commit()
    return res


def rodada(force: bool = False) -> dict:
    """Volta automática (vouchers.coleta_min; 0 desliga). Nada a mandar nem códigos emitidos: não chama o site. Nunca levanta."""
    con = connect()
    try:
        try:
            m = max(0, int(_cfg(con, "vouchers.coleta_min", "10")))
        except ValueError:
            m = 10
        if not force:
            if m <= 0:
                return {"desligado": True}
            ult = _estado(con, "ultima_sinc")
            if ult and datetime.now(timezone.utc) - datetime.fromisoformat(ult) < timedelta(minutes=m) - timedelta(seconds=30):
                return {"cedo": True}
        if not con.execute("SELECT 1 FROM voucher_codigo LIMIT 1").fetchone():
            return {"vazio": True}
        return sincronizar(con)
    except Exception as e:  # noqa: BLE001
        log.warning("vouchers: rodada falhou: %s", type(e).__name__)
        return {"erro": type(e).__name__}
    finally:
        con.close()


# ---------------------------------------------------------------- rotas (admin e master)
class Campanha(BaseModel):
    nome: str = Field(min_length=2, max_length=120)
    motivo: str = Field(default="", max_length=500)
    motivo_email: str = Field(default="", max_length=200)
    pct: int = Field(ge=1, le=100)
    vale: list[str] | str = Field(default_factory=lambda: list(ONDE))
    inicio: str | None = None
    fim: str | None = None
    dias_validade: int | None = Field(default=None, ge=1, le=3650)
    limite_pessoa: int = Field(default=1, ge=0, le=100)
    prefixo: str = Field(default="CAMP", max_length=8)
    acumula: bool = False
    ativa: bool = False


class Emitir(BaseModel):
    quantidade: int = Field(default=1, ge=1, le=500)
    email: str | None = None
    nome: str | None = None
    enviar_email: bool = False


def _validar_campanha(b: Campanha) -> dict:
    vale = lugares(b.vale)
    if not vale or (isinstance(b.vale, list) and len(vale) != len(set(map(str, b.vale)))):
        raise HTTPException(400, "Onde vale: marque ao menos um (Ingressos de visitas, Cursos e inscrições pagas, Cobranças avulsas)")
    for d in (b.inicio, b.fim):
        if d:
            try:
                date.fromisoformat(d)
            except ValueError:
                raise HTTPException(400, "Data no formato AAAA-MM-DD")
    if b.inicio and b.fim and b.fim < b.inicio:
        raise HTTPException(400, "O fim vem antes do início")
    prefixo = re.sub(r"[^A-Z0-9]", "", b.prefixo.upper()) or "CAMP"
    return {"nome": b.nome.strip(), "motivo": b.motivo.strip(), "motivo_email": b.motivo_email.strip(), "pct": b.pct, "vale": ",".join(vale), "inicio": b.inicio or None, "fim": b.fim or None,
            "dias_validade": b.dias_validade, "limite_pessoa": b.limite_pessoa, "prefixo": prefixo, "acumula": int(b.acumula), "ativa": int(b.ativa)}


def _resumo_campanha(con, cid: int) -> dict:
    rows = [dict(r) for r in con.execute("SELECT situacao, valido_ate, valor_desconto FROM voucher_codigo WHERE campanha_id=?", (cid,))]
    sits = [situacao_efetiva(r) for r in rows]
    return {"emitidos": len(rows), "usados": sits.count("usado"), "reservados": sits.count("reservado"), "expirados": sits.count("expirado"),
            "cancelados": sits.count("cancelado"), "livres": sits.count("emitido"),
            "desconto_concedido": round(sum(float(r["valor_desconto"] or 0) for r, s in zip(rows, sits) if s == "usado"), 2)}


@router.get("")
def listar(u: dict = Depends(auth.exige("admin"))) -> dict:
    con = connect()
    try:
        camps = [dict(r) | _resumo_campanha(con, r["id"]) for r in con.execute("SELECT * FROM voucher_campanha ORDER BY ativa DESC, id DESC")]
        tot = {k: sum(c[k] for c in camps) for k in ("emitidos", "usados", "reservados", "expirados", "cancelados", "livres")}
        tot["desconto_concedido"] = round(sum(c["desconto_concedido"] for c in camps), 2)
        return {"campanhas": camps, "totais": tot, "onde": ONDE, "modelo_email": "TR37 · Voucher de desconto (E-mails → Modelos do Sender)",
                "campanha_pesquisa": _cfg(con, "vouchers.campanha_pesquisa", "pesquisa-visita-jm"),
                "campanha_pesquisa_acervo": _cfg(con, "vouchers.campanha_pesquisa_acervo", "pesquisa-acervo-online"),
                "site": {"ultima_sinc": _estado(con, "ultima_sinc"), "erro": _estado(con, "ultimo_erro"),
                         "pendentes": con.execute("SELECT COUNT(*) FROM voucher_codigo WHERE enviado_site=0").fetchone()[0]}}
    finally:
        con.close()


@router.post("")
def criar(b: Campanha, u: dict = Depends(auth.exige("admin"))) -> dict:
    d = _validar_campanha(b)
    con = connect()
    try:
        base = re.sub(r"[^a-z0-9]+", "-", d["nome"].lower()).strip("-")[:40] or "campanha"
        slug, n = base, 2
        while con.execute("SELECT 1 FROM voucher_campanha WHERE slug=?", (slug,)).fetchone():
            slug, n = f"{base}-{n}", n + 1
        cur = con.execute("""INSERT INTO voucher_campanha (slug, nome, motivo, motivo_email, pct, vale, inicio, fim, dias_validade, limite_pessoa, prefixo, acumula, ativa, criado_por)
                             VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                          (slug, d["nome"], d["motivo"], d["motivo_email"], d["pct"], d["vale"], d["inicio"], d["fim"], d["dias_validade"], d["limite_pessoa"], d["prefixo"],
                           d["acumula"], d["ativa"], u["email"]))
        con.commit()
        return _campanha(con, cur.lastrowid)
    finally:
        con.close()


@router.put("/{cid}")
def alterar(cid: int, b: Campanha, u: dict = Depends(auth.exige("admin"))) -> dict:
    """Muda a campanha. % e validade valem para os códigos emitidos DEPOIS (os já emitidos guardam a validade; o % segue a campanha e vai ao
    site na próxima sincronização)."""
    d = _validar_campanha(b)
    con = connect()
    try:
        antes = _campanha(con, cid)
        con.execute("""UPDATE voucher_campanha SET nome=?, motivo=?, motivo_email=?, pct=?, vale=?, inicio=?, fim=?, dias_validade=?, limite_pessoa=?, prefixo=?, acumula=?, ativa=?
                       WHERE id=?""", (d["nome"], d["motivo"], d["motivo_email"], d["pct"], d["vale"], d["inicio"], d["fim"], d["dias_validade"], d["limite_pessoa"], d["prefixo"],
                                       d["acumula"], d["ativa"], cid))
        if any(antes[k] != d[k] for k in ("pct", "vale", "acumula", "inicio")):
            con.execute("UPDATE voucher_codigo SET enviado_site=0 WHERE campanha_id=? AND situacao IN ('emitido','reservado')", (cid,))
        con.commit()
        return _campanha(con, cid)
    finally:
        con.close()


@router.get("/{cid}/codigos")
def codigos(cid: int, situacao: str = "", u: dict = Depends(auth.exige("admin"))) -> dict:
    con = connect()
    try:
        camp = _campanha(con, cid)
        out = []
        for r in con.execute("SELECT * FROM voucher_codigo WHERE campanha_id=? ORDER BY id DESC LIMIT 2000", (cid,)):
            r = dict(r)
            s = situacao_efetiva(r)
            if situacao and s != situacao:
                continue
            out.append({"id": r["id"], "codigo": r["codigo"], "situacao": s, "para": mascarar_email(r["email"]), "nome": r["nome"] or "",
                        "origem": r["origem"], "emitido_em": r["emitido_em"], "valido_ate": r["valido_ate"], "usado_em": r["usado_em"],
                        "usado_ref": r["usado_ref"], "valor_desconto": r["valor_desconto"], "no_site": bool(r["enviado_site"]),
                        "email_enviado_em": r["email_enviado_em"], "email_erro": r["email_erro"]})
        return {"campanha": camp | _resumo_campanha(con, cid), "codigos": out}
    finally:
        con.close()


@router.post("/{cid}/emitir")
def emitir_rota(cid: int, b: Emitir, u: dict = Depends(auth.exige("admin"))) -> dict:
    con = connect()
    try:
        camp = _campanha(con, cid)
        if b.email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", b.email.strip()):
            raise HTTPException(400, "E-mail inválido")
        if b.email and b.quantidade > 1:
            raise HTTPException(400, "Com e-mail, um código de cada vez")
        try:
            novos = [emitir(con, camp, b.email, b.nome, por=u["email"]) for _ in range(b.quantidade)]
        except LimitePessoa as e:
            raise HTTPException(409, str(e))
        env = enviar_email(con, novos[0], camp) if (b.enviar_email and b.email) else None
        con.commit()
        return {"ok": True, "codigos": [n["codigo"] for n in novos], "email": env}
    finally:
        con.close()


@router.post("/codigos/{vid}/cancelar")
def cancelar(vid: int, u: dict = Depends(auth.exige("admin"))) -> dict:
    con = connect()
    try:
        r = con.execute("SELECT * FROM voucher_codigo WHERE id=?", (vid,)).fetchone()
        if not r:
            raise HTTPException(404, "Código não existe")
        if r["situacao"] == "usado":
            raise HTTPException(409, "Este código já foi usado: não dá para cancelar")
        con.execute("UPDATE voucher_codigo SET situacao='cancelado', cancelado_em=datetime('now'), cancelado_por=?, enviado_site=0 WHERE id=?", (u["email"], vid))
        con.commit()
        return {"ok": True}
    finally:
        con.close()


@router.post("/codigos/{vid}/reenviar-email")
def reenviar_email(vid: int, u: dict = Depends(auth.exige("admin"))) -> dict:
    con = connect()
    try:
        r = con.execute("SELECT * FROM voucher_codigo WHERE id=?", (vid,)).fetchone()
        if not r:
            raise HTTPException(404, "Código não existe")
        res = enviar_email(con, dict(r))
        con.commit()
        return res
    finally:
        con.close()


@router.post("/sincronizar")
def sincronizar_rota(u: dict = Depends(auth.exige("admin"))) -> dict:
    con = connect()
    try:
        return sincronizar(con)
    finally:
        con.close()


@router.get("/exportar.csv")
def exportar(campanha: int | None = None, u: dict = Depends(auth.exige("admin"))):
    con = connect()
    try:
        q = "SELECT c.*, k.nome AS camp_nome, k.pct FROM voucher_codigo c JOIN voucher_campanha k ON k.id=c.campanha_id"
        rows = [dict(r) for r in (con.execute(q + " WHERE c.campanha_id=? ORDER BY c.id", (campanha,)) if campanha else con.execute(q + " ORDER BY c.id"))]
        buf = io.StringIO()
        w = csv.writer(buf, delimiter=";")
        w.writerow(["Campanha", "%", "Código", "Situação", "Para", "Origem", "Emitido em", "Válido até", "Usado em", "Compra", "Desconto (R$)"])
        for r in rows:
            w.writerow([r["camp_nome"], r["pct"], r["codigo"], situacao_efetiva(r), mascarar_email(r["email"]), r["origem"], r["emitido_em"],
                        r["valido_ate"] or "", r["usado_em"] or "", r["usado_ref"] or "", f"{float(r['valor_desconto'] or 0):.2f}".replace(".", ",")])
        return Response("﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="vouchers.csv"'})
    finally:
        con.close()
