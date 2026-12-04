-- 278 · CAMP-PAT-LINK (04/12/2026, Rafael: "gerou o link, envia sozinho por email? o correto é quando assina o contrato ja disparar
-- sozinho ne?"; contrato 1.45, site plugin 1.61.8): quando todos assinam o contrato do patrocínio na Autentique, o painel pede ao site
-- o link de pagamento POR E-MAIL (POST /painel/patrocinios/{id} {acao: novo_link, enviar_email: true} ou {acao: enviar_link}).
-- Uma linha por proposta: entra na fila só quando o painel vê a assinatura completa (as já assinadas antes desta migração NÃO entram).
-- situacao: pendente | enviado | falhou (3 tentativas) | site_antigo (o site não manda e-mail: não tenta de novo) | ignorado (pago/Master).
-- Idempotente: CREATE ... IF NOT EXISTS, INSERT OR IGNORE.
CREATE TABLE IF NOT EXISTS patrocinio_link_email (
  site_id     INTEGER PRIMARY KEY,
  situacao    TEXT NOT NULL DEFAULT 'pendente',
  tentativas  INTEGER NOT NULL DEFAULT 0,
  erro        TEXT,
  via         TEXT,
  criado_em   TEXT NOT NULL DEFAULT (datetime('now')),
  enviado_em  TEXT
);
INSERT OR IGNORE INTO configuracao (chave, valor, descricao, sensivel) VALUES
  ('patrocinios.link_apos_assinatura', '1', 'Patrocínios: 1 = quando todos assinam o contrato na Autentique, o painel manda sozinho o link de pagamento por e-mail à empresa (nunca na Master nem depois de pago). 0 = não manda (use "Enviar link de pagamento por e-mail").', 0);
