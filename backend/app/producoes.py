"""Casas para produções (CAMP-PRODUCOES, 02/12/2026; contrato 1.43, site plugin 1.61.0). Rafael: "Ok" (os pedidos já pelo painel).

O site tem a página /casas-para-producoes/ com as casas que a CAMP indica para produções (fotografia, publicidade, cinema, eventos)
e recebe quatro tipos de pedido: orçamento, visita arquitetônica, apresentação de casa (o dono oferece a casa) e indicação.
- Pedidos: GET /wp-json/camp/v1/painel/producoes/pedidos?desde=…&limite=100 (só os ainda não confirmados) → `producao_pedido`
  (chave site_id; nunca duplica). Depois do COMMIT, POST …/pedidos/confirmar {ids} (o site só marca; nunca apaga). Se a confirmação
  falhar, o próximo pedido ao site traz de novo (gravar é idempotente) e o `desde` volta a vazio.
  A cada `producoes.coleta_min` (10; 0 desliga) e em "Sincronizar agora". Site sem a rota (404): aviso "atualize o site", sem erro.
- Etapa (novo, em_conversa, orcamento_enviado, fechado, recusado, arquivado), responsável e notas: só no painel.
- Fotos das apresentações: baixadas do site só quando alguém abre (GET …/pedidos/{id}/anexo/{n}) e guardadas na pasta
  producoes_anexos ao lado do banco. 404 = o site não tem; 410 = a pessoa foi apagada (LGPD): o painel apaga a cópia e anonimiza.
- Casas: espelho de GET …/producoes/casas; editar = POST …/casas/{slug} (vazio não apaga; "__limpar__" apaga) e a cópia passa a ser a
  ficha que o site devolveu; foto nova = POST …/casas/{slug}/imagem (multipart arquivo, credito, alt, papel).
- LGPD: apagar pessoa anonimiza os pedidos dela e apaga as fotos guardadas; pedido que chega do site com `anonimizado` também.
- Só admin e master (dados pessoais). Nada de nome, e-mail ou telefone no log.
"""
from __future__ import annotations

import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel

from . import auth
from .config import settings
from .db import connect
from .log_tecnico import registrar

router = APIRouter(prefix="/api/producoes", tags=["producoes"])

ROTA = "/wp-json/camp/v1/painel/producoes"
LIMITE = 100
MAX_PAGINAS = 10
APAGADO = "(apagado)"          # o mesmo texto que o site grava (contrato 1.43)
LIMPAR = "__limpar__"
MSG_SITE_ANTIGO = "O site ainda não tem as Casas para produções: atualize o site (plugin da CAMP 1.61.0 ou mais novo)."
ETAPAS = {"novo": "Novo", "em_conversa": "Em conversa", "orcamento_enviado": "Orçamento enviado", "fechado": "Fechado",
          "recusado": "Recusado", "arquivado": "Arquivado"}
ABERTAS = ("novo", "em_conversa", "orcamento_enviado")
TIPOS = {"orcamento": "Orçamento", "visita": "Visita arquitetônica", "apresentacao": "Apresentação de casa", "indicacao": "Indicação de casa"}
AUTORIZACAO = {"pendente": "Pendente", "autorizado": "Autorizada", "revogado": "Revogada"}
EVENTOS = {"nao_autorizado": "Não autorizados", "caso_a_caso": "Caso a caso", "autorizado": "Autorizados"}
# Campos do pedido que NÃO são dados pessoais (ficam depois de anonimizar). O resto vira vazio; os de identificação, "(apagado)".
NEUTROS = {"casa", "tipo_producao", "staff", "convidados", "catering", "mobiliario", "audiovisual", "cenografia", "vinculo", "usos",
           "eventos", "interesse", "pessoas", "modo"}
IDENTIFICACAO = ("nome", "empresa", "email", "whatsapp", "instituicao")
FICHA = ("nome", "publicada", "autorizacao", "eventos", "usos", "descricao", "arquiteto", "ano", "regiao", "capa_url", "galeria",
         "album_publico_url", "caracteristicas", "ordem")
MIMES = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}
MAX_FOTO = 10 * 1024 * 1024
RE_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,80}$")


def _cfg(con, chave: str, padrao: str = "") -> str:
    r = con.execute("SELECT valor FROM configuracao WHERE chave=?", (chave,)).fetchone()
    return (r[0] if r and r[0] is not None else "") or padrao


def _estado(con, chave: str, padrao: str = "") -> str:
    r = con.execute("SELECT valor FROM producao_estado WHERE chave=?", (chave,)).fetchone()
    return (r[0] if r and r[0] is not None else "") or padrao


def _estado_set(con, chave: str, valor: str) -> None:
    con.execute("INSERT INTO producao_estado (chave, valor) VALUES (?,?) ON CONFLICT(chave) DO UPDATE SET valor=excluded.valor", (chave, valor))


def coleta_min(con) -> int:
    try:
        return max(0, int(_cfg(con, "producoes.coleta_min", "10")))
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


def pasta_anexos() -> Path:
    p = Path(os.environ.get("CAMP_PRODUCOES_DIR") or Path(settings.CAMP_DB_PATH).resolve().parent / "producoes_anexos")
    p.mkdir(parents=True, exist_ok=True)
    return p


def _apagar_anexos(sid: int) -> int:
    n = 0
    try:
        for f in pasta_anexos().glob(f"{int(sid)}-*"):
            f.unlink(missing_ok=True)
            n += 1
    except OSError:
        pass
    return n


# ---------------------------------------------------------------- pedidos: gravar e anonimizar
def _anonimizar_dados(d: dict) -> dict:
    campos = d.get("campos") if isinstance(d.get("campos"), dict) else {}
    novo = {}
    for k, v in campos.items():
        if k in IDENTIFICACAO:
            novo[k] = APAGADO if v not in (None, "") else v
        elif k in NEUTROS:
            novo[k] = v
        else:
            novo[k] = [] if isinstance(v, list) else ""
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
    velho = con.execute("SELECT anonimizado FROM producao_pedido WHERE site_id=?", (sid,)).fetchone()
    anon = bool(velho and velho["anonimizado"]) or bool(x.get("anonimizado"))
    campos = x.get("campos") if isinstance(x.get("campos"), dict) else {}
    d = {"campos": campos, "consentimentos": x.get("consentimentos") if isinstance(x.get("consentimentos"), dict) else {},
         "anexos": [a for a in (x.get("anexos") or []) if isinstance(a, dict)], "versao_contrato": _txt(x.get("versao_contrato"), 10),
         "confirmado_site_em": _utc(x.get("confirmado_em"))}
    if anon:
        d = _anonimizar_dados(d)
    tipo = str(x.get("tipo") or "")
    vals = {
        "protocolo": _txt(x.get("protocolo"), 40), "tipo": tipo if tipo in TIPOS else _txt(tipo, 20), "criado": _utc(x.get("criado")) or None,
        "alterado_em": _utc(x.get("alterado_em")) or None, "casa": _txt(x.get("casa") or campos.get("casa"), 80) or None,
        "nome": APAGADO if anon else (_txt(campos.get("nome"), 150) or None),
        "email": None if anon else (_txt(campos.get("email"), 200).lower() or None),
        "whatsapp": None if anon else (_txt(campos.get("whatsapp"), 40) or None),
        "empresa": None if anon else (_txt(campos.get("empresa") or campos.get("instituicao"), 150) or None),
        "dados": json.dumps(d, ensure_ascii=False), "anonimizado": 1 if anon else 0,
    }
    cols = list(vals)
    if velho:
        con.execute(f"UPDATE producao_pedido SET {', '.join(c + '=?' for c in cols)}, visto_em=datetime('now') WHERE site_id=?", (*vals.values(), sid))
        if anon:
            con.execute("UPDATE producao_pedido SET notas=NULL WHERE site_id=?", (sid,))
            _apagar_anexos(sid)
        return 0
    con.execute(f"INSERT INTO producao_pedido (site_id, {', '.join(cols)}) VALUES (?, {', '.join('?' * len(cols))})", (sid, *vals.values()))
    return 1


def _anonimizar_ids(con, ids: list[int]) -> int:
    for sid in ids:
        r = con.execute("SELECT dados FROM producao_pedido WHERE site_id=?", (sid,)).fetchone()
        d = _anonimizar_dados(json.loads(r[0]) if r and r[0] else {})
        con.execute("UPDATE producao_pedido SET nome=?, email=NULL, whatsapp=NULL, empresa=NULL, notas=NULL, dados=?, anonimizado=1 WHERE site_id=?",
                    (APAGADO, json.dumps(d, ensure_ascii=False), sid))
        _apagar_anexos(sid)
    return len(ids)


def anonimizar_por_email(con, email: str) -> int:
    """LGPD (apagar pessoa): tira os dados pessoais dos pedidos e apaga as fotos guardadas; tipo, casa e etapa ficam. Não faz commit."""
    em = (email or "").strip().lower()
    if not em:
        return 0
    try:
        ids = [r[0] for r in con.execute("SELECT site_id FROM producao_pedido WHERE lower(email)=? AND anonimizado=0", (em,))]
    except Exception:  # noqa: BLE001  (banco sem a migração 277)
        return 0
    return _anonimizar_ids(con, ids)


# ---------------------------------------------------------------- casas: espelho
def _gravar_casa(con, f: dict) -> bool:
    slug = str(f.get("slug") or "").strip()
    if not RE_SLUG.match(slug):
        return False
    con.execute("INSERT INTO producao_casa (slug, nome, dados, atualizado_em) VALUES (?,?,?,datetime('now')) "
                "ON CONFLICT(slug) DO UPDATE SET nome=excluded.nome, dados=excluded.dados, atualizado_em=excluded.atualizado_em",
                (slug, _txt(f.get("nome"), 200), json.dumps(f, ensure_ascii=False)))
    return True


def _buscar_casas(con, wp) -> int | None:
    """Espelha GET …/casas. None = site sem a rota."""
    r = wp.h.get(f"{ROTA}/casas")
    if _sem_rota(r):
        return None
    if r.status_code >= 400:
        raise RuntimeError(f"O site respondeu {r.status_code} ao buscar as casas")
    n = 0
    for f in _json(r).get("casas") or []:
        if isinstance(f, dict) and _gravar_casa(con, f):
            n += 1
    return n


# ---------------------------------------------------------------- busca no site
def coletar(con=None, wp=None) -> dict:
    """Uma volta da busca: pedidos (página a página; confirma ao site só depois do COMMIT) e casas. Nunca levanta."""
    fechar = con is None
    con = con or connect()
    out = {"lidos": 0, "novos": 0, "confirmados": 0, "casas": 0, "sem_rota": False, "erro": None}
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
                        con.execute(f"UPDATE producao_pedido SET confirmado_em=datetime('now') WHERE site_id IN ({q})", conf)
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
        n_casas = _buscar_casas(con, wp)
        out["casas"] = n_casas or 0
        _estado_set(con, "sem_rota", "")
        _estado_set(con, "ultimo_erro", out["erro"] or "")
        con.commit()
        if out["erro"]:
            registrar(logging.WARNING, "producoes_coleta", "Confirmação dos pedidos de produções ao site falhou")
    except Exception as e:  # noqa: BLE001
        out["erro"] = str(e)[:200]
        try:
            con.rollback()
            _estado_set(con, "ultimo_erro", out["erro"])
        except Exception:  # noqa: BLE001
            pass
        registrar(logging.WARNING, "producoes_coleta", "Busca dos pedidos de produções no site com problema", erro=type(e).__name__)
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
    """A volta automática (producoes.coleta_min; 0 desliga). Sem a senha do site: nada. Nunca levanta."""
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
        registrar(logging.WARNING, "producoes_rodada", "Rodada dos pedidos de produções com problema", erro=type(e).__name__)
        return {"erro": type(e).__name__}
    finally:
        con.close()


# ---------------------------------------------------------------- leitura
def _casas(con) -> list[dict]:
    out = []
    for r in con.execute("SELECT slug, dados, atualizado_em FROM producao_casa"):
        f = json.loads(r["dados"]) if r["dados"] else {}
        f["slug"] = r["slug"]
        gal = f.get("galeria") if isinstance(f.get("galeria"), list) else []
        f["fotos"] = len(gal) + (1 if f.get("capa_url") else 0)
        f["autorizacao_nome"] = AUTORIZACAO.get(str(f.get("autorizacao") or ""), str(f.get("autorizacao") or ""))
        f["eventos_nome"] = EVENTOS.get(str(f.get("eventos") or ""), str(f.get("eventos") or ""))
        f["atualizado_em"] = r["atualizado_em"]
        out.append(f)
    out.sort(key=lambda f: (int(f.get("ordem") or 0) if str(f.get("ordem") or "0").lstrip("-").isdigit() else 0, str(f.get("nome") or "").lower()))
    return out


def _nomes_casas(con) -> dict:
    return {r[0]: r[1] or r[0] for r in con.execute("SELECT slug, nome FROM producao_casa")}


def _linha(r, casas: dict) -> dict:
    d = json.loads(r["dados"]) if r["dados"] else {}
    casa = r["casa"] or ""
    return {"id": r["site_id"], "protocolo": r["protocolo"] or "", "tipo": r["tipo"] or "", "tipo_nome": TIPOS.get(r["tipo"] or "", r["tipo"] or ""),
            "criado": r["criado"] or "", "casa": casa, "casa_nome": "Indicação da CAMP" if casa == "indicacao_camp" else casas.get(casa, casa),
            "nome": r["nome"] or "", "email": r["email"] or "", "whatsapp": r["whatsapp"] or "", "empresa": r["empresa"] or "",
            "etapa": r["etapa"], "etapa_nome": ETAPAS.get(r["etapa"], r["etapa"]), "responsavel": r["responsavel"] or "",
            "anexos": len(d.get("anexos") or []), "anonimizado": bool(r["anonimizado"]), "confirmado_em": r["confirmado_em"] or ""}


def _detalhe(con, r) -> dict:
    d = json.loads(r["dados"]) if r["dados"] else {}
    x = _linha(r, _nomes_casas(con))
    x.update({"campos": d.get("campos") or {}, "consentimentos": d.get("consentimentos") or {}, "anexos_lista": d.get("anexos") or [],
              "versao_contrato": d.get("versao_contrato") or "", "notas": json.loads(r["notas"]) if r["notas"] else [], "etapa_em": r["etapa_em"] or "",
              "alterado_em": r["alterado_em"] or ""})
    return x


def filtrar(con, tipo: str = "", etapa: str = "", q: str = "") -> list[dict]:
    casas = _nomes_casas(con)
    itens = [_linha(r, casas) for r in con.execute("SELECT * FROM producao_pedido ORDER BY criado DESC, site_id DESC")]
    if tipo in TIPOS:
        itens = [x for x in itens if x["tipo"] == tipo]
    if etapa == "abertas":
        itens = [x for x in itens if x["etapa"] in ABERTAS]
    elif etapa in ETAPAS:
        itens = [x for x in itens if x["etapa"] == etapa]
    if q:
        qq = q.strip().lower()
        itens = [x for x in itens if qq in f"{x['nome']} {x['email']} {x['empresa']} {x['protocolo']} {x['casa_nome']}".lower()]
    return itens


def numeros(con) -> dict:
    try:
        rows = con.execute("SELECT etapa, tipo FROM producao_pedido").fetchall()
    except Exception:  # noqa: BLE001
        return {}
    return {"pedidos": len(rows), "novos": sum(1 for r in rows if r[0] == "novo"), "abertos": sum(1 for r in rows if r[0] in ABERTAS),
            "fechados": sum(1 for r in rows if r[0] == "fechado"), "por_tipo": {t: sum(1 for r in rows if r[1] == t) for t in TIPOS}}


def novos(con) -> int:
    """Para "Precisa de você": pedidos ainda na etapa Novo."""
    try:
        return con.execute("SELECT COUNT(*) FROM producao_pedido WHERE etapa='novo'").fetchone()[0]
    except Exception:  # noqa: BLE001
        return 0


# ---------------------------------------------------------------- telas (só admin e master)
def _um(con, sid: int):
    r = con.execute("SELECT * FROM producao_pedido WHERE site_id=?", (int(sid),)).fetchone()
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
def listar(tipo: str = "", etapa: str = "", q: str = "", u: dict = Depends(auth.exige("admin"))) -> dict:
    con = connect()
    try:
        return {"itens": filtrar(con, tipo, etapa, q), "etapas": ETAPAS, "tipos": TIPOS, "numeros": numeros(con), "casas": _casas(con),
                "autorizacao": AUTORIZACAO, "eventos": EVENTOS, "site": _status_site(con)}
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
        return _detalhe(con, _um(con, sid))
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
            con.execute("UPDATE producao_pedido SET etapa=?, etapa_em=datetime('now') WHERE site_id=?", (b.etapa, int(sid)))
            mudou = True
        if b.responsavel is not None:
            con.execute("UPDATE producao_pedido SET responsavel=? WHERE site_id=?", (_txt(b.responsavel, 80) or None, int(sid)))
            mudou = True
        nota = (b.nota or "").strip()[:2000]
        if nota:
            if r["anonimizado"]:
                raise HTTPException(409, "Os dados desta pessoa foram apagados (LGPD): o pedido não recebe notas novas.")
            notas = json.loads(r["notas"]) if r["notas"] else []
            notas.append({"em": _agora(), "quem": _txt((u or {}).get("nome") or (u or {}).get("email") or "painel", 60), "texto": nota})
            con.execute("UPDATE producao_pedido SET notas=? WHERE site_id=?", (json.dumps(notas, ensure_ascii=False), int(sid)))
            mudou = True
        if not mudou:
            raise HTTPException(400, "Nada para mudar")
        con.commit()
        registrar(logging.INFO, "producoes_pedido", "Pedido de produção atualizado no painel", site_id=int(sid), etapa=b.etapa or "")
        return _detalhe(con, _um(con, sid))
    finally:
        con.close()


def _tipo_imagem(b: bytes) -> str:
    if b[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if b[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if b[:4] == b"RIFF" and b[8:12] == b"WEBP":
        return "image/webp"
    return ""


def _resposta_foto(conteudo: bytes, mime: str) -> Response:
    return Response(conteudo, media_type=mime, headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


@router.get("/pedidos/{sid}/anexo/{n}")
def anexo(sid: int, n: int, u: dict = Depends(auth.exige("admin"))):
    """Foto da apresentação: da cópia guardada ou, na primeira vez, baixada do site e guardada."""
    if n < 0 or n > 20:
        raise HTTPException(404, "Foto não encontrada")
    con = connect()
    try:
        r = _um(con, sid)
        if r["anonimizado"]:
            raise HTTPException(410, "Os dados desta pessoa foram apagados (LGPD): as fotos também.")
        pasta = pasta_anexos()
        for ext_mime, ext in MIMES.items():
            f = pasta / f"{int(sid)}-{int(n)}.{ext}"
            if f.is_file():
                return _resposta_foto(f.read_bytes(), ext_mime)
        _exige_site(con)
        try:
            resp = _wp().h.get(f"{ROTA}/pedidos/{int(sid)}/anexo/{int(n)}")
        except Exception as e:  # noqa: BLE001
            raise HTTPException(502, "O site não respondeu agora: tente de novo em instantes") from e
        if resp.status_code == 410:
            _anonimizar_ids(con, [int(sid)])
            con.commit()
            raise HTTPException(410, "Os dados desta pessoa foram apagados no site (LGPD): as fotos também.")
        if _sem_rota(resp):
            raise HTTPException(409, MSG_SITE_ANTIGO)
        if resp.status_code == 404:
            raise HTTPException(404, "O site não tem esta foto.")
        if resp.status_code >= 400:
            raise HTTPException(502, f"O site respondeu {resp.status_code}")
        conteudo = resp.content or b""
        mime = _tipo_imagem(conteudo)
        if not mime or len(conteudo) > MAX_FOTO:
            raise HTTPException(502, "O site devolveu um arquivo que não é foto (JPG, PNG ou WebP até 10 MB).")
        alvo = pasta / f"{int(sid)}-{int(n)}.{MIMES[mime]}"
        tmp = alvo.with_suffix(alvo.suffix + ".tmp")
        tmp.write_bytes(conteudo)
        tmp.replace(alvo)
        return _resposta_foto(conteudo, mime)
    finally:
        con.close()


@router.get("/casas")
def casas(u: dict = Depends(auth.exige("admin"))) -> dict:
    con = connect()
    try:
        return {"casas": _casas(con), "autorizacao": AUTORIZACAO, "eventos": EVENTOS, "site": _status_site(con)}
    finally:
        con.close()


def _erro_casa(r) -> HTTPException:
    d = _json(r)
    cod = str(d.get("code") or "")
    if _sem_rota(r):
        return HTTPException(409, MSG_SITE_ANTIGO)
    if cod == "camp_prod_sem_nome":
        return HTTPException(400, "Casa nova precisa de nome.")
    if r.status_code == 400:
        return HTTPException(400, _txt(d.get("message"), 300) or "O site recusou os dados.")
    return HTTPException(502, f"O site respondeu {r.status_code}")


def _slug_ok(slug: str) -> str:
    s = (slug or "").strip()
    if not RE_SLUG.match(s):
        raise HTTPException(400, "Endereço (slug) inválido: só letras minúsculas, números e hífen")
    return s


def corpo_casa(b: dict) -> dict:
    """O que vai ao site: só os campos da ficha; vazio não é enviado (no site vazio não apaga); "__limpar__" vai como está."""
    out = {}
    for k in FICHA:
        if k not in b:
            continue
        v = b[k]
        if v is None or (isinstance(v, str) and not v.strip()):
            continue
        if k == "capa_url" and v != LIMPAR:
            raise HTTPException(400, "A capa só muda por foto nova (ou “__limpar__” para tirar)")
        if k == "autorizacao" and v not in AUTORIZACAO and v != LIMPAR:
            raise HTTPException(400, "Autorização desconhecida")
        if k == "eventos" and v not in EVENTOS and v != LIMPAR:
            raise HTTPException(400, "Eventos: valor desconhecido")
        if k == "publicada":
            v = bool(v)
        if k in ("usos", "caracteristicas") and isinstance(v, str) and v != LIMPAR:
            v = [s.strip() for s in v.split(",") if s.strip()]
        if k == "galeria" and v != LIMPAR:
            if not isinstance(v, list):
                raise HTTPException(400, "Galeria: lista de fotos")
            v = [{kk: g[kk] for kk in ("id", "credito", "alt") if kk in g} for g in v if isinstance(g, dict) and g.get("id")]
        out[k] = v
    return out


@router.post("/casas/{slug}")
def salvar_casa(slug: str, b: dict, u: dict = Depends(auth.exige("admin"))) -> dict:
    s = _slug_ok(slug)
    corpo = corpo_casa(b if isinstance(b, dict) else {})
    if not corpo:
        raise HTTPException(400, "Nada para mudar")
    con = connect()
    try:
        _exige_site(con)
        try:
            resp = _wp().h.post(f"{ROTA}/casas/{s}", json=corpo)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(502, "O site não respondeu agora: nada mudou. Tente de novo em instantes") from e
        if resp.status_code >= 400:
            raise _erro_casa(resp)
        d = _json(resp)
        ficha = d.get("ficha") if isinstance(d.get("ficha"), dict) else d
        if not ficha.get("slug"):
            ficha = dict(ficha, slug=s)
        _gravar_casa(con, ficha)
        con.commit()
        registrar(logging.INFO, "producoes_casa", "Ficha de casa para produções salva no site", slug=s, campos=",".join(sorted(corpo)))
        return {"casa": next((c for c in _casas(con) if c["slug"] == s), ficha)}
    finally:
        con.close()


@router.post("/casas/{slug}/imagem")
async def enviar_imagem(slug: str, arquivo: UploadFile = File(...), credito: str = Form(""), alt: str = Form(""), papel: str = Form("galeria"),
                        u: dict = Depends(auth.exige("admin"))) -> dict:
    s = _slug_ok(slug)
    if papel not in ("capa", "galeria"):
        raise HTTPException(400, "Papel da foto: capa ou galeria")
    if not credito.strip():
        raise HTTPException(400, "Informe o crédito da foto (quem fotografou)")
    conteudo = await arquivo.read(MAX_FOTO + 1)
    if len(conteudo) > MAX_FOTO:
        raise HTTPException(400, "A foto passa de 10 MB")
    mime = _tipo_imagem(conteudo)
    if not mime:
        raise HTTPException(400, "Envie uma foto JPG, PNG ou WebP")
    con = connect()
    try:
        _exige_site(con)
        nome = re.sub(r"[^A-Za-z0-9._-]+", "-", arquivo.filename or "")[:80] or f"foto.{MIMES[mime]}"
        try:
            wp = _wp()
            resp = wp.h.post(f"{ROTA}/casas/{s}/imagem", files={"arquivo": (nome, conteudo, mime)},
                             data={"credito": _txt(credito, 200), "alt": _txt(alt, 300), "papel": papel})
        except Exception as e:  # noqa: BLE001
            raise HTTPException(502, "O site não respondeu agora: a foto não foi enviada. Tente de novo em instantes") from e
        if resp.status_code >= 400:
            raise _erro_casa(resp)
        d = _json(resp)
        try:
            _buscar_casas(con, wp)      # a ficha volta do site com a foto nova
            con.commit()
        except Exception:  # noqa: BLE001
            pass
        registrar(logging.INFO, "producoes_casa", "Foto de casa para produções enviada ao site", slug=s, papel=papel)
        return {"id": d.get("id"), "url": d.get("url") or "", "casa": next((c for c in _casas(con) if c["slug"] == s), None)}
    finally:
        con.close()
