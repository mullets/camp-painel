-- 270 · CAMP-PESQUISA (29/11/2026). Pesquisa de público e satisfação da visita à Residência João Marino (formulário no Tally).
-- O site recebe o webhook do Tally (POST /wp-json/camp/v1/pesquisa/tally, assinatura conferida lá) e o painel busca as respostas
-- (GET /painel/pesquisas?desde=, contrato 1.40). O painel decide quem é convidado (só quem ENTROU pela portaria) e quando
-- (2 h depois da entrada); o site manda o e-mail pelo Sender (TR35 convite, TR36 lembrete). Envio DESLIGADO por padrão.
CREATE TABLE IF NOT EXISTS pesquisa_resposta (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  site_id INTEGER UNIQUE,                 -- id da resposta no site
  resposta_id TEXT UNIQUE NOT NULL,       -- responseId do Tally (uma vez só)
  formulario TEXT,
  recebida_em TEXT,                       -- UTC ISO (o site recebeu)
  respondida_em TEXT,                     -- UTC ISO (createdAt do Tally)
  sessao TEXT,                            -- campo escondido: JM-AAAAMMDD-HHMM
  convite TEXT,                           -- campo escondido: token opaco do convite
  campos TEXT,                            -- JSON [{key, rotulo, tipo, valor}] como o site mandou (sem e-mail)
  optin INTEGER NOT NULL DEFAULT 0,       -- aceitou receber e-mails (o e-mail fica no site e vai à lista do Sender)
  anonimizado INTEGER NOT NULL DEFAULT 0,
  teste INTEGER NOT NULL DEFAULT 0,       -- resposta de teste: fora das contas
  duplicada INTEGER NOT NULL DEFAULT 0,   -- segunda resposta do mesmo convite: fora das contas
  temas TEXT,                             -- JSON ["tema", …] marcados à mão pela equipe
  alterado_em TEXT,
  visto_em TEXT
);
CREATE INDEX IF NOT EXISTS ix_pesquisa_resposta_quando ON pesquisa_resposta(respondida_em);
CREATE INDEX IF NOT EXISTS ix_pesquisa_resposta_convite ON pesquisa_resposta(convite);

CREATE TABLE IF NOT EXISTS pesquisa_mapa (    -- correspondência editável campo do Tally → chave estável (q1, q2_recepcao…)
  origem TEXT PRIMARY KEY,                    -- 'key:question_xxx' | 'rotulo:<texto normalizado>' | 'linha:<texto normalizado>'
  chave TEXT NOT NULL,                        -- chave estável, ou '-' para ignorar
  por TEXT,                                   -- 'aprendido' (casou pelo texto) ou o e-mail de quem editou
  em TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS pesquisa_convite (
  token TEXT PRIMARY KEY,                     -- opaco (vai no link como ?convite=); nunca e-mail nem nome
  ingresso_site_id INTEGER NOT NULL,
  pessoa_n INTEGER NOT NULL DEFAULT 0,        -- 0 = o comprador (compra sem ingresso por pessoa)
  sessao TEXT,
  entrada_em TEXT,                            -- hora da entrada confirmada na portaria (ou o fim da sessão, sem a hora)
  base TEXT,                                  -- 'entrada' | 'sessao'
  criado_em TEXT DEFAULT (datetime('now')),
  enviado_em TEXT,
  lembrete_em TEXT,
  situacao TEXT NOT NULL DEFAULT 'enviado',   -- enviado | sem_email | erro
  erro TEXT,
  respondido_em TEXT,
  retroativo INTEGER NOT NULL DEFAULT 0,      -- 1 = "Enviar para visitas anteriores" (sem as 2 h; visitas de antes do sistema)
  UNIQUE (ingresso_site_id, pessoa_n)         -- nunca duas vezes ao mesmo ingresso
);

CREATE TABLE IF NOT EXISTS pesquisa_estado (chave TEXT PRIMARY KEY, valor TEXT);

-- contrato 1.40 (OPCIONAL): hora da primeira e da última entrada confirmada na portaria, por compra
ALTER TABLE ingresso ADD COLUMN entrada_em TEXT;
ALTER TABLE ingresso ADD COLUMN ultima_entrada_em TEXT;

INSERT OR IGNORE INTO configuracao (chave, valor, descricao, sensivel) VALUES
  ('pesquisa.envio_ativo', '0', 'Pesquisa de público: 1 = manda os convites pelo site (Sender, TR35). 0 = não manda (padrão).', 0),
  ('pesquisa.atraso_min', '120', 'Pesquisa de público: minutos depois da entrada confirmada na portaria para mandar o convite.', 0),
  ('pesquisa.lembrete_dias', '3', 'Pesquisa de público: dias depois do convite para um lembrete (uma vez só). 0 = sem lembrete.', 0),
  ('pesquisa.janela_dias', '7', 'Pesquisa de público: visitas mais antigas que isto não recebem convite (evita convidar visitas antigas ao ligar).', 0),
  ('pesquisa.duracao_min', '90', 'Pesquisa de público: duração da visita, em minutos (só quando não há a hora da entrada).', 0),
  ('pesquisa.tally_url', 'https://tally.so/r/jePYea', 'Pesquisa de público: endereço público do formulário no Tally.', 0),
  ('pesquisa.retencao_meses', '24', 'Pesquisa de público: meses que as respostas ficam guardadas (limpeza com simulação antes).', 0),
  ('pesquisa.aviso_privacidade_url', 'https://camp.arq.br/politica-de-privacidade/', 'Pesquisa de público: aviso de privacidade citado no formulário e no relatório.', 0),
  ('pesquisa.prazo_resposta_dias', '0', 'Pesquisa de público: dias para responder, no e-mail como {{prazo_resposta}} ("até 15/12"). 0 = não diz prazo.', 0),
  ('pesquisa.retroativo_dias', '30', 'Pesquisa de público: Enviar para visitas anteriores alcança sessões dos últimos N dias (só entrada confirmada na portaria).', 0),
  ('pesquisa.coleta_min', '15', 'Pesquisa de público: minutos entre duas buscas das respostas no site. 0 = desliga.', 0);
