-- 277 · CAMP-PRODUCOES (02/12/2026, Rafael: pedidos de "Casas para produções" "já pelo painel"; contrato 1.43, site plugin 1.61.0):
-- o site tem a página /casas-para-producoes/ com as 14 casas e recebe quatro tipos de pedido (orçamento, visita arquitetônica,
-- apresentação de casa, indicação). O painel guarda uma cópia, buscada por GET /wp-json/camp/v1/painel/producoes/pedidos
-- de N em N minutos (producoes.coleta_min) ou em "Sincronizar agora", e confirma ao site (POST …/confirmar) só depois de gravar.
-- A etapa, as notas e o responsável de cada pedido ficam só no painel. As casas (fichas) são editadas no painel e vão ao site por
-- POST /painel/producoes/casas/{slug}; a cópia aqui é a ficha que o site devolveu. As fotos das apresentações são baixadas sob demanda
-- (pasta producoes_anexos ao lado do banco). Tela Casas para produções (só admin e master: tem dados pessoais). LGPD: apagar pessoa
-- anonimiza o pedido e apaga as fotos guardadas. Idempotente: CREATE ... IF NOT EXISTS, INSERT OR IGNORE.
CREATE TABLE IF NOT EXISTS producao_pedido (
  site_id      INTEGER PRIMARY KEY,               -- ID do pedido no site
  protocolo    TEXT,                              -- CAMP-PROD-AAAA-NNNNNN
  tipo         TEXT,                              -- orcamento | visita | apresentacao | indicacao
  criado       TEXT,                              -- UTC
  alterado_em  TEXT,                              -- UTC (do site)
  casa         TEXT,                              -- slug da casa, indicacao_camp ou vazio
  nome         TEXT,                              -- LGPD: "(removido)" ao apagar a pessoa
  email        TEXT,
  whatsapp     TEXT,
  empresa      TEXT,                              -- empresa (orçamento) ou instituição (visita)
  dados        TEXT,                              -- JSON {campos, consentimentos, anexos, versao_contrato}
  anonimizado  INTEGER NOT NULL DEFAULT 0,
  confirmado_em TEXT,                             -- quando o painel confirmou ao site
  etapa        TEXT NOT NULL DEFAULT 'novo',      -- só do painel: novo | em_conversa | orcamento_enviado | fechado | recusado | arquivado
  responsavel  TEXT,
  notas        TEXT,                              -- JSON [{em, quem, texto}]
  etapa_em     TEXT,
  visto_em     TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_producao_pedido_etapa ON producao_pedido (etapa);
CREATE INDEX IF NOT EXISTS idx_producao_pedido_email ON producao_pedido (email);
CREATE TABLE IF NOT EXISTS producao_casa (
  slug         TEXT PRIMARY KEY,                  -- imutável (contrato 1.43)
  nome         TEXT,
  dados        TEXT,                              -- JSON da ficha devolvida pelo site
  atualizado_em TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS producao_estado (chave TEXT PRIMARY KEY, valor TEXT);
INSERT OR IGNORE INTO configuracao (chave, valor, descricao, sensivel) VALUES
 ('producoes.coleta_min', '10', 'De quantos em quantos minutos o painel busca no site os pedidos de Casas para produções (0 desliga)', 0);
