# Pesquisa sobre o acervo online (quem baixou material do site)

CAMP-PESQUISA-ACERVO, 29/11/2026, contrato 1.42, site plugin 1.57.0, migração 273. Código: `backend/app/pesquisa_acervo.py`.

- **Formulário:** Tally `o9GYK1` (https://tally.so/r/o9GYK1), campos escondidos `download` e `convite`. A correspondência das perguntas fica em `backend/app/pesquisa_acervo_mapa_padrao.json` (a1…a20).
- **Webhook:** é o mesmo da visita (`/wp-json/camp/v1/pesquisa/tally`) e usa o mesmo segredo. O site separa as respostas pelo formId.
- **Convite:** sai 3 horas depois do download, um por e-mail a cada 90 dias. O lembrete vai 3 dias depois, uma vez só. O e-mail sai pelo site, pelo Sender: TR38 é o convite e TR39 o lembrete.
- **Quem nunca recebe:**
  - quem pediu para sair;
  - quem cancelou a inscrição no Sender;
  - download apagado ou anonimizado (LGPD);
  - download de teste.
- **Voucher:** quem responde ganha o código da campanha "Resposta à pesquisa — acervo online" (7%, 180 dias), pelo TR37.

## O que a equipe faz para ligar (uma vez)

1. Crie no Sender os e-mails transacionais **TR38 "Pesquisa do acervo — convite"** e **TR39 "Pesquisa do acervo — lembrete"**. Cole os IDs em **E-mails → Modelos do Sender**.
2. Ative a campanha **"Resposta à pesquisa — acervo online"** em **Vouchers de desconto**. Enquanto ela estiver desligada, o convite não promete desconto.
3. Vá em **Pesquisa de público → Acervo online → Convites → Simular envio para todos que já baixaram**. Confira a lista e clique em **Enviar**.
4. Em **Configuração**, marque **"Mandar o convite a quem baixar material"** para os próximos downloads.

## Indicadores

- **Uso:** usos, já usou, se o material atendeu e o que faltou.
- **Como chegou:** como conheceu o acervo, o que procurava, se procurou em outros lugares e o caminho até o material.
- **Site e material:** aspectos do site, **UMUX-Lite** (perguntas 13 e 14, de 0 a 100) e qualidade do material.
- **Recomendação e interesses:** NPS do acervo e interesses.
- **Respostas abertas:** o que vai produzir, o que gostaria de encontrar e o que melhorar.
- **Pode contatar:** lista de quem respondeu "Sim" na pergunta 6, com nome e e-mail do cadastro de download. Só admin e master veem.
- **Exportação:** relatório A4 e CSV.
