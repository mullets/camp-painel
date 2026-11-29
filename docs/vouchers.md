# Vouchers de desconto (CAMP-VOUCHER, 29/11/2026; contrato 1.41)

Pedido do Rafael: "Quem responde [a pesquisa de visita] ganha desconto em alguma próxima atividade nossa. Cria um código de desconto
único pra cada um, válido somente uma vez. Um painel de vouchers de desconto onde colocamos a % de desconto e o porquê. Esse é
'resposta visita João Marino'. Pode ser 7%." E também: "Deixe claro que se responde ganhará o voucher para usar".

## Como funciona

Site: plugin da CAMP 1.56.0; contrato 1.41; migração 271 no painel.

1. **Painel → Público e processos → Vouchers de desconto.** A tela abre pelo botão **Vouchers de desconto** em Ingressos e em
   Cobranças avulsas, e só admin e master veem. Cada campanha tem o porquê, o %, a validade, onde vale, o limite por pessoa, o começo
   do código e se acumula com o desconto de Amigo.
2. A migração 271 já cria a campanha **"Resposta à pesquisa — visita Residência João Marino"**, que nasce DESLIGADA:
   - 7% de desconto, válido por 180 dias (6 meses) depois de emitido;
   - vale em ingressos de visitas, cursos e inscrições pagas e cobranças avulsas de atividade (nunca Amigos, doações nem patrocínios);
   - um código por pessoa;
   - não acumula com o desconto de Amigo (vale o maior).
3. Quando alguém responde a pesquisa (resposta válida, com convite ligado a um ingresso), o painel:
   - emite **um** código por convite (`CAMP-XXXX-XXXX`);
   - manda ao site só o hash do código;
   - pede ao site o e-mail **TR37 "Voucher de desconto"**, que sai pelo Sender.
4. Onde o código entra:
   - **Ingressos**: no formulário de compra, em **"Tem um código de desconto?"**.
   - **Cursos e inscrições pagas, serviços**: por **cobrança avulsa** (finalidade "Curso ou inscrição paga", "Serviço" ou "Outro"). A
     equipe pode colocar o código ao criar a cobrança, ou mandar a **página do código** (no detalhe da cobrança e no texto do WhatsApp),
     onde quem paga digita o código antes de pagar.
   Em todos, o código vale uma vez e o Mercado Pago já cobra o valor com desconto. A cada 10 minutos o painel lê o uso no site e atualiza "Usado" e o desconto concedido.

## O que o Rafael precisa configurar

1. **Atualizar o site primeiro** (plugin da CAMP 1.56.0, PR do camp-wordpress). Depois, atualizar o painel.
2. **Criar no Sender o e-mail transacional TR37 "Voucher de desconto"** e colar o ID em **Painel → E-mails → Modelos do Sender →
   TR37**. Sem esse ID o código é emitido do mesmo jeito, mas o e-mail não sai, e a tela mostra "falta o modelo TR37". Depois de
   configurar, use "Mandar e-mail de novo" em cada código que ficou sem e-mail.
3. **Ligar a campanha**: Vouchers de desconto → abrir a campanha → Editar campanha → marcar "Campanha ativa" → Salvar.
4. *(Opcional)* Em Configurações, `vouchers.link_atividades` guarda a página com as próximas atividades, usada no e-mail como
   {{link_atividades}}. Hoje está `https://camp.arq.br/`.
5. **Tally**: o Rafael edita ele mesmo o texto de agradecimento do formulário (o painel não mexe no Tally). Sugestão: "Obrigado! Você
   vai receber por e-mail um código de 7% de desconto para usar em uma próxima atividade da CAMP."

## Texto sugerido do modelo TR37 no Sender

Variáveis (exatamente estes nomes):

| Variável | O que é |
|---|---|
| `{{nome}}` | primeiro nome |
| `{{codigo}}` | o código |
| `{{desconto}}` | o desconto, ex.: "7%" |
| `{{validade}}` | data em dd/mm/aaaa |
| `{{onde_vale}}` | onde o código vale |
| `{{motivo}}` | por que a pessoa ganhou, ex.: "por responder a pesquisa da visita à Residência João Marino" |
| `{{link_atividades}}` | página das próximas atividades |

**Assunto:** Seu código de 7% de desconto na CAMP

**Corpo:**

> Olá, {{nome}}!
>
> Obrigado por responder a pesquisa da visita à Residência João Marino. Aqui está o seu código de desconto: **{{codigo}}** — 7% em uma
> próxima atividade da CAMP ({{onde_vale}}), válido uma vez até {{validade}}. Use no campo 'Código de desconto' ao comprar.
>
> Veja as próximas atividades: {{link_atividades}}

Para servir também a outras campanhas, troque "7%" por {{desconto}} e a primeira frase por "Você ganhou este código {{motivo}}."

## Observações

- O site não tem checkout próprio de cursos: curso pago é cobrado por cobrança avulsa. Doação, doação de acervo e patrocínio nunca
  aceitam código.
- Cancelar um código no painel faz ele deixar de valer no site na próxima sincronização (até 10 min, ou na hora em "Sincronizar agora").
  Um código já usado não pode ser cancelado.
- LGPD: e-mail e nome ficam só no painel e são apagados em "apagar pessoa". O site nunca guarda o código nem o e-mail de quem ganhou.
