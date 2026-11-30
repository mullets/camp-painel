"""Pesquisa de público e satisfação da visita à Residência João Marino (CAMP-PESQUISA, 29/11/2026).

Rafael: "Faça o painel de pesquisas de satisfação, onde ficam os resultados, gráficos de público etc., bem bom pra relatórios".
Formulário no Tally (rascunho jePYea; ver docs/pesquisa-visita-tally.md). Como o painel não recebe chamadas de fora:
- O SITE recebe o webhook do Tally (POST /wp-json/camp/v1/pesquisa/tally; confere a assinatura Tally-Signature com o segredo guardado
  no site) e guarda cada resposta uma vez só. O painel BUSCA (GET /painel/pesquisas?desde=, contrato 1.40), no coletor
  (`pesquisa.coleta_min`) e em "Sincronizar agora". O e-mail de quem aceitou receber novidades NÃO vem para cá: fica no site e entra
  na lista do Sender com a origem "Pesquisa de visita" (chega a Contatos pelo caminho de sempre).
- Correspondência campo → chave estável (q1, q2_recepcao…): padrão em `pesquisa_mapa_padrao.json` (o formulário criado pela API do Tally),
  casando pela chave do Tally (aprendida na primeira resposta), pelo texto exato da pergunta ou, nas matrizes, pelo texto da linha.
  A equipe pode corrigir (tabela pesquisa_mapa) e vê os "campos sem correspondência".
- CONVITES (Rafael, 29/11/2026): SÓ para quem teve a entrada confirmada na portaria do site, `pesquisa.atraso_min` (120) depois da
  entrada (hora da pessoa `ingresso_pessoa.entrou_em`; compra sem ingresso por pessoa: `ingresso.entrada_em`, contrato 1.40; sem
  nenhuma hora de entrada mas com entrada registrada: fim da sessão + 120). Ingresso sem entrada NUNCA recebe. Um convite por
  ingresso (UNIQUE), um lembrete depois de `pesquisa.lembrete_dias` (3; 0 = sem), quem pediu para sair (contato_descadastro) fica de
  fora, e o mesmo e-mail não recebe dois convites da mesma sessão. O link é `pesquisa.tally_url` + ?sessao=&convite= (token opaco):
  nunca e-mail nem nome. Sai SÓ pelo site/Sender (POST /painel/pesquisa/convite; TR35 pesquisa_convite e TR36 pesquisa_lembrete,
  variáveis {{nome}} {{visita}} {{data_visita}} {{link_pesquisa}} {{desconto}} {{validade_voucher}} {{prazo_resposta}}); sem o modelo,
  nada sai e a tela diz.
  DESLIGADO por padrão (`pesquisa.envio_ativo` = 0); "Ver quem receberia" mostra a lista sem mandar.
- Indicadores (só respostas válidas: sem as de teste e sem a segunda resposta do mesmo convite), comparação com o período anterior e
  n pequeno (n < 5): os números aparecem com o aviso "poucas respostas"; sem comparação nem ponto de série. Relatório para patrocinador: o mesmo painel em página A4.
- LGPD: só admin e master. Respostas guardadas `pesquisa.retencao_meses` (24); a limpeza simula antes. Nada de dado pessoal no log.
- Recompensa (vouchers, outro ramo): resposta NOVA e válida com convite ligado a um ingresso chama
  `vouchers.recompensar_resposta(con, convite, ingresso_id)` SE o módulo existir (nunca levanta; uma por convite).
- CAMP-PESQUISA-ACERVO (29/11/2026, contrato 1.42): a mesma busca traz também a "Pesquisa sobre o acervo online" (quem baixou do
  site; módulo pesquisa_acervo.py). Cada resposta tem `tipo` (visita | acervo: o site diz pelo formId; site antigo: campo escondido
  "download" ou convite do acervo = acervo). Tudo daqui (indicadores, abertas, mapa, CSV) conta SÓ as da visita.
"""
from __future__ import annotations

import csv
import io
import json
import logging
import re
import secrets
import unicodedata
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from zoneinfo import ZoneInfo

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel

from . import auth
from .config import settings
from .db import connect
from .log_tecnico import registrar

router = APIRouter(prefix="/api/pesquisa", tags=["pesquisa"])

FUSO = ZoneInfo("America/Sao_Paulo")
ROTA_LISTA = "/wp-json/camp/v1/painel/pesquisas"
ROTA_CONVITE = "/wp-json/camp/v1/painel/pesquisa/convite"
ROTA_CONFIG = "/wp-json/camp/v1/painel/pesquisa/config"
VERSAO_SITE = "1.55.0"
TEMPLATE = "TR35"                      # pesquisa_convite "Pesquisa de visita — convite"
TEMPLATE_LEMBRETE = "TR36"             # pesquisa_lembrete "Pesquisa de visita — lembrete" (o TR34 já é do incentivo fiscal)
CASA = "JM"
N_MIN = 5                              # abaixo disto: aviso "poucas respostas" e nada de comparação/ponto de série (números aparecem sempre)
POR_RODADA = 20                        # convites por volta do coletor (cada escrita no site espera a pausa do portão)
MAPA_PADRAO = json.loads((Path(__file__).with_name("pesquisa_mapa_padrao.json")).read_text(encoding="utf-8"))

# nomes curtos para gráficos e relatório (o texto inteiro da pergunta fica no título)
CURTOS = {
    "q2_recepcao": "Acolhimento e recepção", "q2_informacoes": "Conteúdo e informações", "q2_mediacao": "Mediação e condução",
    "q2_conservacao": "Conservação e apresentação da casa",
    "q2_organizacao": "Organização e duração", "q2_agendamento": "Agendamento e compra", "q2_acesso": "Conforto e acesso",
    "q2_valor": "Valor do ingresso", "q18_conhecimento": "Ampliou o conhecimento sobre a arquitetura moderna paulista",
    "q18_preservacao": "Passei a valorizar mais a preservação", "q18_interesse": "Interesse em conhecer outras obras",
    "q18_instituicoes": "Papel das instituições culturais na memória",
}
TITULOS = {"q6": "Faixa etária", "q8": "Escolaridade", "q10": "Relação com a arquitetura e o patrimônio", "q11": "Frequência de visitas culturais",
           "q12": "Primeira atividade com a CAMP", "q13": "Como conheceu a CAMP", "q14": "Como soube da visita", "q15": "Principal motivação",
           "q16": "Atividades de interesse", "q17": "Canais preferidos", "q5": "Dificuldades de acesso ou participação"}
DISTRIBUICOES = ("q6", "q8", "q10", "q11", "q12", "q15", "q16", "q17")
ABERTAS = {"q4": "O que mais chamou a atenção", "q20": "O que melhorar", "q5_detalhe": "Dificuldade (detalhe)", "q9": "Área de atuação"}
SEM_RESPOSTA = {"prefiro não responder"}
NAO_SE_APLICA = re.compile(r"^\s*n[ãa]o\s+(se\s+aplica|sei\s+avaliar)", re.I)
UFS = {"AC", "AL", "AP", "AM", "BA", "CE", "DF", "ES", "GO", "MA", "MT", "MS", "MG", "PA", "PB", "PR", "PE", "PI", "RJ", "RN", "RS", "RO", "RR", "SC", "SP", "SE", "TO"}
NOTA_METODO = ("Pesquisa autorrespondida, enviada por e-mail a quem teve a entrada confirmada na visita. Os resultados descrevem quem "
               "respondeu e não toda a população de visitantes (quem responde tende a ser quem teve experiência mais marcante). As "
               "percepções são autorrelatadas e não permitem afirmar causa e efeito. Percentuais calculados sobre quem respondeu a cada "
               "pergunta (\"Não se aplica\", \"Não sei avaliar\" e \"Prefiro não responder\" ficam fora da base). Com menos de 5 respostas, "
               "os números aparecem, mas são só um indício: não comparamos com o período anterior nem traçamos a série.")


# ---------------------------------------------------------------- utilidades
def _cfg(con, chave: str, padrao: str = "") -> str:
    r = con.execute("SELECT valor FROM configuracao WHERE chave=?", (chave,)).fetchone()
    return (r[0] if r and r[0] is not None else padrao) or padrao


def _cfg_int(con, chave: str, padrao: int) -> int:
    try:
        return int(str(_cfg(con, chave, str(padrao))).strip())
    except ValueError:
        return padrao


def _estado(con, chave: str, padrao: str = "") -> str:
    try:
        r = con.execute("SELECT valor FROM pesquisa_estado WHERE chave=?", (chave,)).fetchone()
    except Exception:  # noqa: BLE001  (banco sem a migração 270)
        return padrao
    return r[0] if r and r[0] is not None else padrao


def _estado_set(con, chave: str, valor: str) -> None:
    con.execute("INSERT OR REPLACE INTO pesquisa_estado (chave, valor) VALUES (?,?)", (chave, valor))


def _agora() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _fmt(d: datetime) -> str:
    return d.strftime("%Y-%m-%d %H:%M:%S")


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
    return _fmt(d)


def _dt(s) -> datetime | None:
    try:
        return datetime.fromisoformat(str(s)) if s else None
    except ValueError:
        return None


def _txt(v, n: int) -> str:
    return re.sub(r"\s+", " ", str(v or "")).strip()[:n]


def _norm(s) -> str:
    """Texto para casar perguntas: minúsculas, sem acento, sem o número na frente ("2. "), espaços simples."""
    t = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower()
    t = re.sub(r"^\s*\d{1,2}\s*[.)\-–]\s*", "", t)
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s/]", " ", t)).strip()


def _wp():
    """Cliente do site (os testes trocam por um falso)."""
    return __import__("app.wp", fromlist=["WP"]).WP()


def _tem_site(con) -> bool:
    return bool(_cfg(con, "wp.app_password", settings.WP_APP_PASSWORD))


def sessao_de(data: str, hora: str) -> str:
    """JM-AAAAMMDD-HHMM (vai no link e volta como campo escondido)."""
    return f"{CASA}-{data.replace('-', '')}-{hora.replace(':', '')}"


# ---------------------------------------------------------------- perguntas e correspondência
def perguntas() -> dict:
    """{chave: {forma, rotulo, curto, opcoes[], pergunta?}} a partir do formulário padrão.
    forma: escala5 | nps | matriz | escolha | multipla | texto | email | escondido."""
    out = {}
    for k, v in MAPA_PADRAO.get("campos", {}).items():
        t = v.get("tipo")
        esc = v.get("escala") or []
        forma = {"LINEAR_SCALE": "nps" if esc and esc[-1] == 10 else "escala5", "MATRIX_ROW": "matriz", "CHECKBOXES": "multipla",
                 "MULTIPLE_CHOICE": "escolha", "DROPDOWN": "escolha", "TEXTAREA": "texto", "INPUT_TEXT": "texto", "INPUT_EMAIL": "email",
                 "HIDDEN_FIELD": "escondido"}.get(t, "texto")
        out[k] = {"forma": forma, "rotulo": v.get("label", k), "curto": CURTOS.get(k) or TITULOS.get(k) or re.sub(r"^\d+\.\s*", "", v.get("label", k)),
                  "opcoes": list((v.get("opcoes") or {}).keys()), "pergunta": v.get("pergunta", "")}
    return out


PERGUNTAS = perguntas()
PERGUNTAS_VISITA = PERGUNTAS


def _indices_padrao() -> tuple[dict, dict]:
    """Textos → chave. Aspectos e impacto (q2_*, q18_*) eram linhas de matriz e no formulário publicado viraram escalas
    separadas: o texto entra nos dois índices (linha da matriz antiga e pergunta solta nova). 'aliases' = textos antigos."""
    rot, lin = {}, {}
    for k, v in MAPA_PADRAO.get("campos", {}).items():
        textos = [v.get("label")] + list(v.get("aliases") or [])
        if v.get("tipo") == "MATRIX_ROW":
            for t in textos:
                lin[_norm(t)] = k
                rot.setdefault(_norm(t), k)
            rot.setdefault(_norm(v.get("pergunta")), "__matriz__")
        elif v.get("tipo") != "HIDDEN_FIELD":
            for t in textos:
                rot.setdefault(_norm(t), k)
    return rot, lin


def _chaves_webhook() -> dict:
    """'question_<id>' (chave que o webhook do Tally manda) → chave estável, do formulário publicado."""
    return {v["webhook_key"]: k for k, v in MAPA_PADRAO.get("campos", {}).items() if v.get("webhook_key")}


ROT_PADRAO, LIN_PADRAO = _indices_padrao()
ROT_VISITA, LIN_VISITA = ROT_PADRAO, LIN_PADRAO
KEY_VISITA = _chaves_webhook()
LEGADO = {k for k, v in MAPA_PADRAO.get("campos", {}).items() if v.get("legado")}   # fora do formulário publicado


def _mapa_editado(con) -> dict:
    try:
        return {r[0]: r[1] for r in con.execute("SELECT origem, chave FROM pesquisa_mapa")}
    except Exception:  # noqa: BLE001
        return {}


def _escala(v) -> int | None:
    """Número de escala: 4, "4", "4 · Bom", ["4 · Bom"]. "Não se aplica"/"Não sei avaliar" → None."""
    if isinstance(v, list):
        v = v[0] if v else None
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return int(v)
    s = str(v).strip()
    if NAO_SE_APLICA.match(s):
        return None
    m = re.match(r"^(\d{1,2})\b", s)
    return int(m.group(1)) if m else None


def _lista(v) -> list[str]:
    if v is None or v == "":
        return []
    if isinstance(v, list):
        return [_txt(x, 300) for x in v if _txt(x, 300)]
    return [_txt(v, 300)]


def normalizar(campos: list, mapa: dict | None = None, aprender: list | None = None, base: tuple | None = None) -> tuple[dict, list]:
    """Campos do site → ({chave: valor}, [campos sem correspondência]). Matriz: {chave_linha: 1..5 | "na"}.
    `aprender` recebe (origem, chave) das chaves do Tally casadas pelo texto (para gravar depois).
    `base` = (PERGUNTAS, ROT_PADRAO, LIN_PADRAO, KEY_PADRAO) de outra pesquisa (a do acervo); sem ela, a da visita."""
    PERGUNTAS, ROT_PADRAO, LIN_PADRAO, KEY_PADRAO = base or (PERGUNTAS_VISITA, ROT_VISITA, LIN_VISITA, KEY_VISITA)
    mapa = mapa or {}
    out: dict = {}
    sobra: list = []
    for f in campos or []:
        if not isinstance(f, dict):
            continue
        key, rot, val = str(f.get("key") or ""), str(f.get("rotulo") or f.get("label") or ""), f.get("valor")
        tipo = str(f.get("tipo") or "")
        if tipo.startswith("HIDDEN") or tipo == "INPUT_EMAIL":
            continue
        ch = (mapa.get("key:" + key) or KEY_PADRAO.get(key)) if key else None
        nr = _norm(rot)
        if not ch:
            ch = mapa.get("rotulo:" + nr) or ROT_PADRAO.get(nr)
            if ch and key and aprender is not None and ch != "__matriz__":
                aprender.append(("key:" + key, ch))
        if ch == "-":
            continue
        if isinstance(val, dict):                      # matriz: {texto da linha: texto da coluna}
            for linha, col in val.items():
                cl = mapa.get("linha:" + _norm(linha)) or LIN_PADRAO.get(_norm(linha))
                if not cl:
                    sobra.append({"key": key, "rotulo": f"{rot} · {linha}", "tipo": "MATRIX_ROW", "exemplo": _txt(col, 80)})
                    continue
                if cl == "-":
                    continue
                n = _escala(col)
                out[cl] = n if n is not None and 1 <= n <= 5 else ("na" if col not in (None, "", []) else None)
                if out[cl] is None:
                    del out[cl]
            continue
        if not ch or ch == "__matriz__" or ch not in PERGUNTAS:
            if val not in (None, "", []):
                sobra.append({"key": key, "rotulo": rot, "tipo": tipo, "exemplo": _txt(val if not isinstance(val, list) else ", ".join(map(str, val)), 80)})
            continue
        forma = PERGUNTAS[ch]["forma"]
        if forma in ("escala5", "nps", "matriz"):
            n = _escala(val)
            lim = 10 if forma == "nps" else 5
            if n is not None and (0 if forma == "nps" else 1) <= n <= lim:
                out[ch] = n
            elif forma == "matriz" and val not in (None, "", []):
                out[ch] = "na"
        elif forma == "multipla":
            ls = _lista(val)
            if ls:
                out[ch] = ls
        elif forma == "escolha":
            ls = _lista(val)
            if ls:
                out[ch] = ls[0]
        else:
            t = _txt(val if not isinstance(val, list) else ", ".join(map(str, val)), 2000)
            if t:
                out[ch] = t
    return out, sobra


# ---------------------------------------------------------------- busca no site (site → painel)
def _recompensar(con, convite: str, ingresso_id: int) -> None:
    """Gancho dos vouchers (outro ramo). Sem o módulo: nada. Nunca levanta."""
    try:
        from . import vouchers  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        return
    f = getattr(vouchers, "recompensar_resposta", None)
    if not callable(f):
        return
    try:
        f(con, convite, int(ingresso_id))
    except Exception as e:  # noqa: BLE001
        registrar(logging.WARNING, "pesquisa_recompensa", "Recompensa da pesquisa com problema", erro=type(e).__name__)


def _gravar(con, x: dict, mapa: dict) -> int:
    """Grava/atualiza uma resposta. Devolve 1 se era nova. Liga ao convite (uma resposta por convite)."""
    rid = _txt(x.get("resposta_id"), 80)
    if not rid:
        return 0
    campos = [{"key": _txt(c.get("key"), 80), "rotulo": _txt(c.get("rotulo"), 400), "tipo": _txt(c.get("tipo"), 30), "valor": c.get("valor")}
              for c in (x.get("campos") or []) if isinstance(c, dict) and str(c.get("tipo") or "") != "INPUT_EMAIL"]
    sessao = re.sub(r"[^A-Za-z0-9_\-|:]", "", str(x.get("sessao") or ""))[:60]
    convite = re.sub(r"[^A-Za-z0-9_\-]", "", str(x.get("convite") or ""))[:64]
    download = re.sub(r"[^0-9]", "", str(x.get("download") or ""))[:12]
    tipo = _tipo_resposta(con, x, convite, download)
    resp = _utc(x.get("respondida_em")) or _utc(x.get("recebida_em")) or _fmt(_agora())
    vals = {"site_id": int(x.get("id") or 0) or None, "formulario": _txt(x.get("formulario"), 40), "recebida_em": _utc(x.get("recebida_em")) or None,
            "respondida_em": resp, "sessao": sessao or None, "convite": convite or None,
            "campos": json.dumps(campos, ensure_ascii=False), "optin": 1 if x.get("optin") else 0,
            "anonimizado": 1 if x.get("anonimizado") else 0, "alterado_em": _utc(x.get("alterado_em")) or None,
            "tipo": tipo, "download": download or None}
    velho = con.execute("SELECT id FROM pesquisa_resposta WHERE resposta_id=?", (rid,)).fetchone()
    aprender: list = []
    normalizar(campos, mapa, aprender, base=_base_acervo() if tipo == "acervo" else None)
    for origem, ch in aprender:
        con.execute("INSERT OR IGNORE INTO pesquisa_mapa (origem, chave, por) VALUES (?,?, 'aprendido')", (origem, ch))
        mapa.setdefault(origem, ch)
    if velho:
        con.execute(f"UPDATE pesquisa_resposta SET {', '.join(k + '=?' for k in vals)}, visto_em=datetime('now') WHERE id=?", (*vals.values(), velho[0]))
        return 0
    if tipo == "acervo":
        return _gravar_acervo(con, rid, sessao, convite, resp, vals)
    teste = 1 if sessao.lower().startswith("teste") else 0
    dup = 0
    conv = None
    if convite:
        dup = 1 if con.execute("SELECT 1 FROM pesquisa_resposta WHERE convite=? AND duplicada=0", (convite,)).fetchone() else 0
        conv = con.execute("SELECT ingresso_site_id FROM pesquisa_convite WHERE token=?", (convite,)).fetchone()
        if conv and not dup:
            con.execute("UPDATE pesquisa_convite SET respondido_em=? WHERE token=? AND respondido_em IS NULL", (resp, convite))
    con.execute(f"INSERT INTO pesquisa_resposta (resposta_id, teste, duplicada, {', '.join(vals)}, visto_em) VALUES (?,?,?, {', '.join('?' * len(vals))}, datetime('now'))",
                (rid, teste, dup, *vals.values()))
    if conv and not dup and not teste:
        _recompensar(con, convite, conv[0])
    return 1


def _base_acervo():
    from . import pesquisa_acervo
    return pesquisa_acervo.BASE


def _tipo_resposta(con, x: dict, convite: str, download: str) -> str:
    """visita | acervo. O site diz (contrato 1.42, pelo formId); site antigo: campo "download" ou convite do acervo = acervo."""
    t = str(x.get("tipo") or "")
    if t in ("visita", "acervo"):
        return t
    if download:
        return "acervo"
    if convite:
        try:
            if con.execute("SELECT 1 FROM pesquisa_acervo_convite WHERE token=?", (convite,)).fetchone():
                return "acervo"
        except Exception:  # noqa: BLE001  (banco sem a migração 272)
            pass
    return "visita"


def _gravar_acervo(con, rid: str, sessao: str, convite: str, resp: str, vals: dict) -> int:
    """Resposta NOVA da pesquisa do acervo: liga ao convite do acervo (uma por convite) e dá o voucher da campanha do acervo."""
    teste = 1 if sessao.lower().startswith("teste") else 0
    dup = 0
    conv = None
    if convite:
        dup = 1 if con.execute("SELECT 1 FROM pesquisa_resposta WHERE convite=? AND duplicada=0", (convite,)).fetchone() else 0
        conv = con.execute("SELECT uso_id FROM pesquisa_acervo_convite WHERE token=?", (convite,)).fetchone()
        if conv and not dup:
            con.execute("UPDATE pesquisa_acervo_convite SET respondido_em=? WHERE token=? AND respondido_em IS NULL", (resp, convite))
    con.execute(f"INSERT INTO pesquisa_resposta (resposta_id, teste, duplicada, {', '.join(vals)}, visto_em) VALUES (?,?,?, {', '.join('?' * len(vals))}, datetime('now'))",
                (rid, teste, dup, *vals.values()))
    if conv and not dup and not teste:
        try:
            from . import vouchers
            f = getattr(vouchers, "recompensar_acervo", None)
            if callable(f):
                f(con, convite, int(conv[0]))
        except Exception as e:  # noqa: BLE001
            registrar(logging.WARNING, "pesquisa_recompensa", "Recompensa da pesquisa do acervo com problema", erro=type(e).__name__)
    return 1


def coletar(con=None, wp=None) -> dict:
    """Uma volta da busca das respostas no site. Incremental. Nunca levanta."""
    fechar = con is None
    con = con or connect()
    out = {"lidos": 0, "novos": 0, "sem_rota": False, "erro": None}
    novas: list[int] = []
    try:
        wp = wp or _wp()
        params = {}
        desde = _estado(con, "desde")
        if desde:
            params["desde"] = desde
        r = wp.h.get(ROTA_LISTA, params=params)
        if r.status_code == 404:
            out["sem_rota"] = True
            _estado_set(con, "sem_rota", "1")
            con.commit()
            return out
        if r.status_code >= 400:
            raise RuntimeError(f"O site respondeu {r.status_code} ao buscar as respostas da pesquisa")
        d = r.json()
        if not isinstance(d, dict):
            raise RuntimeError("O site devolveu formato inválido para as respostas da pesquisa")
        mapa = _mapa_editado(con)
        for x in d.get("itens") or []:
            if isinstance(x, dict):
                out["lidos"] += 1
                try:
                    if _gravar(con, x, mapa):
                        out["novos"] += 1
                        r_id = con.execute("SELECT id FROM pesquisa_resposta WHERE resposta_id=? AND teste=0 AND duplicada=0", (_txt(x.get("resposta_id"), 80),)).fetchone()
                        if r_id:
                            novas.append(r_id[0])
                except Exception as e:  # noqa: BLE001  (uma resposta estranha não trava as outras)
                    out["ignoradas"] = out.get("ignoradas", 0) + 1
                    registrar(logging.WARNING, "pesquisa_coleta", "Resposta da pesquisa ignorada", erro=type(e).__name__)
        if d.get("agora"):
            try:
                _estado_set(con, "desde", (datetime.fromisoformat(str(d["agora"]).replace("Z", "+00:00")) - timedelta(minutes=2)).isoformat())
            except ValueError:
                pass
        _estado_set(con, "sem_rota", "")
        _estado_set(con, "ultimo_erro", "")
        con.commit()
        out["alerta"] = {k: v for k, v in alertar(con, novas).items() if k not in ("titulo", "corpo")}   # nota baixa: alerta logo (agrupa o que chegou nesta busca; 1 e-mail a cada 15 min)
    except Exception as e:  # noqa: BLE001
        out["erro"] = str(e)[:200]
        try:
            _estado_set(con, "ultimo_erro", out["erro"])
        except Exception:  # noqa: BLE001
            pass
        registrar(logging.WARNING, "pesquisa_coleta", "Busca das respostas da pesquisa com problema", erro=out["erro"][:160])
    finally:
        try:
            _estado_set(con, "ultima_busca", _fmt(_agora()))
            con.commit()
        except Exception:  # noqa: BLE001
            pass
        if fechar:
            con.close()
    return out


# ---------------------------------------------------------------- convites (painel decide; o site manda pelo Sender)
def _descadastrados(con) -> set:
    try:
        return {str(r[0] or "").strip().lower() for r in con.execute("SELECT email FROM contato_descadastro")}
    except Exception:  # noqa: BLE001
        return set()


def link(con, sessao: str, token: str) -> str:
    base = _cfg(con, "pesquisa.tally_url", "https://tally.so/r/jePYea").strip()
    return base + ("&" if "?" in base else "?") + urlencode({"sessao": sessao, "convite": token})


def elegiveis(con, agora: datetime | None = None, retroativo: bool = False) -> list[dict]:
    """Quem recebe convite AGORA. Regra (Rafael, 29/11/2026): só entrada confirmada na portaria; hora = entrada + atraso
    (sem a hora da entrada mas com entrada registrada: fim da sessão + atraso); dentro da janela; nunca dois ao mesmo ingresso;
    sem quem pediu para sair; um por e-mail e sessão. Devolve [{ingresso, pessoa, sessao, email, nome, quando, base}] (e-mail só aqui dentro)."""
    agora = agora or _agora()
    atraso = timedelta(minutes=max(0, _cfg_int(con, "pesquisa.atraso_min", 120)))
    janela = timedelta(days=max(1, _cfg_int(con, "pesquisa.janela_dias", 7)))
    if retroativo:          # Rafael, 29/11/2026: visitas de antes do sistema — agora (sem as 2 h), sessões dos últimos N dias
        atraso = timedelta(0)
        janela = timedelta(days=max(1, min(366, _cfg_int(con, "pesquisa.retroativo_dias", 30))))
    dur = timedelta(minutes=max(0, _cfg_int(con, "pesquisa.duracao_min", 90)))
    fora = _descadastrados(con)
    ja = {(r[0], r[1]) for r in con.execute("SELECT ingresso_site_id, pessoa_n FROM pesquisa_convite")}
    enviados_sessao = {}
    for r in con.execute("SELECT c.sessao, c.ingresso_site_id, c.pessoa_n, i.email AS em_c, p.email AS em_p FROM pesquisa_convite c "
                         "LEFT JOIN ingresso i ON i.site_id=c.ingresso_site_id LEFT JOIN ingresso_pessoa p ON p.site_id=c.ingresso_site_id AND p.n=c.pessoa_n"):
        em = (r["em_p"] or r["em_c"] or "").lower()
        if em:
            enviados_sessao.setdefault(r["sessao"], set()).add(em)
    corte = _fmt(agora - janela - timedelta(days=1))
    cols = {r[1] for r in con.execute("PRAGMA table_info(ingresso)")}
    sel_e = "entrada_em" if "entrada_em" in cols else "NULL AS entrada_em"
    out = []
    for c in con.execute(f"SELECT site_id, data, hora, email, nome, entraram, anonimizado, {sel_e} FROM ingresso "
                         "WHERE situacao IN ('pago','gratuito') AND entraram > 0 AND data >= ? ORDER BY data, hora, site_id", (corte[:10],)):
        if c["anonimizado"]:
            continue
        sess = sessao_de(c["data"], c["hora"])
        try:
            fim = datetime.fromisoformat(f"{c['data']}T{c['hora']}:00").replace(tzinfo=FUSO).astimezone(timezone.utc).replace(tzinfo=None) + dur
        except ValueError:
            continue
        pessoas = list(con.execute("SELECT n, nome, email, entrou, entrou_em, anonimizado FROM ingresso_pessoa WHERE site_id=? ORDER BY n", (c["site_id"],)))
        alvos = []
        if pessoas:
            sem_email_entrou = None
            for p in pessoas:
                if not p["entrou"] or p["anonimizado"]:
                    continue                                         # NUNCA quem não entrou
                base_t, base = (_dt(p["entrou_em"]), "entrada") if p["entrou_em"] else (_dt(c["entrada_em"]) or fim, "entrada" if c["entrada_em"] else "sessao")
                if (p["email"] or "").strip():
                    alvos.append((p["n"], p["email"].strip().lower(), p["nome"] or "", base_t, base))
                elif sem_email_entrou is None:
                    sem_email_entrou = (base_t, base)
            if sem_email_entrou and (c["email"] or "").strip():      # pessoa sem e-mail: o site manda ao comprador (pessoa 0)
                alvos.append((0, c["email"].strip().lower(), c["nome"] or "", *sem_email_entrou))
        else:                                                        # compra sem ingresso por pessoa (anterior ao contrato 1.24)
            if (c["email"] or "").strip():
                e = _dt(c["entrada_em"])
                alvos.append((0, c["email"].strip().lower(), c["nome"] or "", e or fim, "entrada" if e else "sessao"))
        for n, em, nome, base_t, base in alvos:
            if (c["site_id"], n) in ja or em in fora or not base_t:
                continue
            quando = base_t + atraso
            if quando > agora or agora - quando > janela:
                continue
            vistos = enviados_sessao.setdefault(sess, set())
            if em in vistos:
                continue
            vistos.add(em)
            out.append({"ingresso": c["site_id"], "pessoa": n, "sessao": sess, "email": em, "nome": nome, "quando": _fmt(quando),
                        "entrada_em": _fmt(base_t), "base": base, "data": c["data"], "hora": c["hora"]})
    return out


def lembretes(con, agora: datetime | None = None, so_retroativos: bool = False) -> list[dict]:
    agora = agora or _agora()
    dias = _cfg_int(con, "pesquisa.lembrete_dias", 3)
    if dias <= 0:
        return []
    corte = _fmt(agora - timedelta(days=dias))
    fora = _descadastrados(con)
    out = []
    for r in con.execute("SELECT c.*, i.email AS em_c, p.email AS em_p, COALESCE(p.nome, i.nome) AS nome FROM pesquisa_convite c "
                         "LEFT JOIN ingresso i ON i.site_id=c.ingresso_site_id LEFT JOIN ingresso_pessoa p ON p.site_id=c.ingresso_site_id AND p.n=c.pessoa_n "
                         "WHERE c.situacao='enviado' AND c.respondido_em IS NULL AND c.lembrete_em IS NULL AND c.enviado_em <= ? "
                         "AND c.enviado_em >= ?" + (" AND c.retroativo=1" if so_retroativos else ""), (corte, _fmt(agora - timedelta(days=dias + 14)))):
        em = (r["em_p"] or r["em_c"] or "").lower()
        if em in fora:
            continue
        out.append({"token": r["token"], "ingresso": r["ingresso_site_id"], "pessoa": r["pessoa_n"], "sessao": r["sessao"], "email": em, "nome": r["nome"] or ""})
    return out


def oferta(con) -> dict:
    """Recompensa por responder (Rafael: "Deixe claro que se responde ganhará o voucher para usar"). Vem da campanha ativa do módulo
    de vouchers (`vouchers.oferta_pesquisa(con)` → {pct, validade_meses} ou None). Sem o módulo ou sem campanha: sem oferta
    (o convite nunca promete um desconto que ninguém vai mandar)."""
    try:
        from . import vouchers  # type: ignore[attr-defined]
        f = getattr(vouchers, "oferta_pesquisa", None)
        d = f(con) if callable(f) else None
    except Exception:  # noqa: BLE001
        d = None
    try:
        pct, val = int((d or {}).get("pct") or 0), int((d or {}).get("validade_meses") or 0)
    except (TypeError, ValueError):
        pct, val = 0, 0
    if not 1 <= pct <= 100:
        return {"ativa": False, "pct": 0, "validade_meses": 0, "desconto": "", "validade_voucher": "", "assunto": "", "texto": ""}
    vt = (f"{val} mês" if val == 1 else f"{val} meses") if 1 <= val <= 36 else ""
    return {"ativa": True, "pct": pct, "validade_meses": val if vt else 0, "desconto": f"{pct}%", "validade_voucher": vt,
            "assunto": f"Como foi sua visita à Residência João Marino? Responda e ganhe {pct}% de desconto",
            "texto": f"Responda a pesquisa (cerca de 5 minutos) e receba por e-mail um código de {pct}% de desconto para usar em uma próxima "
                     f"atividade da CAMP. O código é pessoal, vale uma vez" + (f" e tem validade de {vt}." if vt else ".")}


def _mascara(em: str) -> str:
    u, _, d = (em or "").partition("@")
    return (u[:1] + "***@" + d) if d else ""


def _post_convite(con, wp, ingresso: int, pessoa: int, url: str, lembrete: bool, of: dict | None = None) -> tuple[str, str]:
    """→ ('enviado'|'sem_email'|'sem_template'|'sem_chave'|'sem_rota'|'nao_entrou'|'erro', detalhe)."""
    corpo = {"ingresso": ingresso, "pessoa": pessoa, "link": url, "lembrete": 1 if lembrete else 0}
    if of and of.get("ativa"):                         # contrato 1.40 (OPCIONAL): {{desconto}} e {{validade_voucher}} dos modelos TR35/TR36
        corpo.update(desconto_pct=of["pct"], validade_meses=of["validade_meses"])
    pz = _cfg_int(con, "pesquisa.prazo_resposta_dias", 0)
    if pz > 0:                                         # {{prazo_resposta}} (opcional): "até 15/12"
        corpo["prazo_resposta"] = "até " + (datetime.now(FUSO) + timedelta(days=pz)).strftime("%d/%m")
    try:
        r = wp.h.post(ROTA_CONVITE, json=corpo)
    except Exception as e:  # noqa: BLE001
        return "erro", type(e).__name__
    try:
        d = r.json() if callable(getattr(r, "json", None)) else {}
    except Exception:  # noqa: BLE001
        d = {}
    d = d if isinstance(d, dict) else {}
    cod = str(d.get("code") or d.get("codigo") or "")
    if r.status_code == 404 and cod in ("rest_no_route", ""):
        return "sem_rota", "O site ainda não manda o convite da pesquisa"
    if r.status_code < 400 and d.get("enviado"):
        return "enviado", ""
    if cod == "camp_sender_sem_template":
        return "sem_template", (f"O modelo {TEMPLATE_LEMBRETE} (Pesquisa de visita — lembrete) não tem ID no Sender" if lembrete
                                else f"O modelo {TEMPLATE} (Pesquisa de visita — convite) não tem ID no Sender")
    if cod == "camp_sender_sem_chave":
        return "sem_chave", "O site está sem a chave do Sender"
    if cod == "camp_pesquisa_sem_email":
        return "sem_email", "Ingresso sem e-mail"
    if cod in ("camp_pesquisa_nao_entrou", "camp_pesquisa_situacao"):
        return "nao_entrou", "O site não confirma a entrada deste ingresso"
    return "erro", f"O site respondeu {r.status_code}" + (f" ({cod})" if cod else "")


def _mandar_lote(con, wp, alvos: list, agora: datetime, of: dict, retro: bool, out: dict) -> None:
    for e in alvos:
        tok = secrets.token_urlsafe(16)
        sit, det = _post_convite(con, wp, e["ingresso"], e["pessoa"], link(con, e["sessao"], tok), False, of)
        if sit in ("sem_template", "sem_chave", "sem_rota", "erro"):
            out["parou"] = sit
            _estado_set(con, "ultimo_problema", f"{sit}|{det}|{_fmt(agora)}")
            return
        con.execute("INSERT OR IGNORE INTO pesquisa_convite (token, ingresso_site_id, pessoa_n, sessao, entrada_em, base, enviado_em, situacao, erro, retroativo) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (tok, e["ingresso"], e["pessoa"], e["sessao"], e["entrada_em"], e["base"], _fmt(agora) if sit == "enviado" else None,
                     "enviado" if sit == "enviado" else ("sem_email" if sit == "sem_email" else "erro"), det or None, 1 if retro else 0))
        con.commit()
        out["enviados" if sit == "enviado" else "sem_email"] += 1


def enviar_convites(con=None, wp=None, agora: datetime | None = None, limite: int = POR_RODADA) -> dict:
    """Uma volta de convites e lembretes. Convites novos só com `pesquisa.envio_ativo` = 1; a fila de "Enviar para visitas anteriores"
    (pedida à mão) e os lembretes dela andam mesmo com o envio desligado. Nunca levanta. Para tudo quando falta o modelo, a chave ou a
    rota (a tela diz); erro passageiro: tenta na próxima volta."""
    fechar = con is None
    con = con or connect()
    out = {"enviados": 0, "lembretes": 0, "sem_email": 0, "retroativos": 0, "parou": "", "desligado": False}
    try:
        ativo = _cfg(con, "pesquisa.envio_ativo", "0") == "1"
        retro = _estado(con, "retro_pendente") == "1"
        out["desligado"] = not ativo
        tem_retro_enviado = con.execute("SELECT 1 FROM pesquisa_convite WHERE retroativo=1 AND situacao='enviado' AND respondido_em IS NULL AND lembrete_em IS NULL LIMIT 1").fetchone()
        if not ativo and not retro and not tem_retro_enviado:
            return out
        wp = wp or _wp()
        agora = agora or _agora()
        of = oferta(con)
        if retro:
            alvos = elegiveis(con, agora, retroativo=True)
            antes = out["enviados"]
            _mandar_lote(con, wp, alvos[:limite], agora, of, True, out)
            out["retroativos"] = out["enviados"] - antes
            if not out["parou"] and len(alvos) <= limite:
                _estado_set(con, "retro_pendente", "")          # fila acabou
                _estado_set(con, "retro_fim", _fmt(agora))
            con.commit()
        if ativo and not out["parou"]:
            _mandar_lote(con, wp, elegiveis(con, agora)[:limite], agora, of, False, out)
        if not out["parou"]:
            for l in lembretes(con, agora, so_retroativos=not ativo)[:limite]:
                sit, det = _post_convite(con, wp, l["ingresso"], l["pessoa"], link(con, l["sessao"], l["token"]), True, of)
                if sit != "enviado":
                    if sit in ("sem_template", "sem_chave", "sem_rota", "erro"):
                        out["parou"] = sit
                        _estado_set(con, "ultimo_problema", f"{sit}|{det}|{_fmt(agora)}")
                        break
                    con.execute("UPDATE pesquisa_convite SET lembrete_em=?, erro=? WHERE token=?", (_fmt(agora), det, l["token"]))   # não tenta de novo
                    continue
                con.execute("UPDATE pesquisa_convite SET lembrete_em=? WHERE token=?", (_fmt(agora), l["token"]))
                con.commit()
                out["lembretes"] += 1
        if not out["parou"]:
            _estado_set(con, "ultimo_problema", "")
        con.commit()
    except Exception as e:  # noqa: BLE001
        out["parou"] = "erro"
        registrar(logging.WARNING, "pesquisa_convites", "Convites da pesquisa com problema", erro=type(e).__name__)
    finally:
        if fechar:
            con.close()
    if out["enviados"] or out["lembretes"]:
        registrar(logging.INFO, "pesquisa_convites", "Convites da pesquisa enviados", enviados=out["enviados"], lembretes=out["lembretes"], retroativos=out["retroativos"])
    return out


def retroativo_previa(con, agora: datetime | None = None) -> dict:
    """Simulação de "Enviar para visitas anteriores": por sessão, data, quantos e os e-mails mascarados. Nada sai."""
    sess: dict = {}
    for e in elegiveis(con, agora, retroativo=True):
        x = sess.setdefault(e["sessao"], {"sessao": e["sessao"], "data": e["data"], "hora": e["hora"], "n": 0, "emails": []})
        x["n"] += 1
        x["emails"].append(_mascara(e["email"]))
    lista = sorted(sess.values(), key=lambda x: (x["data"], x["hora"]), reverse=True)
    return {"dias": max(1, min(366, _cfg_int(con, "pesquisa.retroativo_dias", 30))), "sessoes": lista, "total": sum(x["n"] for x in lista),
            "pendente": _estado(con, "retro_pendente") == "1", "ja_enviados": con.execute("SELECT COUNT(*) FROM pesquisa_convite WHERE retroativo=1").fetchone()[0],
            "oferta": oferta(con)}   # CAMP-MELHORIAS-9: a simulação (POST) também diz a oferta; sem ela a tela dizia "sem campanha"


def enviar_retroativo_fundo() -> None:
    """Fila de "Enviar para visitas anteriores" em segundo plano: lotes pequenos; cada escrita no site passa pelo portão (uma por vez,
    com pausa). Para quando a fila acaba ou o site recusa (a próxima volta do coletor continua). Nunca levanta."""
    for _ in range(50):
        con = connect()
        try:
            if _estado(con, "retro_pendente") != "1":
                return
            r = enviar_convites(con, limite=10)
            if r.get("parou") or not r.get("retroativos"):
                return
        finally:
            con.close()


def rodada(force: bool = False) -> dict:
    """A volta automática (pesquisa.coleta_min; 0 desliga): busca as respostas e, se ligado, manda os convites. Nunca levanta."""
    con = connect()
    try:
        m = _cfg_int(con, "pesquisa.coleta_min", 15)
        if not force:
            if m <= 0:
                return {"desligado": True}
            ult = _estado(con, "ultima_rodada")
            if ult and _agora() - (_dt(ult) or datetime.min) < timedelta(minutes=m) - timedelta(seconds=30):
                return {"cedo": True}
        _estado_set(con, "ultima_rodada", _fmt(_agora()))
        con.commit()
        if not _tem_site(con):
            return {"sem_site": True}
        out = {"coleta": coletar(con), "convites": enviar_convites(con)}
        try:                                  # CAMP-PESQUISA-ACERVO: convites a quem baixou (desligado por padrão; nunca levanta)
            from . import pesquisa_acervo
            out["acervo"] = pesquisa_acervo.enviar_convites(con)
        except Exception as e:  # noqa: BLE001
            registrar(logging.WARNING, "pesquisa_rodada", "Convites da pesquisa do acervo com problema", erro=type(e).__name__)
        return out
    except Exception as e:  # noqa: BLE001
        registrar(logging.WARNING, "pesquisa_rodada", "Rodada da pesquisa com problema", erro=type(e).__name__)
        return {"erro": type(e).__name__}
    finally:
        con.close()


# ---------------------------------------------------------------- indicadores
def _pct(a: int, b: int) -> float | None:
    """Percentual sobre a base; None só sem base (0). Com poucas respostas o número aparece, com o aviso na tela."""
    return round(100.0 * a / b, 1) if b > 0 else None


def _media(vs: list) -> float | None:
    return round(sum(vs) / len(vs), 2) if vs else None


def _nps_valor(q3: list, minimo: int = 1) -> float | None:
    if len(q3) < max(1, minimo):
        return None
    return round(100.0 * (sum(1 for x in q3 if x >= 9) - sum(1 for x in q3 if x <= 6)) / len(q3), 1)


SO_VISITA = "COALESCE(tipo,'visita')='visita'"


def _respostas(con, de: str, ate: str, sessao: str = "") -> list[dict]:
    """Respostas válidas do período (datas São Paulo, inclusivas), normalizadas."""
    ini = datetime.fromisoformat(de + "T00:00:00").replace(tzinfo=FUSO).astimezone(timezone.utc).replace(tzinfo=None)
    fim = datetime.fromisoformat(ate + "T00:00:00").replace(tzinfo=FUSO).astimezone(timezone.utc).replace(tzinfo=None) + timedelta(days=1)
    q = f"SELECT * FROM pesquisa_resposta WHERE teste=0 AND duplicada=0 AND respondida_em >= ? AND respondida_em < ? AND {SO_VISITA}"
    args: list = [_fmt(ini), _fmt(fim)]
    if sessao:
        q += " AND sessao=?"
        args.append(sessao)
    mapa = _mapa_editado(con)
    out = []
    for r in con.execute(q + " ORDER BY respondida_em", args):
        v, _ = normalizar(json.loads(r["campos"] or "[]"), mapa)
        local = (_dt(r["respondida_em"]) or _agora()).replace(tzinfo=timezone.utc).astimezone(FUSO)
        out.append({"id": r["id"], "dia": local.date(), "quando": local.strftime("%d/%m/%Y %H:%M"), "sessao": r["sessao"] or "",
                    "convite": r["convite"] or "", "temas": json.loads(r["temas"] or "[]"), "v": v})
    return out


def _contagem(rs: list, ch: str) -> dict:
    """Distribuição de uma pergunta de escolha (única ou múltipla), na ordem do formulário; 'Outras' junta textos fora da lista."""
    p = PERGUNTAS[ch]
    ordem = [o for o in p["opcoes"]]
    cont = {o: 0 for o in ordem}
    outros = 0
    n = 0
    for r in rs:
        v = r["v"].get(ch)
        if v in (None, "", []):
            continue
        vs = v if isinstance(v, list) else [v]
        if all(_norm(x) in {_norm(s) for s in SEM_RESPOSTA} for x in vs):
            cont_sr = True
        else:
            cont_sr = False
        n += 0 if cont_sr else 1
        for x in vs:
            alvo = next((o for o in ordem if _norm(o) == _norm(x)), None)
            if alvo:
                cont[alvo] += 1
            else:
                outros += 1
    itens = [{"rotulo": o, "n": c, "pct": _pct(c, n)} for o, c in cont.items() if not (_norm(o) in {_norm(s) for s in SEM_RESPOSTA})]
    if outros:
        itens.append({"rotulo": "Outras respostas", "n": outros, "pct": _pct(outros, n)})
    sr = sum(c for o, c in cont.items() if _norm(o) in {_norm(s) for s in SEM_RESPOSTA})
    return {"chave": ch, "titulo": TITULOS.get(ch, p["curto"]), "pergunta": p["rotulo"], "n": n, "multipla": p["forma"] == "multipla",
            "itens": itens, "prefiro_nao": sr}


def _cidade(s: str) -> str:
    s = _txt(s, 80)
    return " ".join(w if w.lower() in ("de", "da", "do", "das", "dos", "e") else w[:1].upper() + w[1:].lower() for w in s.split()) if s else ""


def _uf(s: str) -> str:
    t = _txt(s, 40)
    if t.upper() in UFS:
        return t.upper()
    nomes = {"sao paulo": "SP", "rio de janeiro": "RJ", "minas gerais": "MG", "parana": "PR", "santa catarina": "SC", "rio grande do sul": "RS",
             "bahia": "BA", "distrito federal": "DF", "goias": "GO", "pernambuco": "PE", "ceara": "CE", "espirito santo": "ES"}
    return nomes.get(_norm(t), _cidade(t))


def _top(cont: dict, n: int, base: int) -> list:
    return [{"rotulo": k, "n": v, "pct": _pct(v, base)} for k, v in sorted(cont.items(), key=lambda kv: (-kv[1], kv[0]))[:n]]


def calcular(rs: list, convites: int | None = None, respondidos: int | None = None) -> dict:
    """Todos os indicadores de um conjunto de respostas. Os números saem sempre que há base (n ≥ 1); 'poucas' marca n < 5
    para a tela avisar que é só um indício. Perguntas que saíram do formulário (legado) só entram se tiverem resposta."""
    n = len(rs)
    q1 = [r["v"]["q1"] for r in rs if isinstance(r["v"].get("q1"), int)]
    q3 = [r["v"]["q3"] for r in rs if isinstance(r["v"].get("q3"), int)]
    q19 = [r["v"]["q19"] for r in rs if isinstance(r["v"].get("q19"), int)]
    prom, neut, det = sum(1 for x in q3 if x >= 9), sum(1 for x in q3 if 7 <= x <= 8), sum(1 for x in q3 if x <= 6)
    nps = _nps_valor(q3)
    # dificuldade: base = quem respondeu q5 sem ser só "Prefiro não responder"; alguma = qualquer opção diferente de "Não"
    base_d = alguma = 0
    for r in rs:
        v = r["v"].get("q5")
        if not v:
            continue
        vs = v if isinstance(v, list) else [v]
        if all(_norm(x) == "prefiro nao responder" for x in vs):
            continue
        base_d += 1
        if any(_norm(x) not in ("nao", "prefiro nao responder") for x in vs):
            alguma += 1
    dif = _contagem(rs, "q5")
    dif["itens"] = [i for i in dif["itens"] if _norm(i["rotulo"]) != "nao"]
    for i in dif["itens"]:
        i["pct"] = _pct(i["n"], base_d)
    aspectos = []
    for ch in [k for k in PERGUNTAS if k.startswith("q2_")]:
        vs = [r["v"][ch] for r in rs if isinstance(r["v"].get(ch), int)]
        if ch in LEGADO and not vs and not any(r["v"].get(ch) == "na" for r in rs):
            continue
        aspectos.append({"chave": ch, "rotulo": PERGUNTAS[ch]["curto"], "texto": PERGUNTAS[ch]["rotulo"], "n": len(vs), "media": _media(vs),
                         "pct45": _pct(sum(1 for x in vs if x >= 4), len(vs)), "na": sum(1 for r in rs if r["v"].get(ch) == "na")})
    impacto = []
    for ch in [k for k in PERGUNTAS if k.startswith("q18_")]:
        vs = [r["v"][ch] for r in rs if isinstance(r["v"].get(ch), int)]
        if ch in LEGADO and not vs and not any(r["v"].get(ch) == "na" for r in rs):
            continue
        dist = [sum(1 for x in vs if x == k) for k in range(1, 6)]
        impacto.append({"chave": ch, "rotulo": PERGUNTAS[ch]["curto"], "texto": PERGUNTAS[ch]["rotulo"], "n": len(vs), "dist": dist,
                        "dist_pct": [_pct(c, len(vs)) for c in dist], "concorda": _pct(dist[3] + dist[4], len(vs)),
                        "nao_sei": sum(1 for r in rs if r["v"].get(ch) == "na")})
    mun, ufs, pais = {}, {}, {}
    n_geo = 0
    for r in rs:
        m, u, p = _cidade(r["v"].get("q7_municipio", "")), _uf(r["v"].get("q7_estado", "")), _cidade(r["v"].get("q7_pais", ""))
        if not (m or u or p):
            continue
        n_geo += 1
        if m:
            k = f"{m} ({u})" if u and len(u) == 2 else m
            mun[k] = mun.get(k, 0) + 1
        if u:
            ufs[u] = ufs.get(u, 0) + 1
        pais[p or "Brasil"] = pais.get(p or "Brasil", 0) + 1
    canais = {"q13": _contagem(rs, "q13"), "q14": _contagem(rs, "q14")}
    for ch, c in canais.items():
        c["perguntado"] = ch not in LEGADO or c["n"] > 0
    out = {
        "n": n, "insuficiente": n < N_MIN, "poucas": 0 < n < N_MIN,
        "satisfacao": {"n": len(q1), "media": _media(q1), "pct45": _pct(sum(1 for x in q1 if x >= 4), len(q1)), "dist": [sum(1 for x in q1 if x == k) for k in range(1, 6)]},
        "nps": {"n": len(q3), "valor": nps, "promotores": prom, "neutros": neut, "detratores": det,
                "pct_promotores": _pct(prom, len(q3)), "pct_neutros": _pct(neut, len(q3)), "pct_detratores": _pct(det, len(q3))},
        "voltaria": {"n": len(q19), "pct45": _pct(sum(1 for x in q19 if x >= 4), len(q19)), "media": _media(q19),
                     "perguntado": "q19" not in LEGADO or bool(q19)},
        "dificuldade": {"n": base_d, "alguma": alguma, "pct": _pct(alguma, base_d), "tipos": dif["itens"], "prefiro_nao": dif["prefiro_nao"]},
        "aspectos": aspectos, "impacto": impacto,
        "distribuicoes": [_contagem(rs, ch) for ch in DISTRIBUICOES],
        "canais": canais,
        "geografia": {"n": n_geo, "municipios": _top(mun, 10, n_geo), "ufs": _top(ufs, 10, n_geo), "paises": _top(pais, 10, n_geo)},
    }
    if convites is not None:
        out["taxa_resposta"] = {"convites": convites, "respondidos": respondidos or 0, "pct": _pct(respondidos or 0, convites)}
    return out


def _serie(rs: list, de: date, ate: date, n_min: int = N_MIN) -> dict:
    """Pontos com menos de n_min respostas ficam sem valor (linha não liga ponto com 1 resposta)."""
    mensal = (ate - de).days > 120
    grupos: dict = {}
    for r in rs:
        d = r["dia"]
        k = d.strftime("%Y-%m") if mensal else (d - timedelta(days=d.weekday())).isoformat()
        grupos.setdefault(k, []).append(r)
    pontos = []
    cur = de.replace(day=1) if mensal else de - timedelta(days=de.weekday())
    while cur <= ate:
        k = cur.strftime("%Y-%m") if mensal else cur.isoformat()
        g = grupos.get(k, [])
        q1 = [r["v"]["q1"] for r in g if isinstance(r["v"].get("q1"), int)]
        q3 = [r["v"]["q3"] for r in g if isinstance(r["v"].get("q3"), int)]
        pontos.append({"chave": k, "rotulo": (cur.strftime("%m/%Y") if mensal else cur.strftime("%d/%m")), "n": len(g),
                       "satisfacao": _media(q1) if len(q1) >= n_min else None, "nps": _nps_valor(q3, n_min)})
        cur = (cur.replace(day=28) + timedelta(days=4)).replace(day=1) if mensal else cur + timedelta(days=7)
    return {"escala": "mes" if mensal else "semana", "pontos": pontos}


def _taxa(con, de: str, ate: str, sessao: str = "") -> tuple[int, int]:
    """(convites enviados com envio no período, desses, quantos responderam)."""
    ini = datetime.fromisoformat(de + "T00:00:00").replace(tzinfo=FUSO).astimezone(timezone.utc).replace(tzinfo=None)
    fim = datetime.fromisoformat(ate + "T00:00:00").replace(tzinfo=FUSO).astimezone(timezone.utc).replace(tzinfo=None) + timedelta(days=1)
    q = "SELECT COUNT(*), SUM(CASE WHEN respondido_em IS NOT NULL THEN 1 ELSE 0 END) FROM pesquisa_convite WHERE situacao='enviado' AND enviado_em >= ? AND enviado_em < ?"
    args: list = [_fmt(ini), _fmt(fim)]
    if sessao:
        q += " AND sessao=?"
        args.append(sessao)
    r = con.execute(q, args).fetchone()
    return int(r[0] or 0), int(r[1] or 0)


def periodo(preset: str = "", de: str = "", ate: str = "", hoje: date | None = None) -> tuple[date, date]:
    hoje = hoje or datetime.now(FUSO).date()
    if preset == "este_mes":
        return hoje.replace(day=1), hoje
    if preset == "ultimo_mes":
        fim = hoje.replace(day=1) - timedelta(days=1)
        return fim.replace(day=1), fim
    if preset == "trimestre":
        return hoje - timedelta(days=89), hoje
    if preset == "ano":
        return hoje.replace(month=1, day=1), hoje
    try:
        d1, d2 = date.fromisoformat(de), date.fromisoformat(ate)
    except ValueError:
        return hoje - timedelta(days=89), hoje
    if d2 < d1:
        d1, d2 = d2, d1
    return d1, min(d2, d1 + timedelta(days=3660))


def _delta(a, b):
    return None if a is None or b is None else round(a - b, 1)


def n_minimo(con) -> int:
    """Abaixo disto: aviso de poucas respostas, sem comparação e sem ponto na série (config pesquisa_n_min, padrão 5)."""
    return max(1, _cfg_int(con, "pesquisa_n_min", N_MIN))


def deltas(k1: dict, k0: dict, n1: int, n0: int, n_min: int) -> dict:
    """Variação contra o período anterior só quando os dois têm pelo menos n_min respostas."""
    ok = n1 >= n_min and n0 >= n_min
    return {k: (_delta(k1[k], k0.get(k)) if ok else None) for k in k1}


def painel(con, preset: str = "trimestre", de: str = "", ate: str = "", sessao: str = "", comparar: bool = True) -> dict:
    d1, d2 = periodo(preset, de, ate)
    nm = n_minimo(con)
    rs = _respostas(con, d1.isoformat(), d2.isoformat(), sessao)
    cv, rp = _taxa(con, d1.isoformat(), d2.isoformat(), sessao)
    atual = calcular(rs, cv, rp)
    atual["poucas"] = 0 < atual["n"] < nm
    out = {"periodo": {"de": d1.isoformat(), "ate": d2.isoformat(), "preset": preset or "personalizado"}, "sessao": sessao, "atual": atual,
           "serie": _serie(rs, d1, d2, nm), "n_min": nm, "nota_metodo": NOTA_METODO,
           "sessoes": [r[0] for r in con.execute(f"SELECT DISTINCT sessao FROM pesquisa_resposta WHERE sessao IS NOT NULL AND sessao<>'' AND teste=0 AND {SO_VISITA} ORDER BY sessao DESC LIMIT 200")],
           "total_guardadas": con.execute(f"SELECT COUNT(*) FROM pesquisa_resposta WHERE {SO_VISITA}").fetchone()[0],
           "trechos": trechos(rs)}
    if comparar:
        dias = (d2 - d1).days + 1
        p2, p1 = d1 - timedelta(days=1), d1 - timedelta(days=dias)
        ra = _respostas(con, p1.isoformat(), p2.isoformat(), sessao)
        cva, rpa = _taxa(con, p1.isoformat(), p2.isoformat(), sessao)
        ant = calcular(ra, cva, rpa)
        out["anterior"] = {"de": p1.isoformat(), "ate": p2.isoformat(), "n": ant["n"],
                           "kpis": _kpis(ant)}
        out["deltas"] = deltas(_kpis(atual), out["anterior"]["kpis"], atual["n"], ant["n"], nm)
    out["kpis"] = _kpis(atual)
    out["turmas"] = por_resposta(con, preset, de, ate, sessao)["turmas"]   # 30/11/2026: resumo por visita (sessão), sem nome
    return out


def _kpis(a: dict) -> dict:
    return {"n": a["n"], "satisfacao_media": a["satisfacao"]["media"], "satisfacao_pct45": a["satisfacao"]["pct45"], "nps": a["nps"]["valor"],
            "taxa_resposta": (a.get("taxa_resposta") or {}).get("pct"), "voltaria": a["voltaria"]["pct45"], "dificuldade": a["dificuldade"]["pct"]}


# ---------------------------------------------------------------- respostas abertas e trechos sem dado pessoal
_PERMITIDOS = {"residencia joao marino", "joao marino", "sao paulo", "camp", "arquitetura moderna", "arquitetura moderna paulista",
               "rio de janeiro", "belo horizonte", "minas gerais", "amigos da camp", "porto alegre", "santa catarina", "rio grande", "zona sul"}
_RE_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
_RE_FONE = re.compile(r"(?:\(?\+?\d[\d\s().-]{7,}\d)")
_RE_ARROBA = re.compile(r"(?<!\w)@\w{2,}")
_RE_NOME = re.compile(r"\b[A-ZÁÉÍÓÚÂÊÔÃÕÇ][a-záéíóúâêôãõç]+(?:\s+(?:d[aeo]s?\s+)?[A-ZÁÉÍÓÚÂÊÔÃÕÇ][a-záéíóúâêôãõç]+)+")


def limpar_pii(t: str) -> str:
    """Tira e-mail, telefone, @perfil e sequências que parecem nome próprio (duas ou mais palavras com maiúscula)."""
    t = _RE_EMAIL.sub("[e-mail]", str(t or ""))
    t = _RE_FONE.sub("[telefone]", t)
    t = _RE_ARROBA.sub("[perfil]", t)
    return _RE_NOME.sub(lambda m: m.group(0) if _norm(m.group(0)) in _PERMITIDOS else "[nome]", t)


def _cat_nps(v) -> str:
    return "" if not isinstance(v, int) else ("promotor" if v >= 9 else ("neutro" if v >= 7 else "detrator"))


def trechos(rs: list, n: int = 6) -> list:
    """Trechos para o relatório (q4 e q20), sem dado pessoal, os mais completos primeiro."""
    cands = []
    for r in rs:
        for ch in ("q4", "q20"):
            t = r["v"].get(ch) or ""
            if len(t) >= 20:
                cands.append({"campo": ABERTAS[ch], "texto": limpar_pii(t)[:400], "nota": _cat_nps(r["v"].get("q3"))})
    cands.sort(key=lambda c: -min(len(c["texto"]), 240))
    vistos, out = set(), []
    for c in cands:
        if c["texto"] not in vistos:
            vistos.add(c["texto"])
            out.append(c)
        if len(out) >= n:
            break
    return out


def abertas(con, preset="trimestre", de="", ate="", sessao="", q="", nota="", tema="") -> dict:
    d1, d2 = periodo(preset, de, ate)
    out = []
    temas = set()
    cache: dict = {}
    for r in _respostas(con, d1.isoformat(), d2.isoformat(), sessao):
        txts = {ch: r["v"][ch] for ch in ABERTAS if r["v"].get(ch)}
        temas |= set(r["temas"])
        if not txts:
            continue
        cat = _cat_nps(r["v"].get("q3"))
        if nota and cat != nota:
            continue
        if tema and tema not in r["temas"]:
            continue
        if q and _norm(q) not in _norm(" ".join(txts.values())):
            continue
        vz = visita_da_sessao(con, r["sessao"], cache)
        out.append({"id": r["id"], "quando": r["quando"], "sessao": r["sessao"], "visita": vz["visita"], "data_visita": vz["data"], "hora_visita": vz["hora"],
                    "nps": r["v"].get("q3"), "nota": cat, "satisfacao": r["v"].get("q1"),
                    "textos": [{"campo": ABERTAS[ch], "chave": ch, "texto": t} for ch, t in txts.items()], "temas": r["temas"]})
    out.reverse()
    return {"itens": out[:500], "total": len(out), "temas": sorted(temas)}


VISITA_PADRAO = "Residência João Marino"
_RE_SESSAO = re.compile(r"^([A-Za-z]+)-(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})$")


def visita_da_sessao(con, sessao: str, cache: dict | None = None) -> dict:
    """De "JM-AAAAMMDD-HHMM" (campo escondido) para {visita, data (dd/mm/aaaa), hora (HH:MM)}. O nome vem dos próprios
    ingressos da turma no painel (coluna `visita`); sem ingresso, o nome padrão da casa. Nunca devolve dado de pessoa."""
    if cache is not None and sessao in cache:
        return cache[sessao]
    m = _RE_SESSAO.match(sessao or "")
    if not m:
        out = {"visita": "", "data": "", "hora": "", "data_iso": ""}
    else:
        casa, aa, mm, dd, hh, mi = m.groups()
        iso, hora = f"{aa}-{mm}-{dd}", f"{hh}:{mi}"
        nome = ""
        try:
            r = con.execute("SELECT visita FROM ingresso WHERE data=? AND hora=? AND COALESCE(casa,?)=? AND COALESCE(visita,'')<>'' "
                            "ORDER BY site_id LIMIT 1", (iso, hora, casa, casa)).fetchone()
            nome = (r[0] if r else "") or ""
        except Exception:  # base sem a tabela de ingressos
            nome = ""
        out = {"visita": nome or (VISITA_PADRAO if casa == CASA else casa), "data": f"{dd}/{mm}/{aa}", "hora": hora, "data_iso": iso}
    if cache is not None:
        cache[sessao] = out
    return out


def _media_bruta(vs: list) -> float | None:
    vs = [v for v in vs if isinstance(v, (int, float)) and not isinstance(v, bool)]
    return round(sum(vs) / len(vs), 2) if vs else None


def por_resposta(con, preset="trimestre", de="", ate="", sessao="") -> dict:
    """Rafael, 30/11/2026: "mostra a visita e a data sem nome". Uma linha por resposta (com ou sem comentário): quando chegou,
    visita, data e hora da turma, notas e comentários. Sem nome, e-mail, telefone, código de ingresso ou token do convite.
    Mais o resumo por turma (sessão), com aviso de poucas respostas."""
    d1, d2 = periodo(preset, de, ate)
    cache: dict = {}
    itens, grupos = [], {}
    for r in _respostas(con, d1.isoformat(), d2.isoformat(), sessao):
        vz = visita_da_sessao(con, r["sessao"], cache)
        v = r["v"]
        rec = v.get("q2_recepcao")
        rec = rec if isinstance(rec, int) else None
        itens.append({"id": r["id"], "quando": r["quando"], "sessao": r["sessao"], "visita": vz["visita"], "data_visita": vz["data"],
                      "hora_visita": vz["hora"], "satisfacao": v.get("q1") if isinstance(v.get("q1"), int) else None,
                      "nps": v.get("q3") if isinstance(v.get("q3"), int) else None, "nota": _cat_nps(v.get("q3")), "recepcao": rec,
                      "textos": [{"campo": ABERTAS[ch], "chave": ch, "texto": v[ch]} for ch in ABERTAS if v.get(ch)]})
        g = grupos.setdefault(r["sessao"] or "", {"sessao": r["sessao"] or "", "visita": vz["visita"], "data_visita": vz["data"],
                                                   "hora_visita": vz["hora"], "data_iso": vz["data_iso"], "sat": [], "nps": [], "rec": []})
        g["sat"].append(v.get("q1"))
        g["nps"].append(v.get("q3"))
        g["rec"].append(rec)
    turmas = []
    for g in grupos.values():
        ns = [x for x in g["nps"] if isinstance(x, int)]
        nps = round(100.0 * (sum(1 for x in ns if x >= 9) - sum(1 for x in ns if x <= 6)) / len(ns)) if ns else None
        turmas.append({"sessao": g["sessao"], "visita": g["visita"], "data_visita": g["data_visita"], "hora_visita": g["hora_visita"],
                       "n": len(g["sat"]), "poucas": len(g["sat"]) < N_MIN, "satisfacao": _media_bruta(g["sat"]), "nps": nps,
                       "recepcao": _media_bruta(g["rec"]), "_o": (g["data_iso"], g["hora_visita"])})
    turmas.sort(key=lambda t: t.pop("_o"), reverse=True)
    itens.reverse()
    return {"itens": itens[:500], "total": len(itens), "turmas": turmas, "n_min": N_MIN}


# ---------------------------------------------------------------- telas e rotas (só admin e master)
def _situacao(con) -> dict:
    prob = _estado(con, "ultimo_problema")
    sit, det, quando = (prob.split("|") + ["", "", ""])[:3] if prob else ("", "", "")
    return {"ultima_busca": _estado(con, "ultima_busca"), "ultimo_erro": _estado(con, "ultimo_erro"), "sem_rota": _estado(con, "sem_rota") == "1",
            "envio_ativo": _cfg(con, "pesquisa.envio_ativo", "0") == "1", "problema": sit, "problema_texto": det, "problema_em": quando,
            "convites": con.execute("SELECT COUNT(*) FROM pesquisa_convite WHERE situacao='enviado'").fetchone()[0],
            "respostas": con.execute(f"SELECT COUNT(*) FROM pesquisa_resposta WHERE {SO_VISITA}").fetchone()[0], "versao_site": VERSAO_SITE, "template": TEMPLATE, "template_lembrete": TEMPLATE_LEMBRETE}


@router.get("")
def ver_painel(preset: str = "trimestre", de: str = "", ate: str = "", sessao: str = "", comparar: int = 1, u: dict = Depends(auth.exige("admin"))) -> dict:
    con = connect()
    try:
        out = painel(con, preset, de, ate, sessao, bool(comparar))
        out["situacao"] = _situacao(con)
        return out
    finally:
        con.close()


@router.get("/por-resposta")
def ver_por_resposta(preset: str = "trimestre", de: str = "", ate: str = "", sessao: str = "", u: dict = Depends(auth.exige("admin"))) -> dict:
    con = connect()
    try:
        return por_resposta(con, preset, de, ate, sessao)
    finally:
        con.close()


@router.get("/por-resposta.csv")
def por_resposta_csv(preset: str = "trimestre", de: str = "", ate: str = "", sessao: str = "", u: dict = Depends(auth.exige("admin"))):
    """A tabela "Por resposta" em CSV: sem nome, e-mail, telefone, código de ingresso ou token do convite."""
    con = connect()
    try:
        d1, d2 = periodo(preset, de, ate)
        d = por_resposta(con, preset, de, ate, sessao)
    finally:
        con.close()
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["recebida_em", "visita", "data_visita", "hora_visita", "satisfacao", "recomendacao", "recepcao", "comentarios"])
    for r in d["itens"]:
        w.writerow([r["quando"], r["visita"], r["data_visita"], r["hora_visita"], r["satisfacao"] if r["satisfacao"] is not None else "",
                    r["nps"] if r["nps"] is not None else "", r["recepcao"] if r["recepcao"] is not None else "",
                    " | ".join(f"{t['campo']}: {t['texto']}" for t in r["textos"])])
    return Response("\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="pesquisa-por-resposta-{d1}-{d2}.csv"'})


@router.get("/abertas")
def ver_abertas(preset: str = "trimestre", de: str = "", ate: str = "", sessao: str = "", q: str = "", nota: str = "", tema: str = "",
                u: dict = Depends(auth.exige("admin"))) -> dict:
    con = connect()
    try:
        return abertas(con, preset, de, ate, sessao, q, nota if nota in ("promotor", "neutro", "detrator") else "", tema)
    finally:
        con.close()


# ---------------------------------------------------------------- "Ver quem respondeu" (só admin e master, com registro)
NOTA_IDENTIDADE = "Use para retornar ao visitante; as respostas são tratadas de forma agregada nos relatórios."
SEM_CONVITE = "Resposta sem convite: não identificada"


def _primeiro_nome(nome) -> str:
    return (_txt(nome, 80).split(" ") or [""])[0]


def _identidade_visita(con, convite: str) -> dict:
    """Convite → ingresso (comprador) e, se o convite foi de uma pessoa do ingresso, também ela. Só aqui dentro; nunca no log."""
    c = con.execute("SELECT ingresso_site_id, pessoa_n, sessao FROM pesquisa_convite WHERE token=?", (convite,)).fetchone()
    if not c:
        return {"identificada": False, "resultado": "convite_desconhecido", "motivo": "Convite não encontrado no painel: não identificada"}
    i = con.execute("SELECT * FROM ingresso WHERE site_id=?", (c["ingresso_site_id"],)).fetchone()
    vz = visita_da_sessao(con, c["sessao"] or "")
    out = {"identificada": True, "resultado": "identificada", "sessao": c["sessao"] or "", "visita": vz.get("visita", ""),
           "data_visita": vz.get("data", ""), "hora_visita": vz.get("hora", "")}
    if not i:
        return {**out, "identificada": False, "resultado": "convite_desconhecido", "motivo": "Ingresso não está mais no painel: não identificada"}
    if "anonimizado" in i.keys() and i["anonimizado"]:
        return {**out, "identificada": False, "resultado": "apagado", "motivo": "Dados apagados a pedido (LGPD): não identificada"}
    out.update(nome=_primeiro_nome(i["nome"]), email=(i["email"] or "").strip(), telefone=(i["telefone"] or "").strip() if "telefone" in i.keys() else "",
               ingresso=(i["codigo"] or "") if "codigo" in i.keys() else "", quem="comprador do ingresso")
    if c["pessoa_n"]:
        try:
            p = con.execute("SELECT nome, email, anonimizado FROM ingresso_pessoa WHERE site_id=? AND n=?", (c["ingresso_site_id"], c["pessoa_n"])).fetchone()
        except Exception:  # noqa: BLE001  (banco sem ingresso por pessoa)
            p = None
        if p and not p["anonimizado"]:
            out["pessoa"] = {"nome": _primeiro_nome(p["nome"]), "email": (p["email"] or "").strip(), "n": c["pessoa_n"]}
    return out


def _identidade_acervo(con, convite: str) -> dict:
    """Convite do acervo → o download (uso_download) da pessoa."""
    try:
        c = con.execute("SELECT uso_id, material, baixado_em FROM pesquisa_acervo_convite WHERE token=?", (convite,)).fetchone()
    except Exception:  # noqa: BLE001  (banco sem a migração 273)
        c = None
    if not c:
        return {"identificada": False, "resultado": "convite_desconhecido", "motivo": "Convite não encontrado no painel: não identificada"}
    u = con.execute("SELECT * FROM uso_download WHERE id=?", (c["uso_id"],)).fetchone()
    out = {"identificada": True, "resultado": "identificada", "material": c["material"] or "", "baixado_em": c["baixado_em"] or ""}
    if not u:
        return {**out, "identificada": False, "resultado": "convite_desconhecido", "motivo": "Download não está mais no painel: não identificada"}
    if u["anonimizada"] or not (u["email"] or "").strip():
        return {**out, "identificada": False, "resultado": "apagado", "motivo": "Dados apagados a pedido (LGPD): não identificada"}
    out.update(nome=_primeiro_nome(u["nome"]), email=(u["email"] or "").strip(), telefone=(u["telefone"] or "").strip(),
               instituicao=_txt(u["instituicao"], 120), quem="quem baixou o material")
    return out


def identidade(con, rid: int, u: dict) -> dict:
    """Rafael, 30/11/2026: saber quem deu a nota baixa. Só admin/master (a rota exige). Cada consulta vai para
    pesquisa_identidade_acesso (quem, quando, qual resposta, resultado), sem o dado revelado. Resposta sem convite (cartaz/QR):
    "Resposta sem convite: não identificada"."""
    r = con.execute("SELECT id, convite, COALESCE(tipo,'visita') AS tipo FROM pesquisa_resposta WHERE id=?", (rid,)).fetchone()
    if not r:
        raise HTTPException(404, "Resposta não encontrada")
    tok = (r["convite"] or "").strip()
    if not tok:
        out = {"identificada": False, "resultado": "sem_convite", "motivo": SEM_CONVITE}
    else:
        out = _identidade_acervo(con, tok) if r["tipo"] == "acervo" else _identidade_visita(con, tok)
    con.execute("INSERT INTO pesquisa_identidade_acesso (resposta_id, tipo, usuario_id, usuario, resultado) VALUES (?,?,?,?,?)",
                (rid, r["tipo"], u.get("id"), _txt(u.get("nome") or u.get("email"), 120), out["resultado"]))
    con.commit()
    return {**out, "resposta": rid, "tipo": r["tipo"], "nota": NOTA_IDENTIDADE}


def acessos_identidade(con, limite: int = 200) -> list:
    """Registro das consultas (sem nome, e-mail nem telefone de quem respondeu)."""
    try:
        rs = list(con.execute("SELECT a.em, a.usuario, a.resposta_id, a.tipo, a.resultado, r.respondida_em, r.sessao FROM pesquisa_identidade_acesso a "
                              "LEFT JOIN pesquisa_resposta r ON r.id=a.resposta_id ORDER BY a.id DESC LIMIT ?", (limite,)))
    except Exception:  # noqa: BLE001  (banco sem a migração 276)
        return []
    out, cache = [], {}
    for x in rs:
        quando = (_dt(x["em"]) or _agora()).replace(tzinfo=timezone.utc).astimezone(FUSO).strftime("%d/%m/%Y %H:%M")
        resp = (_dt(x["respondida_em"]).replace(tzinfo=timezone.utc).astimezone(FUSO).strftime("%d/%m/%Y %H:%M") if _dt(x["respondida_em"]) else "")
        vz = visita_da_sessao(con, x["sessao"], cache) if x["tipo"] != "acervo" and x["sessao"] else {}
        out.append({"em": quando, "usuario": x["usuario"] or "", "resposta": x["resposta_id"], "tipo": x["tipo"], "resultado": x["resultado"],
                    "respondida_em": resp, "visita": f"{vz['visita']} · {vz['data']} {vz['hora']}".strip() if vz else ""})
    return out


@router.post("/respostas/{rid}/identidade")
def ver_identidade(rid: int, u: dict = Depends(auth.exige("admin"))):
    con = connect()
    try:
        corpo = identidade(con, rid, u)
    finally:
        con.close()
    return Response(json.dumps(corpo, ensure_ascii=False), media_type="application/json", headers={"Cache-Control": "no-store"})


@router.get("/identidade/acessos")
def ver_acessos_identidade(u: dict = Depends(auth.exige("admin"))) -> dict:
    con = connect()
    try:
        return {"itens": acessos_identidade(con), "nota": NOTA_IDENTIDADE}
    finally:
        con.close()


class Temas(BaseModel):
    temas: list[str] = []


@router.put("/respostas/{rid}/temas")
def salvar_temas(rid: int, corpo: Temas, u: dict = Depends(auth.exige("admin"))) -> dict:
    ts = []
    for t in corpo.temas[:8]:
        t = _txt(t, 40)
        if t and t.lower() not in [x.lower() for x in ts]:
            ts.append(t)
    con = connect()
    try:
        n = con.execute("UPDATE pesquisa_resposta SET temas=? WHERE id=?", (json.dumps(ts, ensure_ascii=False), rid)).rowcount
        if not n:
            raise HTTPException(404, "Resposta não encontrada")
        con.commit()
        return {"ok": True, "temas": ts}
    finally:
        con.close()


class Teste(BaseModel):
    teste: bool = True


@router.put("/respostas/{rid}/teste")
def marcar_teste(rid: int, corpo: Teste, u: dict = Depends(auth.exige("admin"))) -> dict:
    con = connect()
    try:
        if not con.execute("UPDATE pesquisa_resposta SET teste=? WHERE id=?", (1 if corpo.teste else 0, rid)).rowcount:
            raise HTTPException(404, "Resposta não encontrada")
        con.commit()
        return {"ok": True}
    finally:
        con.close()


@router.get("/mapa")
def ver_mapa(u: dict = Depends(auth.exige("admin"))) -> dict:
    """Correspondência (padrão + editada) e os campos que chegaram sem correspondência."""
    con = connect()
    try:
        ed = _mapa_editado(con)
        sobra: dict = {}
        for r in con.execute(f"SELECT campos FROM pesquisa_resposta WHERE {SO_VISITA} ORDER BY id DESC LIMIT 500"):
            _, s = normalizar(json.loads(r[0] or "[]"), ed)
            for x in s:
                k = x["key"] + "|" + x["rotulo"]
                if k not in sobra:
                    sobra[k] = dict(x, vezes=0)
                sobra[k]["vezes"] += 1
        return {"perguntas": [{"chave": k, "rotulo": p["rotulo"], "forma": p["forma"]} for k, p in PERGUNTAS.items() if p["forma"] not in ("escondido", "email")],
                "editado": [{"origem": r[0], "chave": r[1], "por": r[2], "em": r[3]} for r in con.execute("SELECT origem, chave, por, em FROM pesquisa_mapa ORDER BY origem")],
                "sem_correspondencia": sorted(sobra.values(), key=lambda x: -x["vezes"]), "formulario": {k: MAPA_PADRAO.get(k) for k in ("form_id", "edit_url", "public_url", "status")}}
    finally:
        con.close()


class MapaItem(BaseModel):
    key: str = ""
    rotulo: str = ""
    linha: bool = False
    chave: str


@router.put("/mapa")
def salvar_mapa(corpo: MapaItem, u: dict = Depends(auth.exige("admin"))) -> dict:
    if corpo.chave != "-" and corpo.chave not in PERGUNTAS:
        raise HTTPException(400, "Chave desconhecida")
    if corpo.key:
        origem = "key:" + _txt(corpo.key, 80)
    elif corpo.rotulo:
        origem = ("linha:" if corpo.linha else "rotulo:") + _norm(corpo.rotulo)
    else:
        raise HTTPException(400, "Informe a chave do Tally ou o texto da pergunta")
    con = connect()
    try:
        con.execute("INSERT OR REPLACE INTO pesquisa_mapa (origem, chave, por, em) VALUES (?,?,?, datetime('now'))", (origem, corpo.chave, "equipe"))
        con.commit()
        return {"ok": True, "origem": origem}
    finally:
        con.close()


CFG_CHAVES = {"envio_ativo": ("pesquisa.envio_ativo", "bool"), "atraso_min": ("pesquisa.atraso_min", "int"), "lembrete_dias": ("pesquisa.lembrete_dias", "int"),
              "janela_dias": ("pesquisa.janela_dias", "int"), "duracao_min": ("pesquisa.duracao_min", "int"), "tally_url": ("pesquisa.tally_url", "url"),
              "retencao_meses": ("pesquisa.retencao_meses", "int"), "aviso_privacidade_url": ("pesquisa.aviso_privacidade_url", "url"), "coleta_min": ("pesquisa.coleta_min", "int"),
              "prazo_resposta_dias": ("pesquisa.prazo_resposta_dias", "int"),
              "retroativo_dias": ("pesquisa.retroativo_dias", "int"),
              "avisos_para": ("pesquisa.avisos_para", "emails"), "resumo_hora": ("pesquisa.resumo_hora", "int"), "alertas": ("pesquisa.alertas", "bool"),
              "alerta_nps_max": ("pesquisa.alerta_nps_max", "int"), "alerta_satisf_max": ("pesquisa.alerta_satisf_max", "int"),
              "resumo_sem_respostas": ("pesquisa.resumo_sem_respostas", "bool"),
              "avisos_visita": ("pesquisa.avisos_visita", "bool"), "avisos_acervo": ("pesquisa.avisos_acervo", "bool")}


def _cfg_tudo(con) -> dict:
    out = {}
    for k, (ch, t) in CFG_CHAVES.items():
        v = _cfg(con, ch, "")
        out[k] = (v == "1") if t == "bool" else (int(v) if t == "int" and v.strip().lstrip("-").isdigit() else v)
    return out


@router.get("/config")
def ver_config(u: dict = Depends(auth.exige("admin"))) -> dict:
    con = connect()
    try:
        out = {"config": _cfg_tudo(con), "situacao": _situacao(con), "avisos": _avisos_situacao(con), "site": None}
        if _tem_site(con):
            try:
                r = _wp().h.get(ROTA_CONFIG)
                if r.status_code == 404:
                    out["site"] = {"sem_rota": True}
                elif r.status_code < 400:
                    d = r.json()
                    out["site"] = {"segredo_configurado": bool(d.get("segredo_configurado")), "webhook_url": str(d.get("webhook_url") or ""),
                                   "template_configurado": bool(d.get("template_configurado")), "lembrete_configurado": bool(d.get("lembrete_configurado"))}
            except Exception as e:  # noqa: BLE001
                out["site"] = {"erro": type(e).__name__}
        return out
    finally:
        con.close()


class Config(BaseModel):
    envio_ativo: bool | None = None
    atraso_min: int | None = None
    lembrete_dias: int | None = None
    janela_dias: int | None = None
    duracao_min: int | None = None
    tally_url: str | None = None
    retencao_meses: int | None = None
    aviso_privacidade_url: str | None = None
    coleta_min: int | None = None
    prazo_resposta_dias: int | None = None
    retroativo_dias: int | None = None
    avisos_para: str | None = None
    resumo_hora: int | None = None
    alertas: bool | None = None
    alerta_nps_max: int | None = None
    alerta_satisf_max: int | None = None
    resumo_sem_respostas: bool | None = None
    avisos_visita: bool | None = None
    avisos_acervo: bool | None = None
    segredo: str | None = None          # vai direto ao site; o painel não guarda nem registra


LIMITES = {"atraso_min": (0, 7 * 24 * 60), "lembrete_dias": (0, 30), "janela_dias": (1, 60), "duracao_min": (0, 600), "retencao_meses": (1, 120), "coleta_min": (0, 1440), "prazo_resposta_dias": (0, 60), "retroativo_dias": (1, 366),
           "resumo_hora": (0, 23), "alerta_nps_max": (0, 10), "alerta_satisf_max": (1, 5)}


@router.put("/config")
def salvar_config(corpo: Config, u: dict = Depends(auth.exige("admin"))) -> dict:
    d = corpo.model_dump(exclude_none=True)
    segredo = d.pop("segredo", None)
    con = connect()
    try:
        for k, v in d.items():
            ch, t = CFG_CHAVES[k]
            if t == "int":
                lo, hi = LIMITES[k]
                if not lo <= int(v) <= hi:
                    raise HTTPException(400, f"{k}: use um número de {lo} a {hi}")
                v = str(int(v))
            elif t == "bool":
                v = "1" if v else "0"
            elif t == "emails":
                from . import email_envio
                lista = [e for e in RE_DESTINO.split(str(v)) if e]
                ruins = [e for e in lista if not email_envio.ENDERECO.match(e)]
                if ruins:
                    raise HTTPException(400, f"Quem recebe os avisos: endereço inválido ({ruins[0][:60]})")
                v = ", ".join(dict.fromkeys(lista))
            else:
                v = str(v).strip()
                p = urlsplit(v)
                if v and (p.scheme != "https" or not p.netloc or "@" in v):
                    raise HTTPException(400, f"{k}: use um endereço https")
            con.execute("UPDATE configuracao SET valor=? WHERE chave=?", (v, ch))
        con.commit()
        site = None
        if segredo is not None:
            s = segredo.strip()
            r = _wp().h.post(ROTA_CONFIG, json={"apagar_segredo": 1} if not s else {"segredo": s})
            if r.status_code == 404:
                raise HTTPException(409, f"O site ainda não recebe a pesquisa: avise quem cuida do site (plugin da CAMP {VERSAO_SITE} ou mais novo). Nada foi gravado no site.")
            if r.status_code >= 400:
                try:
                    msg = str(r.json().get("message") or "")
                except Exception:  # noqa: BLE001
                    msg = ""
                raise HTTPException(400, msg or f"O site respondeu {r.status_code}")
            site = {"segredo_configurado": bool(r.json().get("segredo_configurado"))}
        registrar(logging.INFO, "pesquisa_config", "Configuração da pesquisa alterada", campos=",".join(sorted(d)) + (",segredo" if segredo is not None else ""))
        return {"ok": True, "config": _cfg_tudo(con), "site": site}
    finally:
        con.close()


@router.get("/convites")
def ver_convites(u: dict = Depends(auth.exige("admin"))) -> dict:
    """Quem receberia agora (simulação, nada sai) e os últimos convites. E-mail só mascarado."""
    con = connect()
    try:
        prev = [{"sessao": e["sessao"], "nome": e["nome"], "email": _mascara(e["email"]), "quando": e["quando"], "base": e["base"],
                 "pessoa": e["pessoa"], "ingresso": e["ingresso"]} for e in elegiveis(con)]
        lem = [{"sessao": l["sessao"], "nome": l["nome"], "email": _mascara(l["email"])} for l in lembretes(con)]
        ult = [dict(retroativo=bool(r["retroativo"]), sessao=r["sessao"], enviado_em=r["enviado_em"], lembrete_em=r["lembrete_em"], situacao=r["situacao"], respondido=bool(r["respondido_em"]),
                    base=r["base"], erro=r["erro"] or "") for r in con.execute("SELECT * FROM pesquisa_convite ORDER BY COALESCE(enviado_em, criado_em) DESC LIMIT 100")]
        return {"receberiam": prev, "lembretes": lem, "oferta": oferta(con), "ultimos": ult, "envio_ativo": _cfg(con, "pesquisa.envio_ativo", "0") == "1", "situacao": _situacao(con)}
    finally:
        con.close()


@router.get("/retroativo")
def ver_retroativo(u: dict = Depends(auth.exige("admin"))) -> dict:
    con = connect()
    try:
        out = retroativo_previa(con)
        out["oferta"] = oferta(con)
        return out
    finally:
        con.close()


class Retroativo(BaseModel):
    enviar: bool = False


@router.post("/retroativo")
def pedir_retroativo(corpo: Retroativo, tarefas: BackgroundTasks, u: dict = Depends(auth.exige("admin"))) -> dict:
    """Sem `enviar`: simulação (nada sai). Com `enviar`: põe na fila e começa em segundo plano (TR35 agora, lembrete TR36 depois)."""
    con = connect()
    try:
        prev = retroativo_previa(con)
        if not corpo.enviar:
            return dict(prev, simulado=True)
        if not _tem_site(con):
            raise HTTPException(409, "O painel ainda não tem a senha do site")
        if not prev["total"]:
            return dict(prev, simulado=False, na_fila=0)
        _estado_set(con, "retro_pendente", "1")
        _estado_set(con, "retro_inicio", _fmt(_agora()))
        con.commit()
        registrar(logging.INFO, "pesquisa_retroativo", "Convites para visitas anteriores na fila", total=prev["total"], sessoes=len(prev["sessoes"]))
    finally:
        con.close()
    tarefas.add_task(enviar_retroativo_fundo)
    return dict(prev, simulado=False, na_fila=prev["total"], pendente=True)


@router.post("/sincronizar")
def sincronizar(u: dict = Depends(auth.exige("admin"))) -> dict:
    con = connect()
    try:
        if not _tem_site(con):
            raise HTTPException(409, "O painel ainda não tem a senha do site")
        return coletar(con)
    finally:
        con.close()


class Limpeza(BaseModel):
    aplicar: bool = False


@router.post("/limpar")
def limpar(corpo: Limpeza, u: dict = Depends(auth.exige("admin"))) -> dict:
    """LGPD: respostas mais antigas que `pesquisa.retencao_meses`. Sem aplicar: só conta (simulação)."""
    con = connect()
    try:
        meses = max(1, _cfg_int(con, "pesquisa.retencao_meses", 24))
        corte = _fmt(_agora() - timedelta(days=round(meses * 30.44)))
        n = con.execute("SELECT COUNT(*) FROM pesquisa_resposta WHERE respondida_em < ?", (corte,)).fetchone()[0]
        nc = con.execute("SELECT COUNT(*) FROM pesquisa_convite WHERE COALESCE(enviado_em, criado_em) < ?", (corte,)).fetchone()[0]
        if corpo.aplicar:
            con.execute("DELETE FROM pesquisa_resposta WHERE respondida_em < ?", (corte,))
            con.execute("DELETE FROM pesquisa_convite WHERE COALESCE(enviado_em, criado_em) < ?", (corte,))
            con.commit()
            registrar(logging.INFO, "pesquisa_limpeza", "Respostas antigas da pesquisa apagadas", respostas=n, convites=nc)
        return {"aplicado": corpo.aplicar, "respostas": n, "convites": nc, "corte": corte[:10], "meses": meses}
    finally:
        con.close()


def desligar_pessoa(con, email: str) -> int:
    """LGPD (apagar pessoa; chamar ANTES de anonimizar os ingressos): o convite deixa de apontar para o ingresso da pessoa (a resposta
    fica, anônima: o painel não guarda e-mail de resposta; o site apaga o dele). Não faz commit."""
    em = (email or "").strip().lower()
    if not em:
        return 0
    try:
        n = con.execute("UPDATE pesquisa_convite SET ingresso_site_id=-ingresso_site_id WHERE ingresso_site_id > 0 AND ingresso_site_id IN "
                        "(SELECT site_id FROM ingresso WHERE lower(email)=?)", (em,)).rowcount
        for sid, pn in list(con.execute("SELECT site_id, n FROM ingresso_pessoa WHERE lower(email)=?", (em,))):
            n += con.execute("UPDATE pesquisa_convite SET ingresso_site_id=? WHERE ingresso_site_id=? AND pessoa_n=?", (-sid, sid, pn)).rowcount
        return n
    except Exception:  # noqa: BLE001  (banco sem a migração 270)
        return 0


# ---------------------------------------------------------------- exportações
def _cel(v):
    if v is None:
        return "sem respostas"
    return str(v).replace(".", ",") if isinstance(v, float) else v


def _linhas_agregadas(p: dict) -> list:
    a = p["atual"]
    L = [("Período", f"{p['periodo']['de']} a {p['periodo']['ate']}", "", ""), ("Respostas (n)", a["n"], "", "")]
    if a.get("poucas"):
        L.append(("Aviso", f"poucas respostas (n={a['n']}): ainda é só um indício", "", ""))
    L += [("Satisfação geral (média 1–5)", _cel(a["satisfacao"]["media"]), a["satisfacao"]["n"], ""),
          ("Satisfação geral: % notas 4 e 5", _cel(a["satisfacao"]["pct45"]), a["satisfacao"]["n"], ""),
          ("NPS", _cel(a["nps"]["valor"]), a["nps"]["n"], f"promotores {a['nps']['promotores']} · neutros {a['nps']['neutros']} · detratores {a['nps']['detratores']}"),
          ("Alguma dificuldade de acesso (%)", _cel(a["dificuldade"]["pct"]), a["dificuldade"]["n"], "")]
    if a["voltaria"].get("perguntado", True):
        L.insert(-1, ("Voltaria: % notas 4 e 5", _cel(a["voltaria"]["pct45"]), a["voltaria"]["n"], ""))
    if a.get("taxa_resposta"):
        L.append(("Taxa de resposta (%)", _cel(a["taxa_resposta"]["pct"]), a["taxa_resposta"]["convites"], f"{a['taxa_resposta']['respondidos']} responderam"))
    for x in a["aspectos"]:
        L.append((f"Aspecto: {x['rotulo']} (média)", _cel(x["media"]), x["n"], f"não se aplica: {x['na']}"))
    for x in a["impacto"]:
        L.append((f"Impacto: {x['rotulo']} (% concorda)", _cel(x["concorda"]), x["n"], f"não sei avaliar: {x['nao_sei']}"))
    for d in a["distribuicoes"] + [c for c in a["canais"].values() if c.get("perguntado", True)]:
        for i in d["itens"]:
            L.append((f"{d['titulo']}: {i['rotulo']}", _cel(i["pct"]), d["n"], f"{i['n']} respostas"))
    for t in a["dificuldade"]["tipos"]:
        L.append((f"Dificuldade: {t['rotulo']}", _cel(t["pct"]), a["dificuldade"]["n"], f"{t['n']} respostas"))
    for nome, ch in (("Município", "municipios"), ("Estado", "ufs"), ("País", "paises")):
        for i in a["geografia"][ch]:
            L.append((f"{nome}: {i['rotulo']}", _cel(i["pct"]), a["geografia"]["n"], f"{i['n']} respostas"))
    return L


@router.get("/agregados.csv")
def agregados_csv(preset: str = "trimestre", de: str = "", ate: str = "", sessao: str = "", u: dict = Depends(auth.exige("admin"))):
    con = connect()
    try:
        p = painel(con, preset, de, ate, sessao, False)
    finally:
        con.close()
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["Indicador", "Valor", "Base (n)", "Observação"])
    w.writerows(_linhas_agregadas(p))
    w.writerow([])
    w.writerow(["Nota de método", NOTA_METODO, "", ""])
    return Response("﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="pesquisa-indicadores-{p["periodo"]["de"]}-{p["periodo"]["ate"]}.csv"'})


@router.get("/agregados.xlsx")
def agregados_xlsx(preset: str = "trimestre", de: str = "", ate: str = "", sessao: str = "", u: dict = Depends(auth.exige("admin"))):
    from openpyxl import Workbook
    from openpyxl.styles import Font
    con = connect()
    try:
        p = painel(con, preset, de, ate, sessao, False)
    finally:
        con.close()
    wb = Workbook()
    ws = wb.active
    ws.title = "Indicadores"
    ws.append(["Indicador", "Valor", "Base (n)", "Observação"])
    for c in ws[1]:
        c.font = Font(bold=True)
    for l in _linhas_agregadas(p):
        ws.append([x if not isinstance(x, str) or not re.fullmatch(r"-?\d+,\d+", x) else float(x.replace(",", ".")) for x in l])
    ws.column_dimensions["A"].width = 60
    ws.column_dimensions["D"].width = 50
    ws2 = wb.create_sheet("Série")
    ws2.append(["Período", "Respostas", "Satisfação média", "NPS"])
    for pt in p["serie"]["pontos"]:
        ws2.append([pt["rotulo"], pt["n"], pt["satisfacao"], pt["nps"]])
    ws3 = wb.create_sheet("Método")
    ws3.append([NOTA_METODO])
    buf = io.BytesIO()
    wb.save(buf)
    return Response(buf.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="pesquisa-indicadores-{p["periodo"]["de"]}-{p["periodo"]["ate"]}.xlsx"'})


@router.get("/respostas.csv")
def respostas_csv(preset: str = "trimestre", de: str = "", ate: str = "", sessao: str = "", u: dict = Depends(auth.exige("admin"))):
    """Uma linha por resposta, nas chaves estáveis. Sem e-mail (o painel não guarda) e sem o token do convite."""
    con = connect()
    try:
        d1, d2 = periodo(preset, de, ate)
        rs = _respostas(con, d1.isoformat(), d2.isoformat(), sessao)
    finally:
        con.close()
    chaves = [k for k, p in PERGUNTAS.items() if p["forma"] not in ("escondido", "email")]
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["respondida_em", "sessao", *chaves, "temas"])
    for r in rs:
        w.writerow([r["quando"], r["sessao"], *[("; ".join(v) if isinstance(v := r["v"].get(k, ""), list) else ("Não se aplica" if v == "na" else v)) for k in chaves],
                    ", ".join(r["temas"])])
    return Response("﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="pesquisa-respostas-{d1}-{d2}.csv"'})


# ---------------------------------------------------------------- avisos por e-mail (resumo diário e alerta de nota baixa)
# Desligado enquanto pesquisa.avisos_para estiver vazio. Usa o SMTP do painel (email_envio), como o resumo dos Projetos da CAMP.
# LGPD: nos avisos e no registro, nunca e-mail, nome, telefone nem o token do convite de quem respondeu; textos abertos passam por limpar_pii.
ALERTA_INTERVALO_MIN = 15
RE_DESTINO = re.compile(r"[,;\s]+")


def _mandar(smtp: dict, para: str, titulo: str, corpo: str) -> None:
    from . import email_envio
    email_envio.enviar(smtp, para, titulo, corpo)


def avisos_estado(con) -> dict:
    from . import email_envio
    para = [e for e in RE_DESTINO.split(_cfg(con, "pesquisa.avisos_para", "")) if e and email_envio.ENDERECO.match(e)]
    return {"para": para, "hora": max(0, min(23, _cfg_int(con, "pesquisa.resumo_hora", 8))), "alertas": _cfg(con, "pesquisa.alertas", "1") == "1",
            "nps_max": _cfg_int(con, "pesquisa.alerta_nps_max", 6), "satisf_max": _cfg_int(con, "pesquisa.alerta_satisf_max", 2),
            "sem_respostas": _cfg(con, "pesquisa.resumo_sem_respostas", "0") == "1",
            "visita": _cfg(con, "pesquisa.avisos_visita", "1") != "0", "acervo": _cfg(con, "pesquisa.avisos_acervo", "1") != "0"}


def _dificuldade(v: dict) -> bool:
    q5 = v.get("q5")
    vs = q5 if isinstance(q5, list) else ([q5] if q5 else [])
    return any(_norm(x) not in ("nao", "prefiro nao responder") for x in vs)


def nota_baixa(v: dict, est: dict) -> list[str]:
    """Motivos do alerta (vazio = sem alerta): recomendação até o limiar, satisfação até o limiar, dificuldade de acesso com detalhe."""
    m = []
    if isinstance(v.get("q3"), int) and v["q3"] <= est["nps_max"]:
        m.append(f"recomendação {v['q3']} de 10")
    if isinstance(v.get("q1"), int) and v["q1"] <= est["satisf_max"]:
        m.append(f"satisfação {v['q1']} de 5")
    if _dificuldade(v) and str(v.get("q5_detalhe") or "").strip():
        m.append("relatou dificuldade de acesso")
    return m


def nota_baixa_acervo(v: dict, est: dict) -> list[str]:
    """Pesquisa do acervo: recomendação (a16) até o limiar ou "o material atendeu" (a3) até o limiar de satisfação. Com a3 baixo e
    "o que melhorar" (a18) escrito, o motivo diz que há sugestão."""
    m = []
    if isinstance(v.get("a16"), int) and v["a16"] <= est["nps_max"]:
        m.append(f"recomendação {v['a16']} de 10")
    if isinstance(v.get("a3"), int) and v["a3"] <= est["satisf_max"]:
        m.append(f"atendeu {v['a3']} de 5" + (" (com sugestão do que melhorar)" if str(v.get("a18") or "").strip() else ""))
    return m


def _baixa(r: dict, est: dict) -> list[str]:
    return nota_baixa_acervo(r["v"], est) if r.get("tipo") == "acervo" else nota_baixa(r["v"], est)


def _por_ids_acervo(con, ids: list) -> list[dict]:
    if not ids:
        return []
    from . import pesquisa_acervo as pa
    mapa = _mapa_editado(con)
    out = []
    q = f"SELECT * FROM pesquisa_resposta WHERE teste=0 AND duplicada=0 AND tipo='acervo' AND id IN ({','.join('?' * len(ids))}) ORDER BY respondida_em, id"
    for r in con.execute(q, [int(i) for i in ids]):
        v, _ = pa.normalizar(json.loads(r["campos"] or "[]"), mapa)
        local = (_dt(r["respondida_em"]) or _agora()).replace(tzinfo=timezone.utc).astimezone(FUSO)
        out.append({"id": r["id"], "dia": local.date(), "quando": local.strftime("%d/%m/%Y %H:%M"), "v": v, "tipo": "acervo"})
    return out


def _por_ids_avisos(con, ids: list, est: dict) -> list[dict]:
    """Respostas para os avisos, conforme as caixas Visita / Acervo online (visita primeiro)."""
    return (_por_ids(con, ids) if est.get("visita", True) else []) + (_por_ids_acervo(con, ids) if est.get("acervo", True) else [])


def _por_ids(con, ids: list) -> list[dict]:
    if not ids:
        return []
    mapa = _mapa_editado(con)
    out = []
    q = f"SELECT * FROM pesquisa_resposta WHERE teste=0 AND duplicada=0 AND {SO_VISITA} AND id IN ({','.join('?' * len(ids))}) ORDER BY respondida_em, id"   # resumo e alerta: só a visita
    for r in con.execute(q, [int(i) for i in ids]):
        v, _ = normalizar(json.loads(r["campos"] or "[]"), mapa)
        local = (_dt(r["respondida_em"]) or _agora()).replace(tzinfo=timezone.utc).astimezone(FUSO)
        out.append({"id": r["id"], "dia": local.date(), "quando": local.strftime("%d/%m/%Y %H:%M"), "v": v})
    return out


def _num(x, casas: int = 1) -> str:
    return "—" if x is None else (f"{x:.{casas}f}".replace(".", ",") if casas else str(int(round(x))))


def _abertas_txt(v: dict) -> list[str]:
    out = []
    for ch in ("q4", "q20", "q5_detalhe"):
        t = " ".join(str(v.get(ch) or "").split())
        if t:
            out.append(f"  {ABERTAS[ch]}: “{limpar_pii(t)[:500]}”")
    return out


def _link(con, dia: date | None = None, aba: str = "resultados") -> str:
    base = _cfg(con, "painel.url", "https://painel.camp.arq.br").rstrip("/")
    if dia:
        return f"{base}/#pesquisa/{aba}?p=personalizado&de={dia.isoformat()}&ate={dia.isoformat()}"
    return f"{base}/#pesquisa/{aba}"


def _link_acervo(con, dia: date | None = None, aba: str = "resultados") -> str:
    base = _cfg(con, "painel.url", "https://painel.camp.arq.br").rstrip("/")
    q = f"p=personalizado&de={dia.isoformat()}&ate={dia.isoformat()}&" if dia else "p=trimestre&"
    return f"{base}/#pesquisa/resultados?{q}t=acervo&a={aba}"


ABERTAS_ACERVO = {"a5": "O que vai produzir", "a17": "O que gostaria de encontrar no acervo", "a18": "O que melhorar"}


def _abertas_acervo_txt(v: dict) -> list[str]:
    out = []
    for ch, rot in ABERTAS_ACERVO.items():
        t = " ".join(str(v.get(ch) or "").split())
        if t:
            # a17 pede nomes de arquitetos e obras: tira só e-mail, telefone e @perfil (nome próprio ali é o pedido, não quem respondeu)
            limpo = _RE_ARROBA.sub("[perfil]", _RE_FONE.sub("[telefone]", _RE_EMAIL.sub("[e-mail]", t))) if ch == "a17" else limpar_pii(t)
            out.append(f"  {rot}: “{limpo[:500]}”")
    return out


def _texto_resumo_acervo(con, ra: list, est: dict) -> list[str]:
    """Seção da pesquisa do acervo online no resumo diário (só entra quando há resposta nova do acervo)."""
    n = len(ra)
    pouco = " (poucas respostas: só referência)" if n < N_MIN else ""
    a3 = [r["v"]["a3"] for r in ra if isinstance(r["v"].get("a3"), int)]
    a10 = [r["v"]["a10"] for r in ra if isinstance(r["v"].get("a10"), int)]
    a16 = [r["v"]["a16"] for r in ra if isinstance(r["v"].get("a16"), int)]
    um = [((r["v"]["a13"] - 1) + (r["v"]["a14"] - 1)) / 8 * 100 for r in ra if isinstance(r["v"].get("a13"), int) and isinstance(r["v"].get("a14"), int)]
    nps = (100.0 * sum(1 for x in a16 if x >= 9) / len(a16) - 100.0 * sum(1 for x in a16 if x <= 6) / len(a16)) if a16 else None
    contato = sum(1 for r in ra if any(_norm(x) == "sim" for x in (r["v"].get("a6") if isinstance(r["v"].get("a6"), list) else [r["v"].get("a6")])))
    baixas = [r for r in ra if nota_baixa_acervo(r["v"], est)]
    linhas = ["", "Pesquisa do acervo online (quem baixou material do site)",
              f"Respostas novas desde o último resumo: {n}",
              f"O material atendeu (1 a 5): {_num(sum(a3) / len(a3)) if a3 else '—'}{f' · {_num(100.0 * sum(1 for x in a3 if x >= 4) / len(a3))}% deram 4 ou 5 (n = {len(a3)})' if a3 else ''}{pouco}",
              f"Facilidade de encontrar (1 a 5): {_num(sum(a10) / len(a10)) if a10 else '—'}{f' (n = {len(a10)})' if a10 else ''}",
              f"Usabilidade (UMUX-Lite, 0 a 100): {_num(sum(um) / len(um)) if um else '—'}{f' (n = {len(um)})' if um else ''}",
              f"NPS das respostas novas: {_num(nps, 0)}{f' (n = {len(a16)})' if a16 else ''}{pouco}",
              f"Aceitam contato quando o trabalho estiver pronto: {contato} (lista em Pesquisa de público → Acervo online → Pode contatar)",
              f"Notas baixas (recomendação até {est['nps_max']} ou atendeu até {est['satisf_max']}): {len(baixas)}"]
    abertas_ = [(r, t) for r in ra for t in [_abertas_acervo_txt(r["v"])] if t]
    if abertas_:
        linhas += ["", "Respostas abertas do acervo (sem dados pessoais):"]
        for r, t in abertas_[:30]:
            cat = _cat_nps(r["v"].get("a16"))
            linhas.append(f"- Resposta {r['id']} · {r['quando']}{f' · {cat}' if cat else ''}")
            linhas += t
        if len(abertas_) > 30:
            linhas.append(f"(mais {len(abertas_) - 30} na tela)")
    linhas.append(f"Ver o acervo online na tela: {_link_acervo(con)}")
    return linhas


def texto_resumo(con, rs: list, est: dict, agora: datetime, ra: list | None = None) -> tuple[str, str]:
    """Assunto e corpo do resumo diário. Médias e NPS do dia saem mesmo com poucas respostas (só referência); os 30 dias seguem n ≥ 5."""
    ra = list(ra or [])
    n = len(rs)
    tot = n + len(ra)
    q1 = [r["v"]["q1"] for r in rs if isinstance(r["v"].get("q1"), int)]
    q3 = [r["v"]["q3"] for r in rs if isinstance(r["v"].get("q3"), int)]
    sat = sum(q1) / len(q1) if q1 else None
    nps_dia = (100.0 * sum(1 for x in q3 if x >= 9) / len(q3) - 100.0 * sum(1 for x in q3 if x <= 6) / len(q3)) if q3 else None
    hoje = agora.date()
    d30 = hoje - timedelta(days=29)
    nps30 = calcular(_respostas(con, d30.isoformat(), hoje.isoformat()))["nps"]
    conv, resp = _taxa(con, d30.isoformat(), hoje.isoformat())
    baixas = [r for r in rs if nota_baixa(r["v"], est)]
    pouco = " (poucas respostas: só referência)" if 0 < n < N_MIN else ""
    titulo = f"Pesquisa de público: {tot} resposta{'s' if tot != 1 else ''} nova{'s' if tot != 1 else ''} · {hoje.strftime('%d/%m/%Y')}" if tot else \
        f"Pesquisa de público: sem respostas novas · {hoje.strftime('%d/%m/%Y')}"
    if not est.get("visita", True):   # só o acervo
        linhas = [f"Resumo da pesquisa de público — {hoje.strftime('%d/%m/%Y')}"]
        linhas += _texto_resumo_acervo(con, ra, est) if ra else ["", "Sem respostas novas desde o último resumo."]
        linhas += ["", "Este aviso não traz e-mail, nome nem telefone de quem respondeu. Para parar: Pesquisa de público → Configuração → Quem recebe os avisos."]
        return titulo, "\n".join(linhas)
    linhas = [f"Resumo da pesquisa de público (visita à Residência João Marino) — {hoje.strftime('%d/%m/%Y')}", ""]
    if not n:
        linhas += ["Sem respostas novas desde o último resumo.", ""]
    else:
        linhas += [f"Respostas novas desde o último resumo: {n}",
                   f"Satisfação média (1 a 5): {_num(sat)}{f' (n = {len(q1)})' if q1 else ''}{pouco}",
                   f"NPS das respostas novas: {_num(nps_dia, 0)}{f' (n = {len(q3)})' if q3 else ''}{pouco}"]
    linhas.append(f"NPS dos últimos 30 dias: {_num(nps30['valor'], 0) if nps30['valor'] is not None else 'n insuficiente'} (n = {nps30['n']})")
    linhas.append(f"Taxa de resposta (convites dos últimos 30 dias): {_num(100.0 * resp / conv) + '%' if conv else '—'} ({resp} de {conv})")
    if n:
        linhas.append(f"Notas baixas (recomendação até {est['nps_max']}, satisfação até {est['satisf_max']} ou dificuldade de acesso): {len(baixas)}")
        abertas_ = [(r, _abertas_txt(r["v"])) for r in rs]
        abertas_ = [(r, t) for r, t in abertas_ if t]
        if abertas_:
            linhas += ["", "Respostas abertas (sem dados pessoais):"]
            for r, t in abertas_[:30]:
                cat = _cat_nps(r["v"].get("q3"))
                linhas.append(f"- Resposta {r['id']} · {r['quando']}{f' · {cat}' if cat else ''}")
                linhas += t
            if len(abertas_) > 30:
                linhas.append(f"(mais {len(abertas_) - 30} na tela)")
    linhas += ["", f"Ver na tela Pesquisa de público: {_link(con)}"]
    if ra:
        linhas += _texto_resumo_acervo(con, ra, est)
    linhas += ["", "Este aviso não traz e-mail, nome nem telefone de quem respondeu. Para parar: Pesquisa de público → Configuração → Quem recebe os avisos."]
    return titulo, "\n".join(linhas)


def _registrar_envio(con, tipo: str, dia: str | None, est: dict, n: int, ids: list, erros: list) -> None:
    con.execute("INSERT INTO pesquisa_aviso_envio (tipo, dia, destinatarios, ok, erro, n, respostas) VALUES (?,?,?,?,?,?,?)",
                (tipo, dia, len(est["para"]), 0 if erros else 1, "; ".join(erros)[:300] or None, n, json.dumps([int(i) for i in ids])))


def _enviar_todos(con, est: dict, titulo: str, corpo: str, enviar=None) -> list[str]:
    from . import email_envio
    smtp = email_envio.configuracao(con)
    if not email_envio.configurado(smtp):
        return ["SMTP não configurado (Configurações → E-mail e avisos)"]
    erros = []
    for para in est["para"]:
        try:
            (enviar or _mandar)(smtp, para, titulo, corpo)
        except Exception as e:  # noqa: BLE001
            erros.append(f"{type(e).__name__}: {str(e)[:120]}")
    return erros


def resumo_email(con, agora: datetime | None = None, enviar=None, forcar: bool = False) -> dict:
    """Resumo diário: uma vez por dia, a partir de pesquisa.resumo_hora (São Paulo), com as respostas válidas novas desde o último resumo.
    Sem destinatários: não faz nada. Sem respostas novas: não manda (salvo pesquisa.resumo_sem_respostas). forcar=True (Enviar um teste agora):
    manda já, não conta como o resumo do dia e não avança a marca."""
    agora = agora or datetime.now(FUSO).replace(tzinfo=None)
    est = avisos_estado(con)
    if not est["para"]:
        return {"enviado": False, "motivo": "sem destinatários"}
    dia = agora.strftime("%Y-%m-%d")
    if not forcar:
        if agora.hour < est["hora"]:
            return {"enviado": False, "motivo": f"antes das {est['hora']}h"}
        if con.execute("SELECT 1 FROM pesquisa_aviso_envio WHERE tipo='resumo' AND dia=?", (dia,)).fetchone():
            return {"enviado": False, "motivo": "já enviado hoje"}
    marca = _estado(con, "resumo_ate_id")
    if marca.isdigit():
        ids = [r[0] for r in con.execute("SELECT id FROM pesquisa_resposta WHERE teste=0 AND duplicada=0 AND id > ?", (int(marca),))]
    else:   # primeiro resumo: só as últimas 24 h (não despeja o histórico)
        desde = _fmt(_agora() - timedelta(days=1))
        ids = [r[0] for r in con.execute("SELECT id FROM pesquisa_resposta WHERE teste=0 AND duplicada=0 AND respondida_em >= ?", (desde,))]
    rs = _por_ids(con, ids) if est["visita"] else []
    ra = _por_ids_acervo(con, ids) if est["acervo"] else []
    topo = con.execute("SELECT COALESCE(MAX(id), 0) FROM pesquisa_resposta").fetchone()[0]
    if not rs and not ra and not est["sem_respostas"] and not forcar:
        # nada a mandar: o dia conta como feito (não reconfere a cada 5 min) e a marca avança
        _registrar_envio(con, "resumo", dia, {"para": []}, 0, [], [])
        _estado_set(con, "resumo_ate_id", str(topo))
        con.commit()
        return {"enviado": False, "motivo": "sem respostas novas"}
    titulo, corpo = texto_resumo(con, rs, est, agora, ra)
    if forcar:
        titulo = "[teste] " + titulo
    erros = _enviar_todos(con, est, titulo, corpo, enviar)
    _registrar_envio(con, "teste" if forcar else "resumo", None if forcar else dia, est, len(rs) + len(ra), [r["id"] for r in rs + ra], erros)
    if not forcar and not erros:
        _estado_set(con, "resumo_ate_id", str(topo))
    con.commit()
    registrar(logging.INFO if not erros else logging.WARNING, "pesquisa_resumo",
              "Resumo da pesquisa enviado" if not erros else "Resumo da pesquisa não saiu", respostas=len(rs) + len(ra), destinatarios=len(est["para"]), erro=("; ".join(erros))[:160] or None)
    return {"enviado": not erros, "n": len(rs) + len(ra), "n_visita": len(rs), "n_acervo": len(ra), "enviados": len(est["para"]) if not erros else 0, "erro": "; ".join(erros) or None, "titulo": titulo, "corpo": corpo}


def texto_alerta(con, rs: list, est: dict) -> tuple[str, str]:
    rv = [r for r in rs if r.get("tipo") != "acervo"]
    ra = [r for r in rs if r.get("tipo") == "acervo"]
    n = len(rs)
    nome = "Pesquisa do acervo online" if ra and not rv else "Pesquisa de público"
    titulo = f"{nome}: {n} respostas com nota baixa" if n > 1 else f"{nome}: resposta com nota baixa"
    linhas = []
    if rv:
        linhas += [f"{'Chegaram respostas' if len(rv) > 1 else 'Chegou uma resposta'} da pesquisa de público com nota baixa "
                   f"(recomendação até {est['nps_max']}, satisfação até {est['satisf_max']} ou dificuldade de acesso com detalhe).", ""]
    for r in rv:
        v = r["v"]
        linhas.append(f"- Resposta {r['id']} · {r['quando']} · {', '.join(nota_baixa(v, est))}")
        linhas.append(f"  Satisfação geral: {v['q1'] if isinstance(v.get('q1'), int) else '—'} de 5 · Recomendação: {v['q3'] if isinstance(v.get('q3'), int) else '—'} de 10")
        linhas += _abertas_txt(v)
        linhas.append(f"  Ver no painel: {_link(con, r['dia'], 'abertas')}")
        linhas.append("")
    if ra:
        linhas += [f"{'Chegaram respostas' if len(ra) > 1 else 'Chegou uma resposta'} da Pesquisa do acervo online com nota baixa "
                   f"(recomendação até {est['nps_max']} ou o material atendeu até {est['satisf_max']}).", ""]
    for r in ra:
        v = r["v"]
        linhas.append(f"- Resposta {r['id']} · {r['quando']} · {', '.join(nota_baixa_acervo(v, est))}")
        linhas.append(f"  O material atendeu: {v['a3'] if isinstance(v.get('a3'), int) else '—'} de 5 · Recomendação: {v['a16'] if isinstance(v.get('a16'), int) else '—'} de 10")
        linhas += _abertas_acervo_txt(v)
        linhas.append(f"  Ver no painel: {_link_acervo(con, r['dia'], 'abertas')}")
        linhas.append("")
    linhas += ["Este aviso não traz e-mail, nome nem telefone de quem respondeu. Os comentários passam por uma limpeza automática de dados pessoais.",
               f"No máximo um alerta a cada {ALERTA_INTERVALO_MIN} minutos; o que chegar nesse meio-tempo vai junto no próximo."]
    return titulo, "\n".join(linhas)


def alertar(con, novas: list | None = None, agora: datetime | None = None, enviar=None) -> dict:
    """Alerta de nota baixa logo que a resposta chega. Junta as da mesma busca; no máximo 1 e-mail a cada 15 min (o resto espera na fila
    pesquisa_estado.alerta_fila e sai na próxima busca ou volta de 5 min). Sem destinatários ou alertas desligados: não guarda nada. Nunca levanta."""
    try:
        agora = agora or _agora()
        est = avisos_estado(con)
        if not est["para"] or not est["alertas"]:
            return {"enviado": False, "motivo": "desligado"}
        try:
            fila = [int(i) for i in json.loads(_estado(con, "alerta_fila") or "[]")]
        except (ValueError, TypeError):
            fila = []
        for r in _por_ids_avisos(con, list(novas or []), est):
            if _baixa(r, est) and r["id"] not in fila:
                fila.append(r["id"])
        fila = fila[-100:]
        _estado_set(con, "alerta_fila", json.dumps(fila))
        con.commit()
        if not fila:
            return {"enviado": False, "motivo": "sem nota baixa"}
        ult = _dt(_estado(con, "alerta_ultimo"))
        if ult and agora - ult < timedelta(minutes=ALERTA_INTERVALO_MIN):
            return {"enviado": False, "motivo": "aguardando intervalo", "na_fila": len(fila)}
        rs = _por_ids_avisos(con, fila, est)
        _estado_set(con, "alerta_ultimo", _fmt(agora))
        if not rs:
            _estado_set(con, "alerta_fila", "[]")
            con.commit()
            return {"enviado": False, "motivo": "sem nota baixa"}
        titulo, corpo = texto_alerta(con, rs, est)
        erros = _enviar_todos(con, est, titulo, corpo, enviar)
        if not erros:
            _estado_set(con, "alerta_fila", "[]")
        _registrar_envio(con, "alerta", None, est, len(rs), [r["id"] for r in rs], erros)
        con.commit()
        registrar(logging.INFO if not erros else logging.WARNING, "pesquisa_alerta",
                  "Alerta de nota baixa enviado" if not erros else "Alerta de nota baixa não saiu", respostas=len(rs), destinatarios=len(est["para"]), erro=("; ".join(erros))[:160] or None)
        return {"enviado": not erros, "n": len(rs), "erro": "; ".join(erros) or None, "titulo": titulo, "corpo": corpo}
    except Exception as e:  # noqa: BLE001
        registrar(logging.WARNING, "pesquisa_alerta", "Alerta de nota baixa com problema", erro=type(e).__name__)
        return {"enviado": False, "erro": type(e).__name__}


def avisos_periodicos(con) -> dict:
    """Volta de 5 min (main._resumo_diario_periodico): resumo do dia (se for hora) e alertas que esperavam o intervalo."""
    return {"resumo": resumo_email(con), "alerta": alertar(con, [])}


def _avisos_situacao(con) -> dict:
    try:
        ult = {t: con.execute("SELECT quando, ok, erro, n FROM pesquisa_aviso_envio WHERE tipo=? AND (tipo<>'resumo' OR destinatarios>0) ORDER BY id DESC LIMIT 1", (t,)).fetchone()
               for t in ("resumo", "alerta")}
        fila = len(json.loads(_estado(con, "alerta_fila") or "[]"))
    except Exception:  # noqa: BLE001  (banco sem a migração 272)
        return {}
    def _local(q):
        d = _dt(q)
        return d.replace(tzinfo=timezone.utc).astimezone(FUSO).strftime("%d/%m/%Y %H:%M") if d else (q or "")
    return {t: ({"quando": _local(r[0]), "ok": bool(r[1]), "erro": r[2] or "", "n": r[3]} if r else None) for t, r in ult.items()} | {"alertas_na_fila": fila}


@router.post("/avisos/teste")
def avisos_teste(u: dict = Depends(auth.exige("admin"))) -> dict:
    """Enviar um teste agora: o resumo com as respostas desde o último resumo, já, sem contar como o resumo do dia."""
    con = connect()
    try:
        if not avisos_estado(con)["para"]:
            raise HTTPException(400, "Escolha antes quem recebe os avisos e salve.")
        r = resumo_email(con, forcar=True)
        if not r.get("enviado"):
            raise HTTPException(400, f"O teste não saiu: {r.get('erro') or r.get('motivo')}")
        return {"ok": True, "enviados": r["enviados"], "n": r["n"]}
    finally:
        con.close()
