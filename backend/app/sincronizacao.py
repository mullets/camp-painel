"""CAMP-SINC (02/12/2026, Rafael: "Vamos fazer uma rotina de sincronização única? Tem várias rodando em diversos horários não?").

Antes: cada conversa com o site tinha a própria rotina em segundo plano (pedidos, Amigos, ingressos, cobranças, pesquisa,
vouchers, produções, doações, patrocínios, Mercado Pago, e-mails, downloads, visitas, pessoas no site agora, correções
pendentes, LGPD e a sincronização do acervo), cada uma acordando no seu horário e competindo pelo site.

Agora: UMA rotina. Ela confere a cada minuto o que está na hora e roda, uma tarefa por vez e na ordem de prioridade
(o urgente primeiro), tudo o que venceu. Cada tarefa continua no RITMO que já tinha (a mesma configuração `*.coleta_min`,
0 continua desligando): o que muda é que nada mais roda ao mesmo tempo. Se o site não estiver respondendo (disjuntor aberto
no portão), o resto da volta é pulado ("site sem responder, retoma sozinho"). Uma tarefa com erro nunca impede as outras.

O estado de cada tarefa (última vez, resultado, duração, mensagem curta SEM dado pessoal, próxima) fica na tabela
`sinc_tarefa` e aparece em Máquinas → Sincronização com o site. Os botões "Sincronizar agora" de cada tela continuam
funcionando como antes (passam pelo mesmo portão do site).

A reconciliação noturna do QNAP, as estações, o clima, os alertas e o resumo diário NÃO falam com o site e continuam
fora daqui.
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable

from .db import connect
from .log_tecnico import registrar

VERIFICA_S = 60                      # de quanto em quanto a rotina confere o que venceu
_TRAVA = threading.Lock()            # nunca duas voltas (nem uma volta e um "Rodar agora") ao mesmo tempo
_EM_ANDAMENTO: dict = {"tarefa": None, "desde": None, "tudo": False}


def _agora() -> datetime:
    return datetime.now(timezone.utc)


def _iso(d: datetime | None) -> str | None:
    return d.isoformat(timespec="seconds") if d else None


def _dt(s) -> datetime | None:
    try:
        d = datetime.fromisoformat(str(s))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def _cfg_int(con, chave: str, padrao: int) -> int:
    r = con.execute("SELECT valor FROM configuracao WHERE chave=?", (chave,)).fetchone()
    v = str(r[0]).strip() if r and r[0] is not None else ""
    try:
        return max(0, int(float(v))) if v != "" else padrao
    except ValueError:
        return padrao


# --------------------------------------------------------------------------------------------- tarefas

@dataclass
class Tarefa:
    chave: str
    nome: str
    prioridade: int
    executar: Callable[[bool], dict | None]     # executar(forcar) -> dict (o retorno da rodada do módulo)
    # Ritmo:
    #  - "proprio": a função do módulo decide sozinha (devolve {"cedo": True} / {"desligado": True}); chamada a cada verificação;
    #  - "min": a rotina decide pela configuração `cfg` (minutos; 0 desliga), padrão `padrao`;
    #  - "diaria": uma vez por dia depois de `hora` (a função ainda pode recusar).
    ritmo: str = "proprio"
    cfg: str | None = None
    padrao: int = 0
    hora: int | None = None
    ritmo_txt: Callable[[object], str] | None = None
    extra: dict = field(default_factory=dict)

    def intervalo(self, con) -> int:
        if self.cfg is None:
            return self.padrao
        return _cfg_int(con, self.cfg, self.padrao)

    def descreve_ritmo(self, con) -> str:
        if self.ritmo_txt:
            try:
                return self.ritmo_txt(con)
            except Exception:  # noqa: BLE001
                pass
        if self.ritmo == "diaria":
            return f"uma vez por dia, depois das {self.hora:02d}h" if self.hora is not None else "uma vez por dia"
        m = self.intervalo(con)
        if m <= 0:
            return "desligada"
        if m % 60 == 0 and m >= 60:
            h = m // 60
            return "a cada hora" if h == 1 else f"a cada {h} horas"
        return f"a cada {m} min"


def _so(func_nome: str, modulo: str):
    """Envolve `modulo.func(force=...)` (as rodadas dos módulos, que já decidem o próprio ritmo e nunca levantam)."""
    def run(forcar: bool):
        import importlib
        mod = importlib.import_module(f".{modulo}", __package__)
        return getattr(mod, func_nome)(force=forcar)
    return run


def _ritmo_cfg(chave: str, padrao: int):
    def txt(con):
        m = _cfg_int(con, chave, padrao)
        if m <= 0:
            return "desligada"
        if m >= 60 and m % 60 == 0:
            return "a cada hora" if m == 60 else f"a cada {m // 60} horas"
        return f"a cada {m} min"
    return txt


def _pedidos(forcar: bool) -> dict:
    """Pedidos e correções do público; junto, inscrições, redirecionamentos pendentes e folhas movidas que ainda estão públicas."""
    from . import coletor_pedidos_site as cp
    out = {"pedidos": cp.coletar()}
    try:
        from . import inscricoes
        out["inscricoes"] = inscricoes.coletar()
    except Exception as e:  # noqa: BLE001
        out["inscricoes_erro"] = type(e).__name__
    try:
        from . import redir_site
        out["redirecionamentos"] = redir_site.enviar_pendentes()
    except ImportError:
        pass
    try:
        from . import mover_site
        out["movidas"] = mover_site.esconder_pendentes()
    except ImportError:
        pass
    return out


def _correcoes(forcar: bool) -> dict:
    from .fila_correcao_site import executar_pendentes
    r = executar_pendentes()
    if r.get("falhas"):
        registrar(logging.WARNING, "site_correcao_retry", "Correções ao site ainda pendentes", quantidade=len(r["falhas"]))
    return r


def _uso(forcar: bool) -> dict:
    from .uso_formularios import puxar
    from .wp import WP
    try:
        h = WP().h
    except RuntimeError:
        return {"desligado": True, "motivo": "sem a senha do site"}
    con = connect()
    try:
        puxar(h, con)
    finally:
        con.close()
    return {}


def _visitas(forcar: bool) -> dict:
    from . import visitas
    if not forcar:
        con = connect()
        try:
            if not visitas.precisa_coletar(con):
                return {"cedo": True}
        finally:
            con.close()
    return visitas.coletar() or {}


def _site_agora(forcar: bool) -> dict:
    from . import site_agora
    return site_agora.coletar() or {}


def _lgpd(forcar: bool) -> dict:
    """Guarda de 24 meses (lgpd.modo: simular por padrão; a própria rotina decide se é hoje) e repetição do que o site não confirmou.
    "Rodar agora" NUNCA força a guarda: só repete as pendências."""
    from . import lgpd
    con = connect()
    try:
        out = {}
        if not forcar and lgpd.precisa_rodar_hoje(con):
            out["guarda"] = lgpd.rodar(con)
        out["pendentes"] = lgpd.repetir_pendentes(con)
        return out
    finally:
        con.close()


def _acervo(forcar: bool) -> dict:
    """Sincronização do acervo (site → painel). O próprio sincronizador decide (sync.intervalo_min, adia durante publicação)."""
    from .sincronizador import passo_automatico
    r = passo_automatico()
    acao = r.get("acao")
    if acao == "desligada":
        return {"desligado": True}
    if acao == "esperar":
        return {"cedo": True, "espera_s": r.get("espera_s")}
    if acao == "adiada":
        return {"adiada": True, "motivo": r.get("motivo")}
    return {"tipo": r.get("tipo")}


def _ritmo_acervo(con) -> str:
    from .sincronizador import intervalo_min
    m = intervalo_min(con)
    return "desligada" if m <= 0 else (f"a cada {m} min" if m < 60 or m % 60 else ("a cada hora" if m == 60 else f"a cada {m // 60} horas"))


def _ritmo_visitas(con) -> str:
    r = con.execute("SELECT valor FROM configuracao WHERE chave='visitas.coleta_hora'").fetchone()
    h = str(r[0]).strip() if r and r[0] is not None else ""
    return f"uma vez por dia, depois das {int(h):02d}h" if h.isdigit() else "desligada"


def tarefas_padrao() -> list[Tarefa]:
    """A lista, na ordem de prioridade (menor número = antes). Mudar aqui muda a ordem da volta inteira."""
    T = Tarefa
    return [
        T("pedidos", "Pedidos e correções do público", 10, _pedidos, ritmo="min", cfg="site.coleta_pedidos_min", padrao=10),
        T("correcoes", "Correções que o site ainda não confirmou", 15, _correcoes, ritmo="min", cfg=None, padrao=2,
          ritmo_txt=lambda con: "a cada 2 min (só com o reenvio automático ligado)"),
        T("ingressos", "Ingressos", 20, _so("rodada", "ingressos"), ritmo_txt=_ritmo_cfg("ingressos.coleta_min", 10)),
        T("cobrancas", "Cobranças avulsas", 25, _so("rodada", "cobrancas"), ritmo_txt=_ritmo_cfg("cobrancas.coleta_min", 10)),
        T("pesquisa", "Pesquisa de público (respostas e convites)", 30, _so("rodada", "pesquisa"), ritmo_txt=_ritmo_cfg("pesquisa.coleta_min", 15)),
        T("vouchers", "Vouchers de desconto", 35, _so("rodada", "vouchers"), ritmo_txt=_ritmo_cfg("vouchers.coleta_min", 10)),
        T("producoes", "Casas para produções", 40, _so("rodada", "producoes"), ritmo_txt=_ritmo_cfg("producoes.coleta_min", 10)),
        T("servicos", "Serviços institucionais", 45, _so("rodada", "servicos"), ritmo_txt=_ritmo_cfg("servicos.coleta_min", 10)),
        T("amigos", "Amigos da CAMP", 50, _so("rodada", "amigos"), ritmo_txt=_ritmo_cfg("amigos.coleta_min", 10)),
        T("emkt", "E-mail marketing (quem aceita e Sender)", 55, _so("rodada", "contatos_emkt"), ritmo_txt=_ritmo_cfg("emkt.coleta_min", 60)),
        T("doacoes", "Doações de acervo", 60, _so("rodada", "doacoes_acervo"), ritmo_txt=_ritmo_cfg("doacoes_acervo.coleta_min", 10)),
        T("patrocinios", "Patrocínios", 65, _so("rodada", "patrocinios"), ritmo_txt=_ritmo_cfg("patrocinios.coleta_min", 10)),
        T("emails", "E-mails enviados pelo site", 70, _so("rodada", "emails_enviados"), ritmo_txt=_ritmo_cfg("emails.coleta_min", 15)),
        T("mercado_pago", "Mercado Pago", 80, _so("rodada", "financeiro"), ritmo_txt=_ritmo_cfg("financeiro.mp_coleta_min", 60)),
        T("downloads", "Downloads do acervo (formulário)", 85, _uso, ritmo="min", cfg="uso.coleta_min", padrao=60),
        T("visitas", "Visitas ao site (Google)", 90, _visitas, ritmo_txt=_ritmo_visitas),
        T("site_agora", "Pessoas no site agora (tablet)", 92, _site_agora, ritmo="min", cfg="parede.site_agora_min", padrao=0),
        T("lgpd", "LGPD (guarda de 24 meses e pendências no site)", 95, _lgpd, ritmo="min", cfg=None, padrao=60,
          ritmo_txt=lambda con: "a cada hora (a guarda, uma vez por dia)"),
        # Por último: a sincronização do acervo pode demorar (a completa, uma vez por dia); com ela no fim, o urgente nunca espera por ela.
        T("acervo", "Acervo do site (sincronização)", 99, _acervo, ritmo_txt=_ritmo_acervo),
    ]


TAREFAS: list[Tarefa] = []


def tarefas() -> list[Tarefa]:
    if not TAREFAS:
        TAREFAS.extend(tarefas_padrao())
    return sorted(TAREFAS, key=lambda t: t.prioridade)


def tarefa(chave: str) -> Tarefa | None:
    return next((t for t in tarefas() if t.chave == chave), None)


# --------------------------------------------------------------------------------------------- estado

def _garante_tabela(con) -> None:
    con.execute("""CREATE TABLE IF NOT EXISTS sinc_tarefa (
        chave TEXT PRIMARY KEY, ultima_execucao TEXT, resultado TEXT, duracao_ms INTEGER, mensagem TEXT,
        proxima TEXT, ultima_tentativa TEXT)""")


def _estado(con, chave: str) -> dict:
    _garante_tabela(con)
    r = con.execute("SELECT ultima_execucao, resultado, duracao_ms, mensagem, proxima, ultima_tentativa FROM sinc_tarefa WHERE chave=?",
                    (chave,)).fetchone()
    if not r:
        return {}
    return dict(zip(("ultima_execucao", "resultado", "duracao_ms", "mensagem", "proxima", "ultima_tentativa"), r))


def _gravar(con, chave: str, **campos) -> None:
    _garante_tabela(con)
    atual = _estado(con, chave)
    atual.update({k: v for k, v in campos.items()})
    con.execute("""INSERT INTO sinc_tarefa(chave, ultima_execucao, resultado, duracao_ms, mensagem, proxima, ultima_tentativa)
                   VALUES(?,?,?,?,?,?,?) ON CONFLICT(chave) DO UPDATE SET ultima_execucao=excluded.ultima_execucao,
                   resultado=excluded.resultado, duracao_ms=excluded.duracao_ms, mensagem=excluded.mensagem,
                   proxima=excluded.proxima, ultima_tentativa=excluded.ultima_tentativa""",
                (chave, atual.get("ultima_execucao"), atual.get("resultado"), atual.get("duracao_ms"), atual.get("mensagem"),
                 atual.get("proxima"), atual.get("ultima_tentativa")))
    con.commit()


def _venceu(t: Tarefa, con, agora: datetime) -> bool:
    """Para as tarefas que a rotina controla ("min" e "diaria"). As de ritmo próprio são sempre chamadas (a função decide)."""
    if t.ritmo == "proprio":
        return True
    est = _estado(con, t.chave)
    ult = _dt(est.get("ultima_tentativa"))
    if t.ritmo == "diaria":
        local = agora.astimezone()
        if t.hora is not None and local.hour < t.hora:
            return False
        return not (ult and ult.astimezone().date() == local.date())
    m = t.intervalo(con)
    if m <= 0:
        return False
    return not ult or agora - ult >= timedelta(minutes=m) - timedelta(seconds=30)


def _proxima(t: Tarefa, con, agora: datetime, ret: dict | None) -> str | None:
    if t.ritmo == "diaria":
        local = agora.astimezone()
        amanha = (local + timedelta(days=1)).replace(hour=t.hora or 0, minute=0, second=0, microsecond=0)
        return _iso(amanha.astimezone(timezone.utc))
    if t.ritmo == "min":
        m = t.intervalo(con)
        return _iso(agora + timedelta(minutes=m)) if m > 0 else None
    if isinstance(ret, dict) and ret.get("espera_s"):
        return _iso(agora + timedelta(seconds=float(ret["espera_s"])))
    return None


def _resumo(ret) -> tuple[str, str]:
    """(resultado, mensagem curta). Nunca copia dado pessoal: só chaves e números."""
    if not isinstance(ret, dict):
        return "ok", ""
    if ret.get("desligado"):
        return "desligada", str(ret.get("motivo") or "desligada na configuração")[:120]
    if ret.get("cedo"):
        return "aguardando", "ainda não é a hora"
    if ret.get("adiada"):
        return "pulada", str(ret.get("motivo") or "adiada")[:120]
    if ret.get("erro"):
        return "erro", str(ret.get("erro"))[:120]
    partes = []
    for k, v in ret.items():
        if isinstance(v, bool) or v is None:
            continue
        if isinstance(v, (int, float)):
            partes.append(f"{k} {v}")
        elif isinstance(v, (list, tuple)):
            partes.append(f"{k} {len(v)}")
    return "ok", ", ".join(partes)[:160]


def _site_fora() -> str | None:
    try:
        from . import portao_site
        e = portao_site.estado()
        if e.get("disjuntor_aberto"):
            return f"site sem responder, retoma sozinho (pausado até {e.get('pausado_ate_hhmm')})"
    except Exception:  # noqa: BLE001
        pass
    return None


def _rodar_uma(t: Tarefa, forcar: bool) -> dict:
    """Roda UMA tarefa (quem chama já tem a trava). Nunca levanta."""
    agora = _agora()
    _EM_ANDAMENTO.update(tarefa=t.chave, desde=_iso(agora))
    inicio = time.monotonic()
    try:
        ret = t.executar(forcar)
        resultado, msg = _resumo(ret)
    except Exception as e:  # noqa: BLE001  (uma tarefa com erro não para as outras)
        ret, resultado, msg = None, "erro", type(e).__name__
        try:
            from .portao_site import SitePausado
            if isinstance(e, SitePausado):
                resultado, msg = "pulada", "site sem responder, retoma sozinho"
        except Exception:  # noqa: BLE001
            pass
        registrar(logging.WARNING, "sinc_tarefa_erro", "Tarefa da sincronização com erro", tarefa=t.chave, erro_tipo=type(e).__name__)
    dur = int((time.monotonic() - inicio) * 1000)
    _EM_ANDAMENTO.update(tarefa=None, desde=None)
    con = connect()
    try:
        campos = {"ultima_tentativa": _iso(agora), "proxima": _proxima(t, con, agora, ret)}
        if resultado != "aguardando":           # "ainda não é a hora": não conta como execução
            campos.update(ultima_execucao=_iso(agora), resultado=resultado, duracao_ms=dur, mensagem=msg)
        elif not _estado(con, t.chave).get("resultado"):
            campos.update(resultado="aguardando", mensagem=msg)
        _gravar(con, t.chave, **campos)
    finally:
        con.close()
    return {"chave": t.chave, "resultado": resultado, "mensagem": msg, "duracao_ms": dur}


def volta(forcar: bool = False, so: str | None = None, esperar_trava: bool = False) -> dict:
    """Uma volta da rotina: as tarefas vencidas (ou todas, com forcar), uma de cada vez, em ordem de prioridade.
    Devolve {rodou: [...], pulada_por: motivo|None} ou {ocupada: True} se outra volta está rodando."""
    if not _TRAVA.acquire(blocking=esperar_trava, timeout=-1 if not esperar_trava else 3600):
        return {"ocupada": True, "em_andamento": dict(_EM_ANDAMENTO)}
    try:
        _EM_ANDAMENTO["tudo"] = bool(forcar and not so)
        feitos, pulada_por = [], None
        agora = _agora()
        lista = [t for t in tarefas() if (so is None or t.chave == so)]
        for i, t in enumerate(lista):
            fora = _site_fora()
            if fora:
                pulada_por = fora
                con = connect()
                try:
                    for r in lista[i:]:
                        _gravar(con, r.chave, ultima_tentativa=_iso(agora), resultado="pulada", mensagem=fora[:160])
                finally:
                    con.close()
                registrar(logging.INFO, "sinc_pulada", "Volta da sincronização interrompida: site sem responder", restantes=len(lista) - i)
                break
            if not forcar:
                con = connect()
                try:
                    if not _venceu(t, con, agora):
                        continue
                finally:
                    con.close()
            feitos.append(_rodar_uma(t, forcar))
        return {"rodou": feitos, "pulada_por": pulada_por}
    finally:
        _EM_ANDAMENTO["tudo"] = False
        _TRAVA.release()


def disparar_em_segundo_plano(forcar: bool = True, so: str | None = None) -> dict:
    """'Sincronizar tudo agora' / 'Rodar agora' de Máquinas: começa em segundo plano (espera a volta que estiver rodando)."""
    if so and not tarefa(so):
        return {"erro": "tarefa desconhecida"}
    th = threading.Thread(target=volta, kwargs={"forcar": forcar, "so": so, "esperar_trava": True}, daemon=True,
                          name=f"sinc-{so or 'tudo'}")
    th.start()
    return {"comecou": True, "tarefa": so or "tudo"}


def situacao() -> dict:
    """Para Máquinas: uma linha por tarefa e o estado do portão do site."""
    con = connect()
    try:
        linhas = []
        for t in tarefas():
            e = _estado(con, t.chave)
            linhas.append({"chave": t.chave, "nome": t.nome, "ritmo": t.descreve_ritmo(con), "prioridade": t.prioridade,
                           "ultima_execucao": e.get("ultima_execucao"), "resultado": e.get("resultado"),
                           "duracao_ms": e.get("duracao_ms"), "mensagem": e.get("mensagem") or "", "proxima": e.get("proxima"),
                           "rodando": _EM_ANDAMENTO.get("tarefa") == t.chave})
        try:
            from . import portao_site
            portao = portao_site.estado()
        except Exception:  # noqa: BLE001
            portao = {}
        return {"tarefas": linhas, "portao": portao, "ocupada": _TRAVA.locked(), "em_andamento": dict(_EM_ANDAMENTO),
                "verifica_s": VERIFICA_S}
    finally:
        con.close()


async def rotina() -> None:
    """A rotina única (substitui as rotinas separadas que falavam com o site). Confere a cada minuto; nunca derruba o painel."""
    import asyncio
    await asyncio.sleep(45)
    while True:
        try:
            await asyncio.to_thread(volta)
        except Exception as e:  # noqa: BLE001
            registrar(logging.ERROR, "sinc_rotina", "Falha na rotina de sincronização", erro_tipo=type(e).__name__)
        await asyncio.sleep(VERIFICA_S)
