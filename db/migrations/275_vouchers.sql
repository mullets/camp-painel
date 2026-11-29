-- 275 · CAMP-VOUCHER (29/11/2026). Rafael: "Quem responde [a pesquisa de visita] ganha desconto em alguma próxima atividade nossa. Cria um código
-- de desconto único pra cada um, válido somente uma vez. Um painel de vouchers de desconto onde colocamos a % de desconto e o porquê."
-- Campanhas (o porquê e o %) e os códigos emitidos. O código fica aqui (para mostrar e mandar por e-mail); ao site vai só o hash (contrato 1.40).
-- Idempotente: CREATE IF NOT EXISTS e INSERT OR IGNORE.
CREATE TABLE IF NOT EXISTS voucher_campanha (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  slug          TEXT NOT NULL UNIQUE,
  nome          TEXT NOT NULL,
  motivo        TEXT NOT NULL DEFAULT '',                -- o porquê (interno, na tela)
  motivo_email  TEXT NOT NULL DEFAULT '',                -- a frase do porquê no e-mail ({{motivo}}): "por responder a pesquisa…"
  pct           INTEGER NOT NULL CHECK (pct BETWEEN 1 AND 100),
  vale          TEXT NOT NULL DEFAULT 'ingressos',     -- ingressos | todas (só o que o site sabe aplicar)
  inicio        TEXT,                                  -- AAAA-MM-DD (opcional)
  fim           TEXT,                                  -- AAAA-MM-DD (opcional)
  dias_validade INTEGER,                               -- validade de cada código: N dias depois de emitido (opcional)
  limite_pessoa INTEGER NOT NULL DEFAULT 1,            -- códigos por e-mail nesta campanha
  prefixo       TEXT NOT NULL DEFAULT 'CAMP',
  acumula       INTEGER NOT NULL DEFAULT 0,            -- 1 = soma com o desconto de Amigo; 0 = vale o maior
  ativa         INTEGER NOT NULL DEFAULT 0,
  criado_em     TEXT NOT NULL DEFAULT (datetime('now')),
  criado_por    TEXT
);
CREATE TABLE IF NOT EXISTS voucher_codigo (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  campanha_id   INTEGER NOT NULL REFERENCES voucher_campanha(id),
  codigo        TEXT NOT NULL UNIQUE,                  -- CAMP-XXXX-XXXX (Crockford)
  hash          TEXT NOT NULL UNIQUE,                  -- sha256('camp-voucher|' + código normalizado): o que vai ao site
  email         TEXT,                                  -- para quem foi (opcional; apagado na LGPD)
  nome          TEXT,
  origem        TEXT NOT NULL DEFAULT 'manual',        -- manual | pesquisa
  origem_ref    TEXT UNIQUE,                           -- ex.: 'pesquisa:<convite>' (um código por convite)
  emitido_em    TEXT NOT NULL DEFAULT (datetime('now')),
  emitido_por   TEXT,
  valido_ate    TEXT,                                  -- AAAA-MM-DD
  situacao      TEXT NOT NULL DEFAULT 'emitido',       -- emitido | reservado | usado | cancelado (expirado é calculado)
  usado_em      TEXT,
  usado_ref     TEXT,                                  -- referência da compra no site
  valor_desconto REAL,
  cancelado_em  TEXT,
  cancelado_por TEXT,
  enviado_site  INTEGER NOT NULL DEFAULT 0,            -- 1 = o site já tem o hash (e a situação atual)
  email_enviado_em TEXT,                               -- e-mail TR37 aceito pelo Sender (pelo site)
  email_sender_id TEXT,
  email_erro    TEXT
);
CREATE INDEX IF NOT EXISTS idx_voucher_codigo_campanha ON voucher_codigo (campanha_id);
CREATE INDEX IF NOT EXISTS idx_voucher_codigo_email ON voucher_codigo (email);
CREATE TABLE IF NOT EXISTS voucher_estado (chave TEXT PRIMARY KEY, valor TEXT);

INSERT OR IGNORE INTO voucher_campanha (slug, nome, motivo, motivo_email, pct, vale, dias_validade, limite_pessoa, prefixo, acumula, ativa, criado_por) VALUES
  ('pesquisa-visita-jm', 'Resposta à pesquisa — visita Residência João Marino',
   'Quem responde a pesquisa de público da visita à Residência João Marino ganha 7% em uma próxima atividade (Rafael, 29/11/2026).',
   'por responder a pesquisa da visita à Residência João Marino',
   7, 'ingressos', 180, 1, 'CAMP', 0, 0, 'migração 275');

INSERT OR IGNORE INTO configuracao (chave, valor, descricao, sensivel) VALUES
  ('vouchers.campanha_pesquisa', 'pesquisa-visita-jm', 'Campanha de voucher dada a quem responde a pesquisa de visita (slug).', 0),
  ('vouchers.link_atividades', 'https://camp.arq.br/', 'Página com as próximas atividades da CAMP, no e-mail do código de desconto (TR37, {{link_atividades}}).', 0),
  ('vouchers.coleta_min', '10', 'De quantos em quantos minutos o painel manda os códigos novos ao site e lê os usados (0 desliga).', 0);
