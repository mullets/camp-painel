-- CAMP-PESQUISA 30/11/2026 · Rafael quer saber quem deu a nota baixa. "Ver quem respondeu" (só admin e master) mostra o primeiro nome,
-- o e-mail e o telefone de quem comprou o ingresso (visita) ou de quem baixou (acervo), pelo convite. Cada consulta fica registrada aqui:
-- quem viu, quando e qual resposta. Nunca guarda o dado revelado (nome, e-mail, telefone) — só o resultado.
CREATE TABLE IF NOT EXISTS pesquisa_identidade_acesso (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  resposta_id INTEGER NOT NULL,               -- pesquisa_resposta.id
  tipo TEXT NOT NULL DEFAULT 'visita',        -- visita | acervo
  usuario_id INTEGER,
  usuario TEXT,                               -- nome de quem consultou (equipe)
  em TEXT NOT NULL DEFAULT (datetime('now')), -- UTC
  resultado TEXT NOT NULL                     -- identificada | sem_convite | convite_desconhecido | apagado
);
CREATE INDEX IF NOT EXISTS ix_pesquisa_identidade_acesso_em ON pesquisa_identidade_acesso(em);
