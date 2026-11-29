-- 275 · CAMP-MELHORIAS-25 (29/11/2026). Rafael decidiu: o convite da pesquisa da visita (TR35) dá 7 dias para responder ({{prazo_resposta}} = "até dd/mm").
-- Só troca quando ainda está no padrão antigo (0 ou vazio = não dizia prazo); um número que alguém já escolheu na tela fica como está.
INSERT OR IGNORE INTO configuracao (chave, valor, descricao, sensivel) VALUES
  ('pesquisa.prazo_resposta_dias', '7', 'Pesquisa de público: dias para responder, no e-mail como {{prazo_resposta}} ("até 15/12"). 0 = não diz prazo.', 0);
UPDATE configuracao SET valor='7' WHERE chave='pesquisa.prazo_resposta_dias' AND valor IN ('0', '');
