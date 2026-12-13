"""Serviços institucionais 2027 (CAMP-SERV, 12/12/2026; contrato 1.46, site plugin 1.62.0). Rafael: "Sim" (os pedidos no painel).

O site tem a página /servicos/ e recebe pedidos de serviço (memória empresarial, inteligência histórica imobiliária, arte e exposições
corporativas, projetos editoriais e comemorativos, gestão patrimonial, outros).
- Pedidos: GET /wp-json/camp/v1/painel/servicos/pedidos?desde=…&limite=100 (só os ainda não confirmados) → `servico_pedido`
  (chave site_id; nunca duplica). Depois do COMMIT, POST …/pedidos/confirmar {ids} (o site só marca; nunca apaga). Se a confirmação
  falhar, o próximo pedido ao site traz de novo (gravar é idempotente) e o `desde` volta a vazio.
  A cada `servicos.coleta_min` (10; 0 desliga) e em "Sincronizar agora". Site sem a rota (404): aviso "atualize o site", sem erro.
- Etapa (novo, em_conversa, proposta_enviada, fechado, recusado, arquivado), responsável e notas: só no painel.
- Anexos: baixados do site só quando alguém abre (GET …/pedidos/{id}/anexo/{n}), sem cópia guardada. 404 = o site não tem;
  410 = a pessoa foi apagada (LGPD): o painel anonimiza o pedido.
- LGPD: apagar pessoa anonimiza os pedidos dela; pedido que chega do site com `anonimizado` também.
- Só admin e master (dados pessoais). Nada de nome, e-mail ou telefone no log.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel

from . import auth
from .config import settings
from .db import connect
from .log_tecnico import registrar

router = APIRouter(prefix="/api/servicos", tags=["servicos"])

ROTA = "/wp-json/camp/v1/painel/servicos"
LIMITE = 100
MAX_PAGINAS = 10
APAGADO = "(apagado)"          # o mesmo texto que o site grava
MSG_SITE_ANTIGO = "O site ainda não tem os Serviços institucionais: atualize o site (plugin da CAMP 1.62.0 ou mais novo)."
ETAPAS = {"novo": "Novo", "em_conversa": "Em conversa", "proposta_enviada": "Proposta enviada", "fechado": "Fechado",
          "recusado": "Recusado", "arquivado": "Arquivado"}
ABERTAS = ("novo", "em_conversa", "proposta_enviada")
SERVICOS = {"memoria-empresarial": "Memória empresarial", "inteligencia-historica-imobiliaria": "Inteligência histórica imobiliária",
            "arte-e-exposicoes-corporativas": "Arte e exposições corporativas",
            "projetos-editoriais-e-comemorativos": "Projetos editoriais e comemorativos", "gestao-patrimonial": "Gestão patrimonial",
            "digitalizacao-de-acervos": "Digitalização de acervos",   # contrato 1.48 (extras: materiais, volume)
            "outros": "Outros", "orientacao": "Não sei qual serviço escolher (quero orientação)"}   # orientacao: contrato 1.47
INVESTIMENTO = {"ate-10": "Até R$ 10 mil", "10-30": "R$ 10 mil a R$ 30 mil", "30-75": "R$ 30 mil a R$ 75 mil", "acima-75": "Acima de R$ 75 mil",
                "": "Não informado"}
# Campos que NÃO são dados pessoais (ficam depois de anonimizar). Identificação vira "(apagado)"; o resto, vazio.
NEUTROS = {"servico", "cidade", "prazo", "investimento"}
IDENTIFICACAO = ("nome", "organizacao", "email", "telefone")
MAX_ANEXO = 25 * 1024 * 1024
MIMES_INLINE = {"image/jpeg", "image/png", "image/webp", "application/pdf"}


def _cfg(con, chave: str, padrao: str = "") -> str:
    r = con.execute("SELECT valor FROM configuracao WHERE chave=?", (chave,)).fetchone()
    return (r[0] if r and r[0] is not None else "") or padrao


def _estado(con, chave: str, padrao: str = "") -> str:
    r = con.execute("SELECT valor FROM servico_estado WHERE chave=?", (chave,)).fetchone()
    return (r[0] if r and r[0] is not None else "") or padrao


def _estado_set(con, chave: str, valor: str) -> None:
    con.execute("INSERT INTO servico_estado (chave, valor) VALUES (?,?) ON CONFLICT(chave) DO UPDATE SET valor=excluded.valor", (chave, valor))


def coleta_min(con) -> int:
    try:
        return max(0, int(_cfg(con, "servicos.coleta_min", "10")))
    except ValueError:
        return 10


def _utc(v) -> str:
    s = str(v or "").strip()
    if not s:
        return ""
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return ""
    if d.tzinfo:
        d = d.astimezone(timezone.utc).replace(tzinfo=None)
    return d.strftime("%Y-%m-%d %H:%M:%S")


def _agora() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _txt(v, n: int) -> str:
    return re.sub(r"\s+", " ", str(v or "")).strip()[:n]


def _wp():
    """Cliente do site (os testes trocam por um falso)."""
    return __import__("app.wp", fromlist=["WP"]).WP()


def _tem_site(con) -> bool:
    return bool(_cfg(con, "wp.app_password", settings.WP_APP_PASSWORD))


def _json(r) -> dict:
    try:
        d = r.json()
    except Exception:  # noqa: BLE001
        return {}
    return d if isinstance(d, dict) else {}


def _sem_rota(r) -> bool:
    return r.status_code == 404 and str(_json(r).get("code") or "") in ("", "rest_no_route")


# ---------------------------------------------------------------- gravar e anonimizar
def _anonimizar_dados(d: dict) -> dict:
    campos = d.get("campos") if isinstance(d.get("campos"), dict) else {}
    novo = {}
    for k, v in campos.items():
        if k in IDENTIFICACAO:
            novo[k] = APAGADO if v not in (None, "") else v
        elif k in NEUTROS:
            novo[k] = v
        else:
            novo[k] = {} if isinstance(v, dict) else [] if isinstance(v, list) else ""
    d = dict(d)
    d["campos"], d["anexos"], d["anonimizado"] = novo, [], True
    return d


def _gravar(con, x: dict) -> int:
    """Grava/atualiza um pedido do site. Devolve 1 se era novo. Etapa, notas e responsável (do painel) ficam.
    Anonimizado aqui ou no site: só os campos neutros; nunca recebe os dados pessoais de volta."""
    try:
        sid = int(x.get("id") or 0)
    except (TypeError, ValueError):
        sid = 0
    if sid <= 0:
        return 0
    velho = con.execute("SELECT anonimizado FROM servico_pedido WHERE site_id=?", (sid,)).fetchone()
    anon = bool(velho and velho["anonimizado"]) or bool(x.get("anonimizado"))
    campos = x.get("campos") if isinstance(x.get("campos"), dict) else {}
    d = {"campos": campos, "consentimentos": x.get("consentimentos") if isinstance(x.get("consentimentos"), dict) else {},
         "anexos": [a for a in (x.get("anexos") or []) if isinstance(a, dict)], "origem": _txt(x.get("origem"), 200),
         "versao_contrato": _txt(x.get("versao_contrato"), 10), "confirmado_site_em": _utc(x.get("confirmado_em"))}
    if anon:
        d = _anonimizar_dados(d)
    serv = str(x.get("servico") or campos.get("servico") or "")
    inv = str(campos.get("investimento") or "")
    vals = {
        "protocolo": _txt(x.get("protocolo"), 40), "servico": serv if serv in SERVICOS else _txt(serv, 60),
        "servico_nome": _txt(x.get("servico_nome"), 120) or SERVICOS.get(serv, ""),
        "criado": _utc(x.get("criado")) or None, "alterado_em": _utc(x.get("alterado_em")) or None,
        "nome": APAGADO if anon else (_txt(campos.get("nome"), 150) or None),
        "organizacao": None if anon else (_txt(campos.get("organizacao"), 150) or None),
        "email": None if anon else (_txt(campos.get("email"), 200).lower() or None),
        "telefone": None if anon else (_txt(campos.get("telefone"), 40) or None),
        "investimento": inv if inv in INVESTIMENTO else "",
        "dados": json.dumps(d, ensure_ascii=False), "anonimizado": 1 if anon else 0,
    }
    cols = list(vals)
    if velho:
        con.execute(f"UPDATE servico_pedido SET {', '.join(c + '=?' for c in cols)}, visto_em=datetime('now') WHERE site_id=?", (*vals.values(), sid))
        if anon:
            con.execute("UPDATE servico_pedido SET notas=NULL WHERE site_id=?", (sid,))
        return 0
    con.execute(f"INSERT INTO servico_pedido (site_id, {', '.join(cols)}) VALUES (?, {', '.join('?' * len(cols))})", (sid, *vals.values()))
    return 1


def _anonimizar_ids(con, ids: list[int]) -> int:
    for sid in ids:
        r = con.execute("SELECT dados FROM servico_pedido WHERE site_id=?", (sid,)).fetchone()
        d = _anonimizar_dados(json.loads(r[0]) if r and r[0] else {})
        con.execute("UPDATE servico_pedido SET nome=?, organizacao=NULL, email=NULL, telefone=NULL, notas=NULL, dados=?, anonimizado=1 WHERE site_id=?",
                    (APAGADO, json.dumps(d, ensure_ascii=False), sid))
    return len(ids)


def anonimizar_por_email(con, email: str) -> int:
    """LGPD (apagar pessoa): tira os dados pessoais dos pedidos; serviço, cidade, prazo, faixa e etapa ficam. Não faz commit."""
    em = (email or "").strip().lower()
    if not em:
        return 0
    try:
        ids = [r[0] for r in con.execute("SELECT site_id FROM servico_pedido WHERE lower(email)=? AND anonimizado=0", (em,))]
    except Exception:  # noqa: BLE001  (banco sem a migração 279)
        return 0
    return _anonimizar_ids(con, ids)


# ---------------------------------------------------------------- busca no site
def coletar(con=None, wp=None) -> dict:
    """Uma volta da busca (página a página; confirma ao site só depois do COMMIT). Nunca levanta."""
    fechar = con is None
    con = con or connect()
    out = {"lidos": 0, "novos": 0, "confirmados": 0, "sem_rota": False, "erro": None}
    try:
        wp = wp or _wp()
        agora_site = ""
        confirmou_tudo = True
        for _pag in range(MAX_PAGINAS):
            params = {"limite": LIMITE}
            desde = _estado(con, "desde")
            if desde:
                params["desde"] = desde
            r = wp.h.get(f"{ROTA}/pedidos", params=params)
            if _sem_rota(r):
                out["sem_rota"] = True
                _estado_set(con, "sem_rota", "1")
                con.commit()
                return out
            if r.status_code >= 400:
                raise RuntimeError(f"O site respondeu {r.status_code} ao buscar os pedidos")
            d = r.json()
            if not isinstance(d, dict):
                raise RuntimeError("O site devolveu formato inválido para os pedidos")
            ids = []
            itens = [x for x in (d.get("itens") or []) if isinstance(x, dict)]
            for x in itens:
                out["lidos"] += 1
                out["novos"] += _gravar(con, x)
                try:
                    if int(x.get("id") or 0) > 0:
                        ids.append(int(x["id"]))
                except (TypeError, ValueError):
                    pass
            agora_site = str(d.get("agora") or agora_site)
            con.commit()                     # gravado: só agora o site pode marcar como confirmado
            if ids:
                try:
                    rc = wp.h.post(f"{ROTA}/pedidos/confirmar", json={"ids": ids})
                    if rc.status_code >= 400:
                        raise RuntimeError(f"O site respondeu {rc.status_code} ao confirmar")
                    conf = [int(i) for i in (_json(rc).get("confirmados") or []) if str(i).isdigit()]
                    if conf:
                        q = ",".join("?" * len(conf))
                        con.execute(f"UPDATE servico_pedido SET confirmado_em=datetime('now') WHERE site_id IN ({q})", conf)
                        con.commit()
                    out["confirmados"] += len(conf)
                    if len(conf) < len(ids):
                        confirmou_tudo = False
                except Exception as e:  # noqa: BLE001
                    confirmou_tudo = False
                    out["erro"] = f"Os pedidos foram guardados, mas a confirmação ao site falhou ({str(e)[:120]}); vão chegar de novo na próxima busca."
                    break
            if len(itens) < LIMITE:
                break
        if confirmou_tudo and agora_site:
            try:
                _estado_set(con, "desde", (datetime.fromisoformat(agora_site.replace("Z", "+00:00")) - timedelta(minutes=2)).isoformat())
            except ValueError:
                pass
        elif not confirmou_tudo:
            _estado_set(con, "desde", "")          # o que não foi confirmado volta inteiro na próxima busca
        _estado_set(con, "sem_rota", "")
        _estado_set(con, "ultimo_erro", out["erro"] or "")
        con.commit()
        if out["erro"]:
            registrar(logging.WARNING, "servicos_coleta", "Confirmação dos pedidos de serviços ao site falhou")
    except Exception as e:  # noqa: BLE001
        out["erro"] = str(e)[:200]
        try:
            con.rollback()
            _estado_set(con, "ultimo_erro", out["erro"])
        except Exception:  # noqa: BLE001
            pass
        registrar(logging.WARNING, "servicos_coleta", "Busca dos pedidos de serviços no site com problema", erro=type(e).__name__)
    finally:
        try:
            _estado_set(con, "ultima_busca", _agora())
            con.commit()
        except Exception:  # noqa: BLE001
            pass
        if fechar:
            con.close()
    return out


def rodada(force: bool = False) -> dict:
    """A volta automática (servicos.coleta_min; 0 desliga). Sem a senha do site: nada. Nunca levanta."""
    con = connect()
    try:
        m = coleta_min(con)
        if not force:
            if m <= 0:
                return {"desligado": True}
            ult = _estado(con, "ultima_rodada")
            if ult and datetime.now(timezone.utc) - datetime.fromisoformat(ult) < timedelta(minutes=m) - timedelta(seconds=30):
                return {"cedo": True}
        _estado_set(con, "ultima_rodada", datetime.now(timezone.utc).isoformat())
        con.commit()
        if not _tem_site(con):
            return {"sem_site": True}
        return coletar(con)
    except Exception as e:  # noqa: BLE001
        registrar(logging.WARNING, "servicos_rodada", "Rodada dos pedidos de serviços com problema", erro=type(e).__name__)
        return {"erro": type(e).__name__}
    finally:
        con.close()


# ---------------------------------------------------------------- leitura
def _linha(r) -> dict:
    d = json.loads(r["dados"]) if r["dados"] else {}
    campos = d.get("campos") or {}
    return {"id": r["site_id"], "protocolo": r["protocolo"] or "", "servico": r["servico"] or "",
            "servico_nome": r["servico_nome"] or SERVICOS.get(r["servico"] or "", r["servico"] or ""),
            "criado": r["criado"] or "", "nome": r["nome"] or "", "organizacao": r["organizacao"] or "", "email": r["email"] or "",
            "telefone": r["telefone"] or "", "cidade": _txt(campos.get("cidade"), 120), "prazo": _txt(campos.get("prazo"), 120),
            "investimento": r["investimento"] or "", "investimento_nome": INVESTIMENTO.get(r["investimento"] or "", ""),
            "etapa": r["etapa"], "etapa_nome": ETAPAS.get(r["etapa"], r["etapa"]), "responsavel": r["responsavel"] or "",
            "anexos": len(d.get("anexos") or []), "anonimizado": bool(r["anonimizado"]), "confirmado_em": r["confirmado_em"] or ""}


def _detalhe(r) -> dict:
    d = json.loads(r["dados"]) if r["dados"] else {}
    x = _linha(r)
    x.update({"campos": d.get("campos") or {}, "consentimentos": d.get("consentimentos") or {}, "anexos_lista": d.get("anexos") or [],
              "origem": d.get("origem") or "", "versao_contrato": d.get("versao_contrato") or "",
              "notas": json.loads(r["notas"]) if r["notas"] else [], "etapa_em": r["etapa_em"] or "", "alterado_em": r["alterado_em"] or ""})
    return x


def filtrar(con, servico: str = "", etapa: str = "", q: str = "") -> list[dict]:
    itens = [_linha(r) for r in con.execute("SELECT * FROM servico_pedido ORDER BY criado DESC, site_id DESC")]
    if servico in SERVICOS:
        itens = [x for x in itens if x["servico"] == servico]
    if etapa == "abertas":
        itens = [x for x in itens if x["etapa"] in ABERTAS]
    elif etapa in ETAPAS:
        itens = [x for x in itens if x["etapa"] == etapa]
    if q:
        qq = q.strip().lower()
        itens = [x for x in itens if qq in f"{x['nome']} {x['email']} {x['organizacao']} {x['protocolo']} {x['servico_nome']} {x['cidade']}".lower()]
    return itens


def numeros(con) -> dict:
    try:
        rows = con.execute("SELECT etapa, servico FROM servico_pedido").fetchall()
    except Exception:  # noqa: BLE001
        return {}
    return {"pedidos": len(rows), "novos": sum(1 for r in rows if r[0] == "novo"), "abertos": sum(1 for r in rows if r[0] in ABERTAS),
            "fechados": sum(1 for r in rows if r[0] == "fechado"), "por_servico": {s: sum(1 for r in rows if r[1] == s) for s in SERVICOS}}


def novos(con) -> int:
    """Para "Precisa de você": pedidos ainda na etapa Novo."""
    try:
        return con.execute("SELECT COUNT(*) FROM servico_pedido WHERE etapa='novo'").fetchone()[0]
    except Exception:  # noqa: BLE001
        return 0


# ---------------------------------------------------------------- telas (só admin e master)
def _um(con, sid: int):
    r = con.execute("SELECT * FROM servico_pedido WHERE site_id=?", (int(sid),)).fetchone()
    if not r:
        raise HTTPException(404, "Pedido não encontrado no painel")
    return r


def _exige_site(con) -> None:
    if not _tem_site(con):
        raise HTTPException(409, "Falta a senha do site (Application Password) em Configurações: sem ela o painel não fala com o site")


def _status_site(con) -> dict:
    return {"ultima_busca": _estado(con, "ultima_busca") or None, "erro": _estado(con, "ultimo_erro") or None,
            "sem_rota": _estado(con, "sem_rota") == "1", "minutos": coleta_min(con), "tem_senha": _tem_site(con)}


@router.get("")
def listar(servico: str = "", etapa: str = "", q: str = "", u: dict = Depends(auth.exige("admin"))) -> dict:
    con = connect()
    try:
        return {"itens": filtrar(con, servico, etapa, q), "etapas": ETAPAS, "servicos": SERVICOS, "investimento": INVESTIMENTO,
                "numeros": numeros(con), "site": _status_site(con)}
    finally:
        con.close()


@router.post("/sincronizar")
def sincronizar(u: dict = Depends(auth.exige("admin"))) -> dict:
    con = connect()
    try:
        _exige_site(con)
        out = coletar(con)
        if out.get("sem_rota"):
            out["mensagem"] = MSG_SITE_ANTIGO
        return out
    finally:
        con.close()


@router.get("/pedidos/{sid}")
def detalhe(sid: int, u: dict = Depends(auth.exige("admin"))) -> dict:
    con = connect()
    try:
        return _detalhe(_um(con, sid))
    finally:
        con.close()


class Mudanca(BaseModel):
    etapa: str | None = None
    responsavel: str | None = None
    nota: str | None = None


@router.post("/pedidos/{sid}")
def mudar(sid: int, b: Mudanca, u: dict = Depends(auth.exige("admin"))) -> dict:
    """Etapa, responsável e notas: só no painel (o site não guarda)."""
    con = connect()
    try:
        r = _um(con, sid)
        mudou = False
        if b.etapa is not None and b.etapa != r["etapa"]:
            if b.etapa not in ETAPAS:
                raise HTTPException(400, "Etapa desconhecida")
            con.execute("UPDATE servico_pedido SET etapa=?, etapa_em=datetime('now') WHERE site_id=?", (b.etapa, int(sid)))
            mudou = True
        if b.responsavel is not None:
            con.execute("UPDATE servico_pedido SET responsavel=? WHERE site_id=?", (_txt(b.responsavel, 80) or None, int(sid)))
            mudou = True
        nota = (b.nota or "").strip()[:2000]
        if nota:
            if r["anonimizado"]:
                raise HTTPException(409, "Os dados desta pessoa foram apagados (LGPD): o pedido não recebe notas novas.")
            notas = json.loads(r["notas"]) if r["notas"] else []
            notas.append({"em": _agora(), "quem": _txt((u or {}).get("nome") or (u or {}).get("email") or "painel", 60), "texto": nota})
            con.execute("UPDATE servico_pedido SET notas=? WHERE site_id=?", (json.dumps(notas, ensure_ascii=False), int(sid)))
            mudou = True
        if not mudou:
            raise HTTPException(400, "Nada para mudar")
        con.commit()
        registrar(logging.INFO, "servicos_pedido", "Pedido de serviço atualizado no painel", site_id=int(sid), etapa=b.etapa or "")
        return _detalhe(_um(con, sid))
    finally:
        con.close()


def _nome_arquivo(v: str, n: int) -> str:
    s = re.sub(r"[^A-Za-z0-9._ -]+", "_", str(v or "")).strip()[:100]
    return s or f"anexo-{n + 1}"


@router.get("/pedidos/{sid}/anexo/{n}")
def anexo(sid: int, n: int, u: dict = Depends(auth.exige("admin"))):
    """Anexo do pedido, buscado no site na hora (sem cópia no painel). Imagem e PDF abrem; o resto baixa."""
    if n < 0 or n > 20:
        raise HTTPException(404, "Anexo não encontrado")
    con = connect()
    try:
        r = _um(con, sid)
        if r["anonimizado"]:
            raise HTTPException(410, "Os dados desta pessoa foram apagados (LGPD): os anexos também.")
        _exige_site(con)
        try:
            resp = _wp().h.get(f"{ROTA}/pedidos/{int(sid)}/anexo/{int(n)}")
        except Exception as e:  # noqa: BLE001
            raise HTTPException(502, "O site não respondeu agora: tente de novo em instantes") from e
        if resp.status_code == 410:
            _anonimizar_ids(con, [int(sid)])
            con.commit()
            raise HTTPException(410, "Os dados desta pessoa foram apagados no site (LGPD): os anexos também.")
        if _sem_rota(resp):
            raise HTTPException(409, MSG_SITE_ANTIGO)
        if resp.status_code == 404:
            raise HTTPException(404, "O site não tem este anexo.")
        if resp.status_code >= 400:
            raise HTTPException(502, f"O site respondeu {resp.status_code}")
        conteudo = resp.content or b""
        if len(conteudo) > MAX_ANEXO:
            raise HTTPException(502, "O anexo passa de 25 MB.")
        mime = (resp.headers.get("content-type") or "application/octet-stream").split(";")[0].strip().lower()
        d = json.loads(r["dados"]) if r["dados"] else {}
        meta = next((a for a in (d.get("anexos") or []) if str(a.get("n")) == str(n)), {})
        nome = _nome_arquivo(meta.get("nome"), n)
        disp = "inline" if mime in MIMES_INLINE else "attachment"
        if disp == "attachment":
            mime = "application/octet-stream"
        return Response(conteudo, media_type=mime, headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
                                                            "Content-Disposition": f'{disp}; filename="{nome}"',
                                                            "Content-Security-Policy": "sandbox"})
    finally:
        con.close()
