-- 269 · CAMP-PROJ guiado (28/11/2026). Rafael: "melhore muito o UX e UI, nunca fizemos um projeto e precisamos de toda facilidade possível".
-- Fase do projeto (o passo a passo), o guia por fase (docs/rouanet/guia-fases.json: o que fazer em cada fase; aqui só o que a equipe marcou)
-- e a lista de patrocinadores em potencial da captação. Idempotente: ADD COLUMN repetido é ignorado pelo aplicador de migrações.
ALTER TABLE projeto_camp ADD COLUMN fase TEXT;                 -- proposta | admissibilidade | captacao | execucao | prestacao | encerrado (vazio = pela situação)
CREATE TABLE IF NOT EXISTS projeto_camp_guia (                 -- item do guia da fase marcado pela equipe
  projeto_id   INTEGER NOT NULL,
  chave        TEXT NOT NULL,                                  -- chave do item em guia-fases.json
  situacao     TEXT NOT NULL DEFAULT 'a_fazer',                -- a_fazer | feita | nao_se_aplica
  tarefa_id    INTEGER,                                        -- tarefa criada a partir do item (projeto_camp_tarefa.id)
  alterado_por TEXT,
  alterado_em  TEXT NOT NULL DEFAULT (datetime('now')),
  PRIMARY KEY (projeto_id, chave)
);
CREATE TABLE IF NOT EXISTS projeto_camp_captacao (             -- patrocinadores em potencial (empresas ou pessoas que podem apoiar pela lei de incentivo)
  id               INTEGER PRIMARY KEY AUTOINCREMENT,
  projeto_id       INTEGER NOT NULL,
  empresa          TEXT NOT NULL,
  contato          TEXT,                                       -- nome de quem conversa pela empresa (sem e-mail/telefone aqui: ficam em Patrocínios/contatos)
  situacao         TEXT NOT NULL DEFAULT 'a_contatar',         -- a_contatar | em_conversa | proposta_enviada | confirmado | recebido | nao_vai
  valor_previsto   REAL,
  valor_confirmado REAL,
  valor_recebido   REAL,
  proximo_passo    TEXT,
  proximo_em       TEXT,                                       -- AAAA-MM-DD
  nota             TEXT,
  patrocinio_site_id INTEGER,                                  -- quando virou uma proposta em Patrocínios (não soma duas vezes)
  criado_por       TEXT,
  criado_em        TEXT NOT NULL DEFAULT (datetime('now')),
  alterado_em      TEXT,
  apagado_em       TEXT
);
CREATE INDEX IF NOT EXISTS idx_pc_captacao_projeto ON projeto_camp_captacao (projeto_id);
INSERT OR IGNORE INTO configuracao (chave, valor, descricao, sensivel) VALUES
 ('projetos_camp.link_norma', '', 'Projetos da CAMP: link da Instrução Normativa vigente da Lei Rouanet (o guia das fases manda conferir as regras nela)', 0),
 ('projetos_camp.link_salic', 'https://salic.cultura.gov.br', 'Projetos da CAMP: endereço do SALIC (o guia aponta para ele)', 0);
