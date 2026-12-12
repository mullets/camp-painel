-- 279 · CAMP-SERV (12/12/2026, Rafael: "Sim" — pedidos de Serviços institucionais 2027 no painel; contrato 1.46, site plugin 1.62.0):
-- o site tem a página /servicos/ e recebe pedidos de serviço (memória empresarial, inteligência histórica imobiliária, arte e
-- exposições corporativas, projetos editoriais e comemorativos, gestão patrimonial, outros). O painel guarda uma cópia, buscada por
-- GET /wp-json/camp/v1/painel/servicos/pedidos de N em N minutos (servicos.coleta_min) ou em "Sincronizar agora", e confirma ao site
-- (POST …/confirmar) só depois de gravar. Etapa, notas e responsável ficam só no painel. Anexos: baixados do site quando alguém abre,
-- sem cópia guardada. Tela Serviços institucionais (só admin e master: tem dados pessoais). LGPD: apagar pessoa anonimiza o pedido.
-- Idempotente: CREATE ... IF NOT EXISTS, INSERT OR IGNORE.
CREATE TABLE IF NOT EXISTS servico_pedido (
  site_id      INTEGER PRIMARY KEY,               -- ID do pedido no site
  protocolo    TEXT,                              -- CAMP-SERV-AAAA-NNNNNN
  servico      TEXT,                              -- memoria-empresarial | … | outros
  servico_nome TEXT,
  criado       TEXT,                              -- UTC
  alterado_em  TEXT,                              -- UTC (do site)
  nome         TEXT,                              -- LGPD: "(apagado)"
  organizacao  TEXT,
  email        TEXT,
  telefone     TEXT,
  investimento TEXT,                              -- ate-10 | 10-30 | 30-75 | acima-75 | vazio
  dados        TEXT,                              -- JSON {campos, consentimentos, anexos, origem, versao_contrato}
  anonimizado  INTEGER NOT NULL DEFAULT 0,
  confirmado_em TEXT,                             -- quando o painel confirmou ao site
  etapa        TEXT NOT NULL DEFAULT 'novo',      -- só do painel: novo | em_conversa | proposta_enviada | fechado | recusado | arquivado
  responsavel  TEXT,
  notas        TEXT,                              -- JSON [{em, quem, texto}]
  etapa_em     TEXT,
  visto_em     TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_servico_pedido_etapa ON servico_pedido (etapa);
CREATE INDEX IF NOT EXISTS idx_servico_pedido_email ON servico_pedido (email);
CREATE TABLE IF NOT EXISTS servico_estado (chave TEXT PRIMARY KEY, valor TEXT);
INSERT OR IGNORE INTO configuracao (chave, valor, descricao, sensivel) VALUES
 ('servicos.coleta_min', '10', 'De quantos em quantos minutos o painel busca no site os pedidos de Serviços institucionais (0 desliga)', 0);
