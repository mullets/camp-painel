"""CAMP Acervos — API do painel."""
import json
import re
import logging
import time
import uuid
from datetime import datetime
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from . import auth
from .rede import exigir_estacao, ip_do_cliente
from .db import connect, init_db, aplicar_migracoes
from .log_tecnico import configurar as configurar_logs, registrar as log_registrar
from .rotas_admin import router as rotas_admin
from .rotas_auth import router as rotas_auth
from .rotas_fundos import router as rotas_fundos
from .rotas_gestao import router as rotas_gestao
from .rotas_operacao import router as rotas_operacao
from .rotas_projetos import router as rotas_projetos
from .rotas_itens import router as rotas_itens
from .rotas_importacao import router as rotas_importacao
from .guia_publicacao import router as guia_publicacao
from .rotas_qnap import router as rotas_qnap
from .rotas_hoje import router as rotas_hoje
from .rotas_uso import router as rotas_uso
from .rotas_lgpd import router as rotas_lgpd
from .estacao_eventos import router as rotas_estacao_eventos
from .reidentificar import router as rotas_reidentificar
from .legado import router as rotas_legado
from .rotas_site import router as rotas_site

FRONT = Path(__file__).resolve().parents[2] / "frontend" / "index.html"

app = FastAPI(title="CAMP Acervos", version="0.2.0", docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(rotas_auth)
app.include_router(rotas_admin)
app.include_router(rotas_site)
app.include_router(rotas_fundos)
from .originais import router as rotas_originais   # CAMP-ENTREGA: arquivos originais (TIFF/JPG) do projeto; antes das rotas genéricas de projeto
app.include_router(rotas_originais)
from .organizar_projeto import router as rotas_organizar_projeto   # CAMP-PROJETO: ordem pelo nome, PDF dos TIFF, onde estão as folhas (antes das rotas genéricas de projeto)
app.include_router(rotas_organizar_projeto)
app.include_router(rotas_projetos)
app.include_router(rotas_itens)
app.include_router(rotas_importacao)
app.include_router(guia_publicacao)
app.include_router(rotas_qnap)
app.include_router(rotas_hoje)
app.include_router(rotas_uso)
from .rotas_decisoes import router as rotas_decisoes
app.include_router(rotas_decisoes)
from .rotas_revisao import router as rotas_revisao
app.include_router(rotas_revisao)
from .rotas_publicar_tudo import router as rotas_publicar_tudo
app.include_router(rotas_publicar_tudo)
from .rotas_mesclar import router as rotas_mesclar
from .copiar import router as rotas_copiar   # 15/11/2026: copiar folhas para outro projeto (com projeto novo na hora)
app.include_router(rotas_copiar)
app.include_router(rotas_mesclar)
from .rotas_consenso import router as rotas_consenso
app.include_router(rotas_consenso)
from .rotas_qualidade import router as rotas_qualidade
app.include_router(rotas_qualidade)
from .rotas_releitura import router as rotas_releitura
app.include_router(rotas_releitura)
from .rotas_pedidos import router as rotas_pedidos   # Sobras #12: antes de rotas_operacao (/solicitacoes/metricas)
app.include_router(rotas_pedidos)
from .inscricoes import router as rotas_inscricoes   # 02/11/2026: inscrições da Residência (contrato 1.6)
app.include_router(rotas_inscricoes)
from .amigos import router as rotas_amigos   # 18/11/2026: Amigos da CAMP (contrato 1.11)
app.include_router(rotas_amigos)
from .ingressos import router as rotas_ingressos   # CAMP-INGRESSOS 19/11/2026: ingressos da visita guiada (contrato 1.18)
app.include_router(rotas_ingressos)
from .cobrancas import router as rotas_cobrancas   # CAMP-COB 19/11/2026: cobranças avulsas pelo Mercado Pago (contrato 1.19)
app.include_router(rotas_cobrancas)
from .pesquisa import router as rotas_pesquisa   # CAMP-PESQUISA 29/11/2026: pesquisa de público da visita (Tally → site → painel, contrato 1.40)
app.include_router(rotas_pesquisa)
from .pesquisa_acervo import router as rotas_pesquisa_acervo   # CAMP-PESQUISA-ACERVO 29/11/2026: pesquisa do acervo online (quem baixou; contrato 1.42)
app.include_router(rotas_pesquisa_acervo)
from .vouchers import router as rotas_vouchers   # CAMP-VOUCHER 29/11/2026: vouchers de desconto (campanhas e códigos de uso único; contrato 1.41)
app.include_router(rotas_vouchers)
from .doacoes_acervo import router as rotas_doacoes_acervo   # CAMP-DOA-ACERVO 20/11/2026: intenções de doação de acervo do site (contrato 1.20)
app.include_router(rotas_doacoes_acervo)
from .patrocinios import router as rotas_patrocinios   # CAMP-PAT-EMPRESA 23/11/2026: patrocínio de empresas pelo site (contrato 1.31)
app.include_router(rotas_patrocinios)
from .producoes import router as rotas_producoes   # CAMP-PRODUCOES 02/12/2026: Casas para produções (pedidos e fichas das casas; contrato 1.43)
app.include_router(rotas_producoes)
from .financeiro import router as rotas_financeiro   # CAMP-FIN 24/11/2026: Financeiro (receitas para o contador; conta do Mercado Pago pelo site, contrato 1.33)
app.include_router(rotas_financeiro)
from .despesas import router as rotas_despesas   # CAMP-FIN 24/11/2026: despesas (saídas do Mercado Pago, OFX, à mão; comprovantes)
app.include_router(rotas_despesas)
from .notas_fiscais import router as rotas_notas_fiscais   # CAMP-FIN 24/11/2026: pedir nota fiscal ao fornecedor (SMTP do painel ou texto/WhatsApp)
app.include_router(rotas_notas_fiscais)
from .dre import router as rotas_dre   # CAMP-FIN 24/11/2026: DRE gerencial (regime de caixa; não substitui a demonstração do contador)
app.include_router(rotas_dre)
from .financeiro_ia import router as rotas_financeiro_ia   # CAMP-FIN 24/11/2026: inteligência do Financeiro (sugestões explicáveis, alertas, projeção, busca)
app.include_router(rotas_financeiro_ia)
from .rouanet import router as rotas_rouanet   # CAMP-ROUANET 24/11/2026: orçamento do projeto incentivado e notas da CAMP para o projeto
app.include_router(rotas_rouanet)
from .contas_fixas import router as rotas_contas_fixas   # CAMP-FIN 24/11/2026: contas fixas (aluguel, salários, INSS, internet…; só admin e master)
app.include_router(rotas_contas_fixas)
from .doacoes_central import router as rotas_doacoes_central   # CAMP-DOA-CENTRAL 21/11/2026: tarefas, arquivos e contrato assinado de cada doação
app.include_router(rotas_doacoes_central)
from .emails_enviados import router as rotas_emails   # CAMP-EMAIL 18/11/2026: E-mails enviados (todos os canais; contrato 1.14)
app.include_router(rotas_emails)
from .emails_site import router as rotas_emails_site   # CAMP-SENDER 20/11/2026: E-mails do site (todos os modelos TR, IDs, teste; contrato 1.23)
app.include_router(rotas_emails_site)
from .rotas_entrega import router as rotas_entrega   # 01/11/2026: página pública de download do pedido entregue por e-mail
app.include_router(rotas_entrega)
from .contatos_emkt import router as rotas_contatos_emkt   # 03/11/2026: quem aceitou receber e-mails da CAMP → CSV para o Sender.net
app.include_router(rotas_contatos_emkt)
from .rotas_visitas import router as rotas_visitas   # 03/11/2026: visitas ao site com histórico (GA4 + Search Console)
app.include_router(rotas_visitas)
app.include_router(rotas_operacao)
app.include_router(rotas_gestao)
from .rotas_planilha import router as rotas_planilha
app.include_router(rotas_planilha)
from .exportacao import router as rotas_exportacao
app.include_router(rotas_exportacao)
from .rotas_emprestimos import router as rotas_emprestimos
app.include_router(rotas_emprestimos)
from .rotas_relatorios import router as rotas_relatorios
app.include_router(rotas_relatorios)
app.include_router(rotas_lgpd)
app.include_router(rotas_estacao_eventos)
app.include_router(rotas_reidentificar)
app.include_router(rotas_legado)
from .rotas_estante import router as rotas_estante
app.include_router(rotas_estante)
from .parceiros import router as rotas_parceiros
app.include_router(rotas_parceiros)
from .duplicatas import router as rotas_duplicatas
app.include_router(rotas_duplicatas)
from .projetos_duplicados import router as rotas_projetos_duplicados   # UX-29
app.include_router(rotas_projetos_duplicados)
from .dados_foto import router as rotas_dados_foto
app.include_router(rotas_dados_foto)
from .folhas_enviadas import router as rotas_folhas_enviadas
app.include_router(rotas_folhas_enviadas)
from .destino_auto import router as rotas_destino_auto   # UX-43
app.include_router(rotas_destino_auto)
from .titulos_pasta import router as rotas_titulos_pasta   # UX-67
app.include_router(rotas_titulos_pasta)
from .rotas_clima import router as rotas_clima   # clima das salas (sensores Tuya)
app.include_router(rotas_clima)
from .home_trabalho import router as rotas_home_trabalho   # CAMP-HOME-UX: responsável, meta da semana e conquistas da Home
app.include_router(rotas_home_trabalho)
from .problemas_rapido import router as rotas_problemas_rapido   # CAMP-PROB-RAPIDO: decisões rápidas na lista (antes da Central: /api/problemas/{eid})
app.include_router(rotas_problemas_rapido)
from .bloqueio_folha import router as rotas_bloqueio_folha   # CAMP-BLOQUEIO: motivo do bloqueio em frase e decisão na própria folha
app.include_router(rotas_bloqueio_folha)
from .central_problemas import router as rotas_central_problemas   # CAMP-PROB-UX: Central de Problemas
app.include_router(rotas_central_problemas)
from .projetos_camp import router as rotas_projetos_camp   # CAMP-PROJ: Projetos da CAMP (projetos institucionais: Rouanet, editais, patrocínios)
app.include_router(rotas_projetos_camp)


@app.on_event("startup")
async def _startup() -> None:
    configurar_logs()
    log_registrar(logging.INFO, "app_start", "Inicializando CAMP Painel")
    init_db()
    aplicar_migracoes()
    try:                                     # CAMP-122 (P1): lote que ficou em "erro" só por aviso [Minor] do exiftool (ex.: F026-P0009) sai do vermelho
        from .avisos_cv import curar_lotes, reclassificar_menores
        from .db import connect as _c
        _con = _c(); curar_lotes(_con); reclassificar_menores(_con); _con.commit(); _con.close()   # UX-63: [Minor] gravado como bloqueio vira aviso
    except Exception:  # noqa: BLE001  (nunca impede o painel de subir)
        pass
    import asyncio
    asyncio.create_task(_sincronizacao_periodica())
    asyncio.create_task(_coleta_qnap_periodica())
    asyncio.create_task(_coleta_uso_periodica())
    asyncio.create_task(_coleta_visitas_periodica())
    asyncio.create_task(_alertas_periodicos())
    asyncio.create_task(_lgpd_periodica())
    asyncio.create_task(_reconciliacao_noturna())
    asyncio.create_task(_coleta_pedidos_site_periodica())
    asyncio.create_task(_fila_correcao_site_periodica())
    asyncio.create_task(_resumo_diario_periodico())
    asyncio.create_task(_retrato_qualidade_periodico())   # Tarefas de hoje: retrato do índice a cada hora
    asyncio.create_task(_aquecer_sondas())                # UX-12: a 1ª abertura de Máquinas já encontra as estações medidas
    asyncio.create_task(_coleta_clima_periodica())        # clima das salas (sensores Tuya); clima.coleta_min = 0 (padrão) desliga
    asyncio.create_task(_site_agora_periodica())          # tablet de parede: pessoas no site agora; parede.site_agora_min = 0 (padrão) desliga


async def _aquecer_sondas() -> None:
    """UX-12: mede estações, QNAP e site uma vez logo depois de subir (em segundo plano); dali em diante /api/estacoes
    serve do cache e renova sozinho quando a medição vence."""
    import asyncio
    await asyncio.sleep(3)
    try:
        from .rotas_gestao import estacoes
        await asyncio.to_thread(estacoes, 0, {"papel": "leitura", "email": "sistema"})
    except Exception:  # noqa: BLE001  (nunca impede o painel de subir)
        pass


async def _fila_correcao_site_periodica() -> None:
    """REF-006: retoma correções locais que o WordPress não confirmou.

    Só trabalha na fila SQLite; nenhuma varredura de QNAP nem chamada de rede
    dentro de uma requisição. A flag já existente de envio automático continua
    controlando a execução.
    """
    import asyncio
    from .fila_correcao_site import executar_pendentes
    await asyncio.sleep(75)
    while True:
        try:
            resultado = await asyncio.to_thread(executar_pendentes)
            if resultado.get("falhas"):
                log_registrar(logging.WARNING, "site_correcao_retry",
                              "Correções ao site ainda pendentes", quantidade=len(resultado["falhas"]))
        except Exception as e:  # noqa: BLE001
            log_registrar(logging.ERROR, "site_correcao_retry",
                          "Falha na fila de correções", erro_tipo=type(e).__name__)
        await asyncio.sleep(120)


async def _coleta_pedidos_site_periodica() -> None:
    """CAMP-013: busca no site os pedidos e correções (e, junto, reenvia os redirecionamentos pendentes, CAMP-014) a cada site.coleta_pedidos_min (padrão 10; 0 desliga)."""
    import asyncio
    from . import coletor_pedidos_site as cp
    await asyncio.sleep(45)
    while True:
        minutos = 10
        try:
            con = connect()
            minutos = cp._minutos(con)
            con.close()
            if minutos > 0:
                await asyncio.to_thread(cp.coletar)
                try:
                    from . import inscricoes   # 02/11/2026 (contrato 1.6): separada dos pedidos; nunca levanta
                    await asyncio.to_thread(inscricoes.coletar)
                except Exception:  # noqa: BLE001
                    pass
                try:
                    from . import redir_site
                    await asyncio.to_thread(redir_site.enviar_pendentes)
                except ImportError:
                    pass
                try:            # 15/11: registros antigos de folhas movidas que ainda estão públicos no site (nunca levanta)
                    from . import mover_site
                    await asyncio.to_thread(mover_site.esconder_pendentes)
                except ImportError:
                    pass
            try:                # 18/11/2026: Amigos da CAMP (contrato 1.11), no ritmo próprio (amigos.coleta_min; nunca levanta)
                from . import amigos
                await asyncio.to_thread(amigos.rodada)
            except Exception:  # noqa: BLE001
                pass
            try:                # 18/11/2026: quem aceita e-mails da CAMP e a situação no Sender (contrato 1.15; emkt.coleta_min; nunca levanta)
                from . import contatos_emkt
                await asyncio.to_thread(contatos_emkt.rodada)
            except Exception:  # noqa: BLE001
                pass
            try:                # CAMP-INGRESSOS: ingressos da visita guiada (contrato 1.18), no ritmo próprio (ingressos.coleta_min; nunca levanta)
                from . import ingressos
                await asyncio.to_thread(ingressos.rodada)
            except Exception:  # noqa: BLE001
                pass
            try:                # CAMP-COB: situação das cobranças avulsas (contrato 1.19), no ritmo próprio (cobrancas.coleta_min; nunca levanta)
                from . import cobrancas
                await asyncio.to_thread(cobrancas.rodada)
            except Exception:  # noqa: BLE001
                pass
            try:                # CAMP-PESQUISA: respostas da pesquisa de público e convites (contrato 1.40; pesquisa.coleta_min; envio desligado por padrão; nunca levanta)
                from . import pesquisa
                await asyncio.to_thread(pesquisa.rodada)
            except Exception:  # noqa: BLE001
                pass
            try:                # CAMP-VOUCHER: manda ao site os códigos novos/cancelados (só o hash) e lê os usados (vouchers.coleta_min; nunca levanta)
                from . import vouchers
                await asyncio.to_thread(vouchers.rodada)
            except Exception:  # noqa: BLE001
                pass
            try:                # CAMP-DOA-ACERVO: intenções de doação de acervo (contrato 1.20), no ritmo próprio (doacoes_acervo.coleta_min; nunca levanta)
                from . import doacoes_acervo
                await asyncio.to_thread(doacoes_acervo.rodada)
            except Exception:  # noqa: BLE001
                pass
            try:                # CAMP-PAT-EMPRESA: propostas de patrocínio (contrato 1.31), no ritmo próprio (patrocinios.coleta_min; nunca levanta)
                from . import patrocinios
                await asyncio.to_thread(patrocinios.rodada)
            except Exception:  # noqa: BLE001
                pass
            try:                # CAMP-PRODUCOES: pedidos de Casas para produções (contrato 1.43), no ritmo próprio (producoes.coleta_min; nunca levanta)
                from . import producoes
                await asyncio.to_thread(producoes.rodada)
            except Exception:  # noqa: BLE001
                pass
            try:                # CAMP-FIN: pagamentos da conta do Mercado Pago (contrato 1.33), no ritmo próprio (financeiro.mp_coleta_min; nunca levanta)
                from . import financeiro
                await asyncio.to_thread(financeiro.rodada)
            except Exception:  # noqa: BLE001
                pass
            try:                # CAMP-EMAIL: e-mails que o site mandou (contrato 1.14), no ritmo próprio (emails.coleta_min; nunca levanta)
                from . import emails_enviados
                await asyncio.to_thread(emails_enviados.rodada)
            except Exception:  # noqa: BLE001
                pass
        except Exception as e:  # noqa: BLE001  (nunca derruba o painel)
            log_registrar(logging.ERROR, "coleta_pedidos_site", f"Falha no coletor de pedidos do site: {type(e).__name__}")
        await asyncio.sleep(max(1, minutos) * 60 if minutos > 0 else 300)


async def _reconciliacao_noturna() -> None:
    """CAMP-008: uma vez por noite (qnap.reconciliacao_hora), a varredura da raiz final recoloca na Fila o que o aviso do CV2 não trouxe."""
    import asyncio
    await asyncio.sleep(90)
    while True:
        try:
            def _tentar():
                from . import reconciliacao
                con = connect()
                try:
                    if reconciliacao.devido(con):
                        reconciliacao.rodar(con)
                finally:
                    con.close()
            await asyncio.to_thread(_tentar)
        except Exception as e:  # noqa: BLE001
            log_registrar(logging.ERROR, "qnap_reconciliacao", f"Falha na reconciliação noturna: {type(e).__name__}")
        await asyncio.sleep(600)


async def _lgpd_periodica() -> None:
    """CAMP-050: uma vez por dia, a rotina de guarda de 24 meses (lgpd.modo: simular por padrão) e a repetição do que o site não confirmou."""
    import asyncio
    await asyncio.sleep(120)
    while True:
        try:
            def _rodar():
                from . import lgpd
                con = connect()
                try:
                    if lgpd.precisa_rodar_hoje(con):
                        lgpd.rodar(con)
                    lgpd.repetir_pendentes(con)
                finally:
                    con.close()
            await asyncio.to_thread(_rodar)
        except Exception as e:  # noqa: BLE001
            log_registrar(logging.ERROR, "lgpd", f"Falha na rotina de LGPD: {type(e).__name__}")
        await asyncio.sleep(3600)


async def _resumo_diario_periodico() -> None:
    """Cartão 151: confere a cada 5 min se já são 18h e o resumo do dia ainda não saiu. Desligado por padrão
    (alertas.resumo_diario=0): nesse caso a conferência não faz nada. A regra (horário, uma vez por dia) fica em alertas.resumo_diario."""
    import asyncio
    from .alertas import resumo_diario
    await asyncio.sleep(120)
    while True:
        try:
            def _rodar():
                c2 = connect()
                try:
                    r = resumo_diario(c2)
                    if "motivo" not in r:
                        log_registrar(logging.INFO if r.get("enviado") else logging.WARNING, "resumo_diario",
                                      "Resumo do dia enviado" if r.get("enviado") else "Resumo do dia não saiu", para=r.get("para"), erro=r.get("erro"))
                    try:   # CAMP-PROJ: resumo diário dos Projetos da CAMP (desligado até alguém escolher quem recebe)
                        from .projetos_camp import resumo_email
                        rp = resumo_email(c2)
                        if "motivo" not in rp:
                            log_registrar(logging.INFO if rp.get("enviado") else logging.WARNING, "projetos_camp_email",
                                          "Resumo dos Projetos da CAMP enviado" if rp.get("enviado") else "Resumo dos Projetos da CAMP não saiu",
                                          enviados=rp.get("enviados"), erro=rp.get("erro"))
                    except Exception as e2:  # noqa: BLE001
                        log_registrar(logging.WARNING, "projetos_camp_email_falhou", str(e2)[:200])
                    try:   # CAMP-PESQUISA: resumo diário e alertas de nota baixa da pesquisa de público (desligado sem destinatários)
                        from .pesquisa import avisos_periodicos
                        avisos_periodicos(c2)
                    except Exception as e3:  # noqa: BLE001
                        log_registrar(logging.WARNING, "pesquisa_avisos_falhou", type(e3).__name__)
                finally:
                    c2.close()
            await asyncio.to_thread(_rodar)
        except Exception as e:  # noqa: BLE001
            log_registrar(logging.WARNING, "resumo_diario_falhou", str(e)[:200])
        await asyncio.sleep(300)


async def _retrato_qualidade_periodico() -> None:
    """Dashboard Tarefas de hoje: grava o retrato do índice de qualidade de hoje a cada hora (mesmo que ninguém abra o painel), para a seta da tendência."""
    import asyncio
    from .qualidade_base import gravar_retrato
    await asyncio.sleep(120)
    while True:
        def _rodar():
            c2 = connect()
            try:
                gravar_retrato(c2)
            finally:
                c2.close()
        try:
            await asyncio.to_thread(_rodar)
        except Exception as e:  # noqa: BLE001
            log_registrar(logging.WARNING, "retrato_qualidade_falhou", str(e)[:200])
        await asyncio.sleep(3600)


async def _alertas_periodicos() -> None:
    """Cartão 151: confere os alertas críticos a cada 'avisos.intervalo_min' minutos (0 desliga) e manda e-mail quando um assunto muda de estado."""
    import asyncio
    from .alertas import verificar
    await asyncio.sleep(90)
    while True:
        minutos = 5
        try:
            con = connect()
            try:
                r = con.execute("SELECT valor FROM configuracao WHERE chave='avisos.intervalo_min'").fetchone()
                minutos = int((r[0] if r else "5") or 0)
                if minutos > 0:
                    def _rodar():
                        c2 = connect()
                        try:
                            verificar(c2)
                        finally:
                            c2.close()
                    await asyncio.to_thread(_rodar)
            finally:
                con.close()
        except Exception as e:  # noqa: BLE001
            log_registrar(logging.WARNING, "alertas_falhou", str(e)[:200])
        await asyncio.sleep(max(1, minutos or 5) * 60)


async def _sincronizacao_periodica() -> None:
    """Site -> painel a cada N minutos (configuracao 'sync.intervalo_min'; 0 desliga), contados do FIM da última sincronização
    (automática ou manual). Uma por vez (a manual entra na que está rodando) e adiada durante publicação/envio ao site."""
    import asyncio
    from .sincronizador import passo_automatico
    await asyncio.sleep(60)
    while True:
        try:
            r = await asyncio.to_thread(passo_automatico)
            if r["acao"] == "adiada":
                log_registrar(logging.INFO, "sync_adiada", "Sincronização automática adiada", motivo=r.get("motivo"))
            elif r["acao"] == "rodou":
                log_registrar(logging.INFO, "sync_end", "Sincronização automática concluída", tarefa_id=r.get("tarefa_id"),
                              intervalo_min=r.get("intervalo_min"))
            espera = float(r.get("espera_s") or 60)
        except Exception as e:  # noqa: BLE001
            log_registrar(logging.ERROR, "sync_exception", "Falha inesperada na sincronização automática",
                          erro_tipo=type(e).__name__, exc_info=True)
            espera = 300
        await asyncio.sleep(max(1.0, espera))


def _rota_log(caminho: str) -> str:
    """O caminho para o log técnico, sem o código do link de entrega (/entrega/<token>: quem lê o log não baixa o pedido de ninguém)."""
    if caminho.startswith("/entrega/"):
        partes = caminho.split("/")
        if len(partes) > 2:
            partes[2] = "***"
        return "/".join(partes)
    return caminho


class _SemCodigoDeEntrega(logging.Filter):
    """O log de acesso do uvicorn (journal do serviço) também não guarda o código do link de entrega."""
    def filter(self, rec: logging.LogRecord) -> bool:
        a = rec.args
        if isinstance(a, tuple) and len(a) >= 3 and isinstance(a[2], str) and a[2].startswith("/entrega/"):
            rec.args = a[:2] + (_rota_log(a[2].split("?", 1)[0]),) + a[3:]
        return True


logging.getLogger("uvicorn.access").addFilter(_SemCodigoDeEntrega())


@app.middleware("http")
async def cabecalhos_seguranca(request: Request, call_next):
    request_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
    inicio = time.perf_counter()
    ip = ip_do_cliente(request)
    try:
        resp = await call_next(request)
    except Exception as e:
        duracao = round((time.perf_counter() - inicio) * 1000)
        log_registrar(logging.ERROR, "http_exception", f"{request.method} {_rota_log(request.url.path)} falhou",
                      request_id=request_id, metodo=request.method, rota=_rota_log(request.url.path), ip=ip,
                      duracao_ms=duracao, erro_tipo=type(e).__name__, exc_info=True)
        raise
    duracao = round((time.perf_counter() - inicio) * 1000)
    nivel = logging.WARNING if resp.status_code >= 400 else logging.INFO
    log_registrar(nivel, "http_request", f"{request.method} {_rota_log(request.url.path)} {resp.status_code}",
                  request_id=request_id, metodo=request.method, rota=_rota_log(request.url.path), ip=ip,
                  status=resp.status_code, duracao_ms=duracao)
    resp.headers["X-Request-ID"] = request_id
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers.setdefault("X-Frame-Options", "DENY")   # uma rota pode pedir SAMEORIGIN (a prévia do comprovante no painel)
    resp.headers["Referrer-Policy"] = "same-origin"
    resp.headers["Permissions-Policy"] = "camera=(self), geolocation=()"
    # A API NUNCA fica em cache (dado velho na tela já foi problema), salvo quando a PRÓPRIA rota declara (hoje: a prévia privada de uma folha do QNAP).
    if "Cache-Control" not in resp.headers:
        resp.headers["Cache-Control"] = "no-store" if request.url.path.startswith("/api/") else "no-cache"
    return resp


@app.exception_handler(HTTPException)
async def _http_exc(request: Request, exc: HTTPException):
    return JSONResponse({"erro": exc.detail}, status_code=exc.status_code)


_ROTULO_CAMPO_INVALIDO = {"ano_folha": "Ano da folha", "ano": "Ano", "ano_fim": "Ano final", "graus": "Giro", "estado": "Estado"}
_EXPLICA_INVALIDO = {"int_parsing": "use só números inteiros (ex.: 1972)", "int_type": "use só números inteiros (ex.: 1972)",
                     "string_type": "tem de ser texto", "missing": "falta preencher", "bool_parsing": "tem de ser sim ou não"}


@app.exception_handler(RequestValidationError)
async def _validacao_exc(request: Request, exc: RequestValidationError):
    """Sírio, 19/10: dado inválido (ex.: ano "1958/59") voltava só com `detail` em inglês e a tela mostrava "Unprocessable Entity".
    Agora vem também `erro`, em português, com o nome do campo; `detail` continua igual para quem já o lia."""
    partes = []
    for e in exc.errors()[:3]:
        campo = next((str(x) for x in reversed(e.get("loc") or ()) if not isinstance(x, int) and x not in ("body", "query", "path")), "")
        partes.append(f"{_ROTULO_CAMPO_INVALIDO.get(campo, campo or 'Dado')}: {_EXPLICA_INVALIDO.get(e.get('type'), 'valor inválido')}")
    return JSONResponse({"erro": "; ".join(partes) or "Dado inválido", "detail": jsonable_encoder(exc.errors())}, status_code=422)


def _ler_versao() -> dict:
    """19/10: versão legível ("de 19/10 às 15:17" + o título da última mudança), não só o hash. Lida UMA vez, na subida
    do serviço (o atualizar.sh reinicia depois de baixar o main), direto do git; sem git, cai no VERSION de sempre."""
    import subprocess
    raiz = Path(__file__).resolve().parents[2]
    info = {"versao": "dev", "hash": None, "data": None, "assunto": None, "no_ar_desde": datetime.now().astimezone().isoformat(timespec="seconds")}
    try:
        out = subprocess.run(["git", "-C", str(raiz), "log", "-1", "--format=%h%x1f%cI%x1f%s"], capture_output=True, text=True, timeout=5).stdout.strip()
        h, data, assunto = out.split("\x1f", 2)
        info.update(hash=h, data=data, assunto=assunto[:140])
    except Exception:
        pass
    v = Path(__file__).resolve().parents[1] / "VERSION"
    if v.exists():
        info["versao"] = v.read_text().strip()
    elif info["hash"]:
        info["versao"] = f"{info['hash']} {info['data'][:10]}"
    return info


_VERSAO = _ler_versao()


@app.get("/api/versao")
def versao() -> dict:
    return _VERSAO


@app.get("/", include_in_schema=False)
def painel() -> FileResponse:
    # a página em si é pública (só HTML); todo dado vem da API, que exige sessão
    return FileResponse(FRONT)


@app.get("/api/fundos")
def listar_fundos(u: dict = Depends(auth.exige("leitura"))) -> list[dict]:
    con = connect()
    rows = con.execute("SELECT * FROM fundo WHERE ativo = 1 ORDER BY codigo").fetchall()
    con.close()
    return [dict(r) for r in rows]


@app.get("/api/fundos/proximo")
def proximo_fundo(u: dict = Depends(auth.exige("admin"))) -> dict:
    from .rotas_fundos import proximo_codigo   # a mesma regra do cadastro (e do fundo criado pela doação recebida)
    con = connect()
    codigo = proximo_codigo(con)
    con.close()
    return {"codigo": codigo}


@app.get("/api/fundos/{codigo}")
def obter_fundo(codigo: str, u: dict = Depends(auth.exige("leitura"))) -> dict:
    con = connect()
    row = con.execute("SELECT * FROM fundo WHERE codigo = ?", (codigo,)).fetchone()
    con.close()
    if not row:
        raise HTTPException(404, f"Fundo {codigo} não existe")
    return dict(row)


@app.get("/api/fundos.json")
def fundos_json(request: Request) -> dict:
    """Lido pela estação Contex, que não tem login. Só responde para a rede local."""
    exigir_estacao(request)
    from . import legado
    legado.registrar_uso("fundos_json", request.headers.get("user-agent", ""))
    if not legado.ligado_agora("fundos_json"):       # CAMP-024: desligado por configuração (legado.fundos_json = 0)
        raise HTTPException(410, "fundos.json foi aposentado: atualize a estação (ela lê /api/estacoes/contexto).")
    con = connect()
    dados = json.loads(con.execute("SELECT fundos FROM v_fundos_json").fetchone()[0] or "[]")
    aut = autoridade_fundos(con, [f["codigo"] for f in dados])
    con.close()
    return {"fundos": [{**f, "autoridade": aut.get(f["codigo"])} for f in dados]}


def autoridade_fundos(con, codigos: list[str]) -> dict:
    """CV2 §4.4: quem pode assinar as folhas de cada fundo. Titular (produtor/titular), coautores (colaborador),
    com as grafias do carimbo e o período de atuação; mais as autorias registradas nos projetos (B4).
    Folha com arquiteto lido fora disso = autoria divergente."""
    out = {c: {"periodo": None, "titulares": [], "coautores": [], "autorias_de_projeto": []} for c in codigos}
    if not codigos:
        return out
    marc = ",".join("?" * len(codigos))
    for f in con.execute(f"SELECT codigo, data_inicio, data_fim FROM fundo WHERE codigo IN ({marc})", codigos):
        if f["data_inicio"] or f["data_fim"]:
            out[f["codigo"]]["periodo"] = {"inicio": f["data_inicio"], "fim": f["data_fim"]}
    for r in con.execute(f"""SELECT fa.fundo_codigo, fa.papel, fa.inicio, fa.fim, a.id, a.forma_autorizada, a.existencia_inicio, a.existencia_fim,
                                    (SELECT GROUP_CONCAT(forma, '|') FROM agente_forma_variante v WHERE v.agente_id=a.id) AS formas
                               FROM fundo_agente fa JOIN agente a ON a.id=fa.agente_id
                              WHERE fa.fundo_codigo IN ({marc}) ORDER BY fa.fundo_codigo, a.forma_autorizada""", codigos):
        pessoa = {"id": r["id"], "nome": r["forma_autorizada"], "grafias": [x for x in (r["formas"] or "").split("|") if x],
                  "inicio": r["inicio"] or r["existencia_inicio"], "fim": r["fim"] or r["existencia_fim"], "papel": r["papel"]}
        if r["papel"] in ("produtor", "titular"):
            out[r["fundo_codigo"]]["titulares"].append(pessoa)
        elif r["papel"] == "colaborador":
            out[r["fundo_codigo"]]["coautores"].append(pessoa)
    for r in con.execute(f"SELECT fundo_codigo, codigo, autoria, papel_no_projeto FROM projeto WHERE fundo_codigo IN ({marc}) AND TRIM(COALESCE(autoria,''))<>''", codigos):
        out[r["fundo_codigo"]]["autorias_de_projeto"].append({"projeto": r["codigo"], "autores": [x.strip() for x in r["autoria"].split(";") if x.strip()],
                                                              "papel_do_titular": r["papel_no_projeto"]})
    return out


def _ano(v) -> int | None:
    m = re.match(r"\s*(\d{4})", str(v)) if v not in (None, "") else None
    return int(m.group(1)) if m else None


def _coautores_e_periodo(aut: dict | None) -> dict:
    """Contrato C4: no topo de cada fundo, `coautores` (lista de nomes) e `periodo_atuacao` {de, ate} (anos; null se não houver)."""
    aut = aut or {}
    per = aut.get("periodo") or {}
    return {"coautores": [c["nome"] for c in aut.get("coautores", []) if c.get("nome")],
            "periodo_atuacao": {"de": _ano(per.get("inicio")), "ate": _ano(per.get("fim"))}}


def _exigir_rede_local(request: Request) -> str:
    """Endpoints das estações: sem login; ver app/rede.py (LAN verdadeira ou token)."""
    return exigir_estacao(request)


@app.get("/api/estacoes/contexto")
def contexto_estacoes(request: Request, fundo: str | None = None) -> dict:
    """Fonte única para fundos e numeração de projetos usada pelas estações.

    Sem `fundo`, devolve os fundos ativos com último/próximo P. Com `fundo`,
    inclui também os projetos existentes daquele fundo para seleção na estação.
    """
    _exigir_rede_local(request)
    con = connect()
    fundos = [dict(r) for r in con.execute("""
        SELECT f.codigo AS codigo_fundo, f.sigla AS prefixo, f.titulo AS nome,
               CASE WHEN COALESCE(MAX(n.numero), 0) = 0 THEN NULL
                    ELSE printf('P%04d', MAX(n.numero)) END AS ultimo_projeto,
               v.proximo AS proximo_projeto
          FROM fundo f
          LEFT JOIN numero_p n ON n.fundo_codigo=f.codigo
          LEFT JOIN v_proximo_p v ON v.fundo_codigo=f.codigo
         WHERE f.ativo=1 AND f.sigla IS NOT NULL
         GROUP BY f.codigo, f.sigla, f.titulo, v.proximo
         ORDER BY f.codigo
    """).fetchall()]
    aut = autoridade_fundos(con, [f["codigo_fundo"] for f in fundos])   # CV2 §4.4: titular, coautores e período de cada fundo
    for f in fundos:
        f["autoridade"] = aut.get(f["codigo_fundo"])
        f.update(_coautores_e_periodo(f["autoridade"]))
    resposta = {"fundos": fundos}
    # Operadores: só NOMES (sem e-mail/papel) para a estação mostrar "Quem está
    # operando?". As estações não fazem login; o nome é só identificação.
    resposta["operadores"] = [dict(r) for r in con.execute("""
        SELECT id, nome FROM usuario
         WHERE ativo=1 AND papel IN ('master', 'admin', 'operador') AND TRIM(COALESCE(nome, '')) <> ''
         ORDER BY nome COLLATE NOCASE
    """).fetchall()]
    if fundo:
        if not any(f["codigo_fundo"] == fundo for f in fundos):
            con.close()
            raise HTTPException(404, f"Fundo {fundo} não existe ou está inativo")
        resposta["projetos"] = [dict(r) for r in con.execute("""
            SELECT codigo, printf('P%04d', numero) AS numero_projeto, titulo AS projeto,
                   ano, cidade, identificacao_original,
                   -- último D já catalogado: a estação continua a numeração de um projeto existente
                   (SELECT MAX(i.sequencial) FROM item i WHERE i.projeto_codigo = projeto.codigo) AS maior_d
              FROM projeto
             WHERE fundo_codigo=?
             ORDER BY numero
        """, (fundo,)).fetchall()]
        from .retirados import maiores_por_projeto          # CAMP-DUP: o D de uma folha retirada nunca é reusado pela estação
        ret = maiores_por_projeto(con)
        for p_ in resposta["projetos"]:
            if ret.get(p_["codigo"], 0) > (p_["maior_d"] or 0):
                p_["maior_d"] = ret[p_["codigo"]]
    con.close()
    return resposta


class ReservaProjetoEstacao(BaseModel):
    fundo_codigo: str
    titulo: str
    ano: int = 0
    cidade: str | None = None
    identificacao_original: str | None = None
    operador: str | None = None        # nome informado na estação (sem login)
    chave_reserva: str | None = None   # uuid gerado pela estação: repetir a chamada não cria outro projeto
    confirmar_novo: bool = False       # a estação já mostrou os projetos parecidos à pessoa e ela escolheu criar um NOVO: pula a verificação
    proximo_p_local: str | None = None  # CV2: maior P que já existe em pastas do acervo + 1 (o número nunca se reusa)
    # Contrato 2.2 (auditoria F026): o CV2 casou o CARIMBO com a base do fundo e achou 2+ projetos possíveis
    # (ou obras diferentes no mesmo endereço). Com `candidatos`, o painel NÃO cria projeto: pergunta a uma pessoa.
    candidatos: list[dict] | None = None
    carimbo: dict | None = None         # o que o carimbo diz: obra, local, cliente, identificadores, folhas
    numero_projeto: str | None = None   # o Mac já reservou este projeto (ex.: "P0060")…
    projeto_ja_existia: bool = False    # …e diz que ele já existe: o painel devolve esse, não cria outro
    p_estacao: str | None = None        # "P0060" lido do nome da pasta pela estação: só PISTA (contrato C2), nunca reaproveita sozinho


class HeartbeatEstacao(BaseModel):
    estacao_id: str
    tipo_estacao: str
    app: str
    versao: str | None = None
    hostname: str | None = None
    ip_local: str | None = None
    estado: str = "ocioso"
    fundo_codigo: str | None = None
    projeto_codigo: str | None = None
    operador: str | None = None
    ultimo_erro: str | None = None
    # Contrato do CAMP Vision 2 (docs/contrato-painel.md do campvision-new): `projeto` é o nome que ele usa para o projeto em curso;
    # o resto vira o `detalhe` do heartbeat (progresso, fila, hoje, montagens).
    projeto: str | None = None
    progresso: dict | None = None
    fila: int | None = None
    hoje: dict | None = None
    montagens: dict | None = None
    contrato: str | None = None          # versão do contrato que o CV2 fala (2.1+)
    quarentena: dict | None = None       # {arquivos, gb, ultima_replica, aviso} (cartão 149)
    detalhe: dict | None = None          # C3: texto livre do que a estação está fazendo vai em detalhe.situacao
    situacao: str | None = None          # atalho aceito: o mesmo que detalhe.situacao


def _detalhe_do_heartbeat(d, limite: int = 4000) -> str | None:
    """JSON do `detalhe` do heartbeat, sempre VÁLIDO: se passar do limite, tira os blocos maiores (nunca corta o texto no meio)."""
    det = {k: v for k, v in (("progresso", d.progresso), ("fila", d.fila), ("hoje", d.hoje), ("montagens", d.montagens),
                             ("contrato", d.contrato), ("quarentena", d.quarentena)) if v is not None}
    extra = d.detalhe if isinstance(d.detalhe, dict) else {}
    for k, v in extra.items():
        if k not in det and k != "situacao" and isinstance(k, str):
            det[k] = v
    if "alerta" in det:                       # CV2 2.4: lote incompleto (sem código de projeto para o /aviso) vira detalhe.alerta com estado 'erro'
        al = det["alerta"]
        al = al.get("mensagem") or al.get("texto") or json.dumps(al, ensure_ascii=False) if isinstance(al, dict) else al
        det["alerta"] = " ".join(str(al or "").split())[:300] or None
        if not det["alerta"]:
            det.pop("alerta")
    sit = " ".join(str(extra.get("situacao") or d.situacao or "").split())[:200]
    if sit:
        det["situacao"] = sit
    for k in ("montagens", "hoje", "quarentena", "progresso", "fila"):    # do mais pesado ao mais leve
        if len(json.dumps(det, ensure_ascii=False)) <= limite:
            break
        det.pop(k, None)
    while len(json.dumps(det, ensure_ascii=False)) > limite and len(det) > 1:
        det.pop(next(k for k in det if k not in ("situacao", "contrato", "alerta")), None)
    return json.dumps(det, ensure_ascii=False) if det else None


def candidatos_do_cv(con, fundo: str, candidatos: list[dict]) -> list[dict]:
    """Os candidatos que o CV2 achou pelo carimbo, no formato da janela 'Projeto parecido' (só códigos que existem no fundo)."""
    saida = []
    for c in candidatos[:8]:
        cod = str((c or {}).get("codigo") or "").strip().upper()
        p = con.execute("""SELECT p.codigo, p.titulo, p.ano, p.cidade, p.identificacao_original,
                                  (SELECT COUNT(*) FROM item i WHERE i.projeto_codigo=p.codigo) AS folhas
                             FROM projeto p WHERE p.codigo=? AND p.fundo_codigo=?""", (cod, fundo)).fetchone()
        if not p or any(x["codigo"] == p["codigo"] for x in saida):
            continue
        motivos = [str(m) for m in (c.get("motivos") or []) if m][:5] or ["o carimbo casa com este projeto"]
        saida.append({"codigo": p["codigo"], "titulo": p["titulo"], "ano": p["ano"] or None, "cidade": p["cidade"],
                      "identificacao_original": p["identificacao_original"], "folhas": p["folhas"],
                      "score": 0.9, "nivel": "provavel", "motivos": ["CAMP Vision: " + m for m in motivos]})
    return saida


_P_NA_FRENTE = re.compile(r"^\s*P(\d{4})\s*[-–—]")


def _projeto_do_numero(con, fundo: str, n: str) -> str | None:
    """Código do projeto F###-P#### deste fundo; se foi mesclado, segue para o destino. None se não existe."""
    codigo = f"{fundo}-P{n}"
    for _ in range(5):
        p = con.execute("SELECT codigo, mesclado_em FROM projeto WHERE codigo=? AND fundo_codigo=?", (codigo, fundo)).fetchone()
        if not p:
            return None
        if not p["mesclado_em"]:
            return p["codigo"]
        codigo = p["mesclado_em"]
    return None


def _projeto_ja_numerado(con, d) -> str | None:
    """Código do projeto que a reserva já indica: SÓ o número que a estação mandou COM projeto_ja_existia=true (contrato C2).
    O "P0060 - …" na frente do nome da pasta (ou `p_estacao`) é só PISTA: ver `_pista_de_p`. Só vale se o projeto existe NESTE fundo."""
    if d.projeto_ja_existia and d.numero_projeto:
        m = re.fullmatch(r"\s*(?:" + re.escape(d.fundo_codigo) + r"-)?P(\d{4})\s*", d.numero_projeto.upper())
        if m:
            return _projeto_do_numero(con, d.fundo_codigo, m.group(1))
    return None


def _pista_de_p(con, d) -> tuple[str | None, str]:
    """(projeto indicado pela pista "P" da estação, título sem o "P0060 - " da frente). A pista NÃO decide: abre a decisão "projeto parecido"."""
    numeros = []
    m = re.fullmatch(r"\s*(?:" + re.escape(d.fundo_codigo) + r"-)?P(\d{4})\s*", (d.p_estacao or "").upper())
    if m:
        numeros.append(m.group(1))
    titulo = d.titulo.strip()
    for texto in (titulo, d.identificacao_original):
        m = _P_NA_FRENTE.match(texto or "")
        if m:
            numeros.append(m.group(1))
    sem_p = _P_NA_FRENTE.sub("", titulo, count=1).strip() or titulo
    for n in numeros:
        cod = _projeto_do_numero(con, d.fundo_codigo, n)
        if cod:
            return cod, sem_p
    return None, sem_p


@app.post("/api/estacoes/projetos/reservar")
def reservar_projeto_estacao(d: ReservaProjetoEstacao, request: Request) -> dict:
    """Reserva e cria um projeto para a estação usando o contador autoritativo do painel."""
    ip = _exigir_rede_local(request)
    operador = " ".join((d.operador or "").split())[:80]
    ator = f"{operador} (estacao@{ip})" if operador else f"estacao@{ip}"
    chave = (d.chave_reserva or "").strip().lower()
    if chave and not (len(chave) == 32 and all(c in "0123456789abcdef" for c in chave)):
        chave = ""
    titulo = d.titulo.strip()
    if not titulo:
        raise HTTPException(400, "Nome do projeto é obrigatório")
    from .similaridade import nome_de_subpasta
    if nome_de_subpasta(titulo) and not _P_NA_FRENTE.match(titulo):
        raise HTTPException(422, f"“{titulo}” é nome de subpasta de arquivos (TIFF, JPG, fotografias…), não de uma obra: "
                                 "use a pasta do projeto (ex.: “P0060 - SESI — Marília - 1984”). Nenhum projeto foi criado.")
    if d.ano and not (1800 <= d.ano <= 2100):
        raise HTTPException(400, "Ano inválido (0 para sem data)")
    identificacao = (d.identificacao_original or "").strip() or None
    con = connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        if chave:
            # A estação repete a reserva quando a resposta se perde (timeout): devolve a mesma.
            ja = con.execute("SELECT projeto_codigo FROM reserva WHERE chave_reserva=?", (chave,)).fetchone()
            if ja:                                      # o projeto pode ter sido recodificado ou mesclado depois: segue para onde ele está
                cod = ja[0]
                for _ in range(5):
                    m_ = con.execute("SELECT mesclado_em FROM projeto WHERE codigo=?", (cod,)).fetchone()
                    if not m_ or not m_[0]:
                        break
                    cod = m_[0]
                ja = (cod,)
            if ja:
                p = con.execute("SELECT codigo, fundo_codigo, numero, titulo, ano, cidade, identificacao_original "
                                "FROM projeto WHERE codigo=?", (ja[0],)).fetchone()
                con.rollback()
                if p:
                    return {"codigo": p[0], "numero_projeto": f"P{p[2]:04d}", "fundo_codigo": p[1],
                            "titulo": p[3], "ano": p[4] or 0, "cidade": p[5],
                            "identificacao_original": p[6], "repetida": True}
                con.execute("BEGIN IMMEDIATE")
        f = con.execute("SELECT codigo FROM fundo WHERE codigo=? AND ativo=1", (d.fundo_codigo,)).fetchone()
        if not f:
            raise HTTPException(404, "Fundo não existe ou está inativo")
        # --- O projeto JÁ TEM número (aviso do CV2 de 14/10: o lote "P0060 - SESI — Marília" virou F009-P0114): devolve o existente.
        existente = _projeto_ja_numerado(con, d)
        if existente:
            from .projetos_novos import resposta_de_projeto
            con.execute("INSERT INTO evento (entidade, codigo, tipo, ator, detalhe) VALUES ('projeto',?,'reserva_reaproveitada',?,?)",
                        (existente, ator, json.dumps({"titulo_recebido": titulo, "numero_projeto": d.numero_projeto, "projeto_ja_existia": d.projeto_ja_existia,
                                                      "identificacao_original": identificacao, "chave_reserva": chave or None}, ensure_ascii=False)))
            con.commit()
            return resposta_de_projeto(con, existente, existente=True, reaproveitado=True)
        # --- VERIFICAÇÃO: já existe projeto parecido neste fundo? O painel não cria duplicado: pergunta a uma pessoa (fila de Decisões).
        from . import decisoes
        from .projetos_novos import resposta_de_projeto
        from .similaridade import buscar_parecidos
        chave_dec = decisoes.chave_efetiva(chave, d.fundo_codigo, titulo)
        dec = decisoes.da_chave(con, chave_dec)
        if dec and dec["situacao"] == "resolvida" and (dec["escolha"] if "escolha" in dec.keys() else None) == "descartar":
            con.rollback()                              # a pessoa descartou o pedido (lote de teste, repetido): a estação não segue
            return JSONResponse(status_code=410, content={"descartado": True, "decisao_id": dec["id"],
                                "mensagem": "Este pedido foi descartado no painel (lote de teste ou repetido). Não siga com este lote."})
        if dec and dec["situacao"] == "resolvida":      # a pessoa já decidiu: devolve o projeto escolhido (o existente ou o novo)
            con.rollback()
            return resposta_de_projeto(con, dec["projeto_codigo"], decisao_id=dec["id"], existente=(dec["resolucao"] == "mesmo"))
        if dec:                                         # ainda esperando: a estação tenta de novo sozinha
            con.rollback()
            return JSONResponse(status_code=202, content={"pendente": True, "decisao_id": dec["id"],
                                "mensagem": "Aguardando decisão no painel: já existe projeto parecido neste fundo. Tente de novo em instantes."})
        pedido_cv = {"titulo": titulo, "ano": d.ano or 0, "cidade": d.cidade, "identificacao_original": identificacao, "operador": operador or None,
                     "estacao_ip": ip, "proximo_p_local": d.proximo_p_local or None, "carimbo": d.carimbo or None}
        if d.candidatos:
            cands = candidatos_do_cv(con, d.fundo_codigo, d.candidatos)
            pista, _ = _pista_de_p(con, d)              # 19/10: a pasta "P0092 - 03 - Preview (JPG)" aponta o projeto; entra na lista mesmo se o carimbo não casou
            if cands and pista and not any(x["codigo"] == pista for x in cands):
                pp = con.execute("""SELECT p.codigo, p.titulo, p.ano, p.cidade, p.identificacao_original,
                                           (SELECT COUNT(*) FROM item i WHERE i.projeto_codigo=p.codigo) AS folhas
                                      FROM projeto p WHERE p.codigo=?""", (pista,)).fetchone()
                cands.insert(0, {"codigo": pp["codigo"], "titulo": pp["titulo"], "ano": pp["ano"] or None, "cidade": pp["cidade"],
                                 "identificacao_original": pp["identificacao_original"], "folhas": pp["folhas"], "score": 0.8, "nivel": "provavel",
                                 "motivos": [f"o nome da pasta começa com {pista.split('-')[-1]} (só uma pista: confira)"]})
            if cands:
                did = decisoes.abrir_projeto_parecido(con, chave_dec, d.fundo_codigo, titulo, pedido_cv, cands, "estacao")
                con.commit()
                return JSONResponse(status_code=202, content={"pendente": True, "decisao_id": did, "mensagem":
                                    "Aguardando decisão no painel: o carimbo casa com mais de um projeto do fundo ("
                                    + " × ".join(c["codigo"] for c in cands) + "). Tente de novo em instantes."})
        if not d.confirmar_novo:
            pista, titulo_busca = _pista_de_p(con, d)
            # 26/10 (Rafael): "nome semelhante não é o mesmo projeto: tira isso". A busca por NOME só pergunta com decisoes.parecido_estacao=1;
            # a pista do número P (pasta "P0092 - …") continua perguntando: é a estação dizendo qual projeto é, não um nome parecido.
            parecidos = buscar_parecidos(con, d.fundo_codigo, titulo_busca, d.ano, d.cidade, identificacao) if decisoes.pergunta_ligada(con, "decisoes.parecido_estacao") else []
            if pista and not any(x["codigo"] == pista for x in parecidos):
                pp = con.execute("""SELECT p.codigo, p.titulo, p.ano, p.cidade, p.identificacao_original,
                                           (SELECT COUNT(*) FROM item i WHERE i.projeto_codigo=p.codigo) AS folhas
                                      FROM projeto p WHERE p.codigo=?""", (pista,)).fetchone()
                parecidos.insert(0, {"codigo": pp["codigo"], "titulo": pp["titulo"], "ano": pp["ano"] or None, "cidade": pp["cidade"],
                                     "identificacao_original": pp["identificacao_original"], "folhas": pp["folhas"], "score": 0.8, "nivel": "provavel",
                                     "motivos": [f"a estação indicou o número {pista.split('-')[-1]}, mas isso é só uma pista"]})
            if parecidos:
                did = decisoes.abrir_projeto_parecido(con, chave_dec, d.fundo_codigo, titulo, pedido_cv, parecidos, "estacao")
                con.commit()
                return JSONResponse(status_code=202, content={"pendente": True, "decisao_id": did,
                                    "mensagem": f"Aguardando decisão no painel: já existe projeto parecido neste fundo ({parecidos[0]['codigo']}). Tente de novo em instantes."})
        from .projetos_novos import criar_projeto
        novo = criar_projeto(con, d.fundo_codigo, titulo, d.ano, d.cidade, identificacao, ator,
                             {"titulo": titulo, "origem": "estacao", "identificacao_original": identificacao, "operador": operador or None, "chave_reserva": chave or None,
                              "proximo_p_local": (d.proximo_p_local or None)})
        codigo, prox = novo["codigo"], novo["numero_projeto"]
        from .similaridade import buscar_em_outros_fundos
        outros = buscar_em_outros_fundos(con, d.fundo_codigo, titulo, d.ano, d.cidade)
        if outros:                                      # "Mais inteligência" (3): mesmo nome em OUTRO fundo → pergunta em Decisões (não trava a estação)
            decisoes.abrir_outro_fundo(con, codigo, outros, "campvision")
        con.commit()
    except HTTPException:
        con.rollback()
        raise
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()
    return {
        "codigo": codigo,
        "numero_projeto": prox,
        "fundo_codigo": d.fundo_codigo,
        "titulo": novo["titulo"],                     # UX-67: o título gravado (sem "- 12 Folhas" e códigos de pasta)
        "ano": d.ano or 0,
        "cidade": d.cidade,
        "identificacao_original": identificacao,
        "outros_fundos": [{k: o[k] for k in ("codigo", "titulo", "fundo_codigo")} for o in outros],
    }


@app.post("/api/estacoes/heartbeat")
def heartbeat_estacao(d: HeartbeatEstacao, request: Request) -> dict:
    """Heartbeat leve dos apps de captura. Restrito à rede local e sem bloquear a operação."""
    ip_origem = _exigir_rede_local(request)
    estacao_id = d.estacao_id.strip().lower()
    tipo = d.tipo_estacao.strip().lower()
    estado = d.estado.strip().lower()
    if not estacao_id or len(estacao_id) > 64:
        raise HTTPException(400, "estacao_id inválido")
    if tipo not in ("foto", "contex", "universal", "campvision"):
        raise HTTPException(400, "tipo_estacao inválido")
    if estado not in ("ocioso", "capturando", "finalizando", "backup", "processando", "erro", "vigiando", "pasta indisponível"):
        raise HTTPException(400, "estado inválido")
    con = connect()
    con.execute("""
        INSERT INTO estacao_heartbeat
            (estacao_id, tipo_estacao, app, versao, hostname, ip_local, estado,
             fundo_codigo, projeto_codigo, operador, ultimo_erro, recebido_de_ip, detalhe, atualizado_em)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,datetime('now'))
        ON CONFLICT(estacao_id) DO UPDATE SET
            tipo_estacao=excluded.tipo_estacao,
            app=excluded.app,
            versao=excluded.versao,
            hostname=excluded.hostname,
            ip_local=excluded.ip_local,
            estado=excluded.estado,
            fundo_codigo=excluded.fundo_codigo,
            projeto_codigo=excluded.projeto_codigo,
            operador=excluded.operador,
            ultimo_erro=excluded.ultimo_erro,
            recebido_de_ip=excluded.recebido_de_ip,
            detalhe=excluded.detalhe,
            atualizado_em=datetime('now')
    """, (estacao_id, tipo, d.app[:80], (d.versao or "")[:120] or None,
          (d.hostname or "")[:120] or None, (d.ip_local or "")[:64] or None,
          estado, (d.fundo_codigo or "")[:16] or None, ((d.projeto_codigo or d.projeto) or "")[:32] or None,
          (d.operador or "")[:160] or None, (d.ultimo_erro or "")[:500] or None, ip_origem,
          _detalhe_do_heartbeat(d)))
    con.commit(); con.close()
    return {"ok": True, "estacao_id": estacao_id, "estado": estado}


class AvisoCampVision(BaseModel):
    codigo: str | None = None
    pasta: str
    status: str | None = None   # só uma dica: o painel LÊ o status.json no disco (a fonte da verdade)
    em: str | None = None


@app.post("/api/campvision/aviso", status_code=202)
def aviso_campvision(d: AvisoCampVision, request: Request) -> dict:
    """"Acabei de mudar este projeto, olhe só ele" (docs/contrato-painel.md do campvision-new).

    Só vale na rede local (e com o token da estação, se houver). O painel relê SÓ essa pasta, em vez de varrer o QNAP inteiro.
    A pasta é relativa à raiz final (ou absoluta DENTRO dela); a própria raiz e qualquer caminho que escape dela são recusados.
    """
    _exigir_rede_local(request)
    from .rotas_operacao import ler_pasta_do_aviso
    con = connect()
    try:
        r = ler_pasta_do_aviso(con, d.pasta, d.codigo)
        con.commit()
        return r
    finally:
        con.close()


def _uso_incremental() -> None:
    from .uso_formularios import puxar
    from .wp import WP
    try:
        h = WP().h
    except RuntimeError:
        return   # sem Application Password: nada a fazer
    con = connect()
    try:
        puxar(h, con)
    finally:
        con.close()


async def _coleta_uso_periodica() -> None:
    """Traz as novas entradas do formulário de download do site a cada N minutos (uso.coleta_min; 0 desliga), em segundo plano."""
    import asyncio
    await asyncio.sleep(60)
    while True:
        minutos = 60
        try:
            con = connect()
            v = con.execute("SELECT valor FROM configuracao WHERE chave='uso.coleta_min'").fetchone()
            con.close()
            minutos = int(v[0]) if v and str(v[0]).strip().isdigit() else 60
            if minutos > 0:
                await asyncio.to_thread(_uso_incremental)
        except Exception:  # noqa: BLE001  (nunca derruba o painel; cada coleta registra o próprio erro em uso_coleta)
            pass
        await asyncio.sleep(max(minutos, 5) * 60 if minutos > 0 else 300)


async def _coleta_visitas_periodica() -> None:
    """03/11: visitas ao site (GA4 + Search Console) uma vez por dia, depois de visitas.coleta_hora; confere a cada 20 min."""
    import asyncio
    from . import visitas
    await asyncio.sleep(120)
    while True:
        try:
            con = connect()
            try:
                vai = visitas.precisa_coletar(con)
            finally:
                con.close()
            if vai:
                await asyncio.to_thread(visitas.coletar)
        except Exception:  # noqa: BLE001  (nunca derruba o painel; cada coleta registra o próprio erro em visita_coleta)
            pass
        await asyncio.sleep(1200)


async def _site_agora_periodica() -> None:
    """Pessoas no site agora (Google Analytics) para o tablet de parede, a cada N minutos ('parede.site_agora_min'; 0 = desligado, o padrão)."""
    import asyncio
    from . import site_agora
    await asyncio.sleep(50)
    while True:
        minutos = 0
        try:
            con = connect()
            try:
                minutos = site_agora.intervalo_min(con)
            finally:
                con.close()
            if minutos > 0:
                await asyncio.to_thread(site_agora.coletar)
        except Exception:  # noqa: BLE001  (nunca derruba o painel; o erro de cada leitura fica em site_agora)
            pass
        await asyncio.sleep(max(minutos, 1) * 60 if minutos > 0 else 300)


async def _coleta_clima_periodica() -> None:
    """Lê temperatura e umidade dos sensores Tuya a cada N minutos (configuração 'clima.coleta_min'; 0 = desligado, o padrão), em segundo plano."""
    import asyncio
    from . import clima
    await asyncio.sleep(45)
    while True:
        minutos = 0
        try:
            con = connect()
            try:
                minutos = clima.coleta_min(con)
            finally:
                con.close()
            if minutos > 0:
                await asyncio.to_thread(clima.coletar)
        except Exception as e:  # noqa: BLE001  (nunca derruba o painel; cada coleta guarda o próprio erro em clima_coleta)
            log_registrar(logging.ERROR, "clima_coleta", f"Falha na leitura do clima: {type(e).__name__}")
        await asyncio.sleep(max(minutos, 2) * 60 if minutos > 0 else 300)


async def _coleta_qnap_periodica() -> None:
    """Coleta as informações do QNAP a cada N minutos (configuração 'qnap.coleta_min'; 0 desliga), em segundo plano."""
    import asyncio
    from .qnap_coletor import coletar
    await asyncio.sleep(20)
    while True:
        try:
            con = connect()
            r = con.execute("SELECT valor FROM configuracao WHERE chave='qnap.coleta_min'").fetchone()
            con.close()
            minutos = int(r[0]) if r and r[0] and str(r[0]).isdigit() else 10
        except Exception:  # noqa: BLE001
            minutos = 10
        if minutos > 0:
            try:
                await asyncio.to_thread(coletar)
            except Exception as e:  # noqa: BLE001
                log_registrar(logging.ERROR, "qnap_coleta", f"Falha na coleta do QNAP: {str(e)[:200]}")
            try:                    # UX-43: Verificar destino pelo painel (destino.automatico; padrão simular = não muda nada). Antes de importar.
                from .destino_auto import rodada as _rodada_destino
                await asyncio.to_thread(_rodada_destino)
            except Exception as e:  # noqa: BLE001
                log_registrar(logging.ERROR, "destino_automatico", f"Falha no destino automático: {str(e)[:200]}")
            try:                    # CAMP-151: importar sozinho o lote que o CAMP Vision terminou (importacao.automatica; padrão desligado)
                from .importar_sozinho import importar_prontos
                await asyncio.to_thread(importar_prontos)
            except Exception as e:  # noqa: BLE001
                log_registrar(logging.ERROR, "importar_sozinho", f"Falha na importação automática: {str(e)[:200]}")
        await asyncio.sleep(max(1, minutos) * 60)
