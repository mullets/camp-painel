-- 274 · CAMP-PESQUISA (29/11/2026). Avisos por e-mail também para a pesquisa do acervo online (Rafael: "faz o resumo e alerta pro acervo tambem").
-- Uma caixa por pesquisa no bloco "Avisos por e-mail". Os dois ficam marcados, mas continua DESLIGADO enquanto pesquisa.avisos_para estiver vazio.
INSERT OR IGNORE INTO configuracao (chave, valor, descricao, sensivel) VALUES
  ('pesquisa.avisos_visita', '1', 'Pesquisa de público: 1 = o resumo diário e o alerta de nota baixa incluem a pesquisa da visita.', 0),
  ('pesquisa.avisos_acervo', '1', 'Pesquisa de público: 1 = o resumo diário e o alerta de nota baixa incluem a pesquisa do acervo online (quem baixou material do site).', 0);
