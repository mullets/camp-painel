-- 280 · CAMP-BOLETO (13/12/2026, Rafael: "Sim, mas vencimento pra 2 dias"; contrato 1.49, site plugin 1.65.0): botão "Gerar boleto" na
-- cobrança avulsa e na doação de acervo. O site gera o boleto no Mercado Pago (mesma referência da cobrança) e o painel guarda o último
-- {id, url, linha, vence} (JSON, sem CPF). Dias até o vencimento: cobrancas.boleto_dias (2; de 1 a 10).
-- Idempotente: ADD COLUMN de coluna que já existe é pulado pelo aplicador; INSERT OR IGNORE.
ALTER TABLE cobranca_avulsa ADD COLUMN boleto TEXT;
INSERT OR IGNORE INTO configuracao (chave, valor, descricao, sensivel) VALUES
  ('cobrancas.boleto_dias', '2', 'Cobranças: em quantos dias vence o boleto do botão "Gerar boleto" (de 1 a 10). O site gera o boleto no Mercado Pago.', 0);
