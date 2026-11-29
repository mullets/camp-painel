-- 272 · CAMP-PESQUISA (29/11/2026). Avisos por e-mail das respostas da pesquisa de público: resumo diário e alerta de nota baixa.
-- DESLIGADO por padrão: sem destinatários (pesquisa.avisos_para vazio) nada sai. Usa o SMTP do painel (Configurações → E-mail e avisos).
-- Nenhum e-mail ou nome de quem respondeu vai nos avisos nem no registro abaixo (só contagens e ids internos das respostas).
INSERT OR IGNORE INTO configuracao (chave, valor, descricao, sensivel) VALUES
  ('pesquisa.avisos_para', '', 'Pesquisa de público: quem recebe o resumo diário e os alertas de nota baixa (e-mails separados por vírgula). Vazio = nenhum aviso.', 0),
  ('pesquisa.resumo_hora', '8', 'Pesquisa de público: hora (São Paulo) a partir da qual sai o resumo diário das respostas.', 0),
  ('pesquisa.alertas', '1', 'Pesquisa de público: 1 = alerta logo que chega resposta com nota baixa (no máximo um e-mail a cada 15 min). 0 = só o resumo.', 0),
  ('pesquisa.alerta_nps_max', '6', 'Pesquisa de público: alerta quando a nota de recomendação (0 a 10) for até este valor.', 0),
  ('pesquisa.alerta_satisf_max', '2', 'Pesquisa de público: alerta quando a satisfação geral (1 a 5) for até este valor.', 0),
  ('pesquisa.resumo_sem_respostas', '0', 'Pesquisa de público: 1 = manda o resumo mesmo sem respostas novas ("sem respostas hoje"). 0 = não manda (padrão).', 0);
CREATE TABLE IF NOT EXISTS pesquisa_aviso_envio (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tipo TEXT NOT NULL,                   -- resumo | alerta | teste
  dia TEXT,                             -- dia do resumo (São Paulo, AAAA-MM-DD)
  quando TEXT NOT NULL DEFAULT (datetime('now')),
  destinatarios INTEGER NOT NULL DEFAULT 0,
  ok INTEGER NOT NULL DEFAULT 0,
  erro TEXT,
  n INTEGER NOT NULL DEFAULT 0,         -- respostas no aviso
  respostas TEXT                        -- JSON [id interno, …]
);
CREATE INDEX IF NOT EXISTS ix_pesquisa_aviso_envio ON pesquisa_aviso_envio(tipo, dia);
