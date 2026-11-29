-- 273 · CAMP-PESQUISA-ACERVO (29/11/2026). "Pesquisa sobre o acervo online" para quem baixou material do site (Tally o9GYK1).
-- Mesma rota de webhook no site (tipo pelo formId, contrato 1.42); o painel busca junto com a da visita e separa pelo tipo.
-- Convite a quem baixou: `pesquisa_acervo.atraso_horas` (3) depois do download, UM por e-mail a cada `pesquisa_acervo.intervalo_dias`
-- (90), lembrete depois de 3 dias; sai SÓ pelo site/Sender (TR38 convite, TR39 lembrete). Envio DESLIGADO por padrão.
-- Idempotente: CREATE IF NOT EXISTS, INSERT OR IGNORE; ADD COLUMN repetido é pulado.
ALTER TABLE pesquisa_resposta ADD COLUMN tipo TEXT NOT NULL DEFAULT 'visita';   -- visita | acervo
ALTER TABLE pesquisa_resposta ADD COLUMN download TEXT;                         -- campo escondido: id da entrada do Fluent Forms do download
CREATE INDEX IF NOT EXISTS ix_pesquisa_resposta_tipo ON pesquisa_resposta(tipo);

CREATE TABLE IF NOT EXISTS pesquisa_acervo_convite (
  token TEXT PRIMARY KEY,                     -- opaco (vai no link como ?convite=); nunca e-mail nem nome
  uso_id INTEGER NOT NULL,                    -- uso_download.id do download mais recente da pessoa (o e-mail fica lá, não aqui)
  origem_id INTEGER,                          -- id da entrada no Fluent Forms (vai ao site como "download")
  email_hash TEXT,                            -- sha256 do e-mail (um convite por e-mail a cada N dias); apagado na LGPD
  material TEXT,                              -- {{material}} como foi no e-mail (título/código; sem dado pessoal)
  baixado_em TEXT,                            -- hora do download (São Paulo, como veio do site)
  criado_em TEXT DEFAULT (datetime('now')),
  enviado_em TEXT,
  lembrete_em TEXT,
  situacao TEXT NOT NULL DEFAULT 'enviado',   -- enviado | sem_email | descadastrado | erro
  erro TEXT,
  respondido_em TEXT,
  retroativo INTEGER NOT NULL DEFAULT 0       -- 1 = "Enviar para todos que já baixaram"
);
CREATE INDEX IF NOT EXISTS ix_pesquisa_acervo_convite_email ON pesquisa_acervo_convite(email_hash);
CREATE INDEX IF NOT EXISTS ix_pesquisa_acervo_convite_uso ON pesquisa_acervo_convite(uso_id);

INSERT OR IGNORE INTO configuracao (chave, valor, descricao, sensivel) VALUES
  ('pesquisa_acervo.envio_ativo', '0', 'Pesquisa do acervo online: 1 = manda o convite a quem baixou (site, Sender TR38). 0 = não manda (padrão).', 0),
  ('pesquisa_acervo.atraso_horas', '3', 'Pesquisa do acervo online: horas depois do download para mandar o convite.', 0),
  ('pesquisa_acervo.intervalo_dias', '90', 'Pesquisa do acervo online: o mesmo e-mail recebe no máximo um convite a cada N dias, mesmo baixando várias vezes.', 0),
  ('pesquisa_acervo.lembrete_dias', '3', 'Pesquisa do acervo online: dias depois do convite para um lembrete (TR39, uma vez só). 0 = sem lembrete.', 0),
  ('pesquisa_acervo.janela_dias', '2', 'Pesquisa do acervo online: downloads mais antigos que isto não recebem o convite automático (os antigos vão por "Enviar para todos que já baixaram").', 0),
  ('pesquisa_acervo.retroativo_meses', '24', 'Pesquisa do acervo online: "Enviar para todos que já baixaram" alcança downloads dos últimos N meses.', 0),
  ('pesquisa_acervo.tally_url', 'https://tally.so/r/o9GYK1', 'Pesquisa do acervo online: endereço público do formulário no Tally.', 0),
  ('vouchers.campanha_pesquisa_acervo', 'pesquisa-acervo-online', 'Campanha de voucher dada a quem responde a pesquisa do acervo online (slug).', 0);

INSERT OR IGNORE INTO voucher_campanha (slug, nome, motivo, motivo_email, pct, vale, dias_validade, limite_pessoa, prefixo, acumula, ativa, criado_por) VALUES
  ('pesquisa-acervo-online', 'Resposta à pesquisa — acervo online',
   'Quem responde a pesquisa sobre o acervo online (quem baixou material do site) ganha 7% em uma próxima atividade (Rafael, 29/11/2026).',
   'por responder a pesquisa sobre o acervo online',
   7, 'ingressos,cursos,cobrancas', 180, 1, 'CAMP', 0, 0, 'migração 273');
