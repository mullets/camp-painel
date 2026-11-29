# Pesquisa de público e satisfação: visita à Residência João Marino (Tally)

CAMP-PESQUISA, 29/11/2026. Contrato 1.40 (`docs/CONTRATO_UNICO.md` §6). O site precisa do plugin da CAMP 1.55.0 ou mais novo; o painel, da migração 270.

## Como funciona

```
portaria do site ── entrada confirmada ──► painel (busca dos ingressos: ingresso_pessoa.entrou_em / ingresso.entrada_em)
                                              │ 2 h depois da entrada (pesquisa.atraso_min = 120)
                                              ▼
                     painel ── POST /painel/pesquisa/convite ──► site ── Sender TR35 ──► e-mail de quem visitou
                                                                                          │ link do Tally com ?sessao=&convite=
                                                                                          ▼
               painel ◄── GET /painel/pesquisas?desde= ── site ◄── webhook do Tally (assinado) ── resposta no Tally
```

- **Quem recebe:** SÓ quem teve a entrada confirmada na portaria do site (decisão do Rafael, 29/11/2026). Ingresso sem entrada nunca recebe.
  Compra cancelada/não paga também não. O painel decide e o site confere de novo antes de mandar.
- **Quando:** 2 horas depois da hora da entrada da pessoa (`ingresso_pessoa.entrou_em`). Compra antiga, sem ingresso por pessoa: hora da
  primeira entrada da compra (`ingresso.entrada_em`, campo novo do contrato 1.40). Só se não houver nenhuma hora de entrada (site antigo):
  fim da sessão (`pesquisa.duracao_min`, 90) + 2 horas. Visitas mais antigas que `pesquisa.janela_dias` (7) não recebem pelo envio normal.
- **Lembrete:** um só, `pesquisa.lembrete_dias` (3) depois do convite, a quem não respondeu (TR36). `0` = sem lembrete.
- **Nunca duas vezes ao mesmo ingresso** (um convite por pessoa do ingresso; pessoa sem e-mail = um convite ao comprador). O mesmo e-mail
  não recebe dois convites da mesma sessão. Quem pediu para sair dos e-mails da CAMP (Contatos → descadastro) fica de fora.
- **Link:** `pesquisa.tally_url` + `?sessao=JM-AAAAMMDD-HHMM&convite=<token opaco>`. Nunca e-mail nem nome no link.
- **Desligado por padrão** (`pesquisa.envio_ativo` = 0). A aba **Convites** mostra quem receberia agora (simulação).
- **Visitas anteriores** (de antes do sistema): aba Convites → **Simular envio para visitas anteriores** (por sessão: data, quantos,
  e-mails mascarados; nada sai) → **Enviar N convites agora**. Só ingressos com entrada confirmada na portaria, sessões dos últimos
  `pesquisa.retroativo_dias` (30), nunca quem já foi convidado, nunca cancelado. Sai já (sem as 2 h), em lotes pequenos pelo portão do site
  (uma escrita por vez, com pausa), e o lembrete TR36 vem depois como nos outros, mesmo com o envio normal desligado. Fica gravado como
  convite retroativo.

## Modelos do Sender (E-mails → Modelos do Sender)

O TR34 já é do "Interesse em incentivo fiscal"; por isso o par da pesquisa é TR35/TR36.

| TR | Chave no site | Nome |
|---|---|---|
| TR35 | `pesquisa_convite` | Pesquisa de visita — convite |
| TR36 | `pesquisa_lembrete` | Pesquisa de visita — lembrete |

Variáveis (as duas): `{{nome}}` (só o primeiro nome), `{{visita}}` ("Residência João Marino"), `{{data_visita}}` (dd/mm/aaaa),
`{{link_pesquisa}}` (link do Tally com sessão e convite), `{{desconto}}` ("7%"), `{{validade_voucher}}` ("6 meses"),
`{{prazo_resposta}}` (opcional, "até 15/12"; `pesquisa.prazo_resposta_dias`, 0 = vazio).

Sem o ID do TR35 nada sai e a tela Pesquisa de público diz o que falta. `{{desconto}}` e `{{validade_voucher}}` vêm da campanha de
vouchers ativa (módulo de vouchers, `vouchers.oferta_pesquisa`); sem campanha vão vazios — então só escreva no modelo a promessa do desconto
enquanto a campanha estiver ligada.

Texto sugerido (Rafael: "Deixe claro que se responde ganhará o voucher para usar"):

- **Assunto (TR35):** Como foi sua visita à {{visita}}? Responda e ganhe {{desconto}} de desconto
- **Primeira linha:** Olá, {{nome}}. Responda a pesquisa (cerca de 5 minutos) e receba por e-mail um código de {{desconto}} de desconto
  para usar em uma próxima atividade da CAMP. O código é pessoal, vale uma vez e tem validade de {{validade_voucher}}.
- **Corpo:** Obrigado por visitar a {{visita}} em {{data_visita}}. Sua opinião ajuda a CAMP a melhorar as visitas e a mostrar aos
  apoiadores o que a casa significa para o público. [Responder a pesquisa]({{link_pesquisa}}) {{prazo_resposta}}
- **Assunto (TR36):** Ainda dá tempo: responda e ganhe {{desconto}} de desconto
- **Primeira linha (TR36):** Olá, {{nome}}. Sua resposta sobre a visita de {{data_visita}} ainda pode render um código de {{desconto}} de
  desconto (válido por {{validade_voucher}}). São cerca de 5 minutos: {{link_pesquisa}}

Quem responde com um convite válido (resposta nova, não de teste, uma por convite) recebe o código pelo módulo de vouchers
(`vouchers.recompensar_resposta`, TR37 "Voucher de desconto").

## O formulário no Tally

O formulário já foi **criado como rascunho pela API do Tally**: id `jePYea` (edição: https://tally.so/forms/jePYea/edit; público depois de
publicar: https://tally.so/r/jePYea), com as 21 perguntas em 5 seções e os campos escondidos `sessao` e `convite`.

1. Abra a edição, ajuste o visual (logo, cores) e o **link do aviso de privacidade** (o mesmo de `pesquisa.aviso_privacidade_url`) na
   pergunta 21 e no fim do formulário.
2. **Publique.** Confira em Configuração (painel) que `pesquisa.tally_url` = `https://tally.so/r/jePYea`.
3. **Depois do deploy do site** (plugin 1.55.0): no Tally, Integrações → Webhooks → endereço
   `https://camp.arq.br/wp-json/camp/v1/pesquisa/tally`, com um **segredo de assinatura** (signing secret). Cole o mesmo segredo no painel
   (Pesquisa de público → Configuração → Segredo de assinatura do Tally): ele vai direto ao site e o painel não guarda. Sem segredo o site
   recusa tudo (503); assinatura errada, 401.
4. Mande uma resposta de teste com `?sessao=TESTE` no link: ela chega marcada como teste e fica fora das contas.
5. Abra a aba **Correspondência das perguntas**: as chaves do Tally (`question_xxx`) são aprendidas na primeira resposta pelo texto exato
   de cada pergunta. O que não casar aparece em "Campos sem correspondência" para ligar à pergunta certa (ou ignorar).

A correspondência padrão está em `backend/app/pesquisa_mapa_padrao.json` (gerada junto com o formulário). Perguntas de notas em tabela
(2 e 18) são matrizes: casam pela linha; "Não se aplica" e "Não sei avaliar" ficam fora das contas. Escalas: 1 e 19 de 1 a 5; 3 de 0 a 10.
5, 10, 16 e 17 aceitam várias respostas. O e-mail da pergunta 21 só aparece com "Sim…": fica no site (lista do Sender, origem
"Pesquisa de visita", chega a Contatos) e NUNCA vem com as respostas ao painel.

### Se for preciso montar o formulário à mão (plano B)

Crie no Tally, nesta ordem, com os textos exatos de `backend/app/pesquisa_mapa_padrao.json` (`label`; nas matrizes, `pergunta` e cada
linha): 1 (escala 1–5), 2 (matriz, colunas "1 · Muito ruim" … "5 · Excelente" e "Não se aplica"), 3 (escala 0–10), 4 (texto longo),
5 (caixas) + detalhe, 6, 7 (Município, Estado, País), 8–15, 16–17 (caixas), 18 (matriz, "1 · Discordo totalmente" … "5 · Concordo
totalmente" e "Não sei avaliar"), 19 (escala 1–5), 20 (texto longo), 21 (Sim…/Não) e "Seu e-mail" condicional ao Sim. Campos escondidos
`sessao` e `convite`. Se algum texto mudar, use a aba Correspondência.

## Indicadores (tela Pesquisa de público, só admin e master)

Só respostas válidas (sem teste, sem a segunda resposta do mesmo convite). Percentuais sobre quem respondeu à pergunta; com menos de 5
respostas: **n insuficiente** (nenhum percentual).

- **Satisfação geral:** média de 1 a 5 e % de notas 4 e 5 (pergunta 1).
- **NPS:** % promotores (9–10) − % detratores (0–6), pergunta 3, com a barra promotores/neutros/detratores.
- **Taxa de resposta:** convites enviados no período que tiveram resposta ÷ convites enviados.
- **Voltaria:** % de 4 e 5 na pergunta 19.
- **Alguma dificuldade:** quem marcou qualquer opção diferente de "Não" ÷ quem respondeu a 5 (sem quem só marcou "Prefiro não responder").
- **Aspectos:** média de 1 a 5 de cada linha da 2, com quantos avaliaram e quantos "Não se aplica".
- **Impacto:** distribuição 100% de cada afirmação da 18 e % "concordo" + "concordo totalmente" (sem "Não sei avaliar").
- Perfil (faixa etária, escolaridade, relação com a arquitetura, frequência, motivação, interesses, canais), como conheceu × como soube,
  geografia (municípios, estados, países) e dificuldades por tipo.
- Comparação com o período anterior de mesmo tamanho (▲/▼ em texto). Filtros (período, sessão, comparar) ficam no endereço.
- **Gerar relatório:** página A4 para patrocinador (CAMP, período, n, números, gráficos principais, trechos sem nome/e-mail/telefone e a
  nota de método: autorrelatado, não causal, representatividade). Exportações: indicadores em CSV/Excel e respostas em CSV (sem e-mail).

## LGPD

- Tela e rotas só para admin e master. Nenhum dado pessoal no log técnico.
- Respostas guardadas `pesquisa.retencao_meses` (24); Configuração → **Simular limpeza das respostas antigas** mostra quantas e só então
  oferece apagar.
- "Apagar pessoa": o site apaga o e-mail das respostas; o painel tira a ligação do convite com o ingresso da pessoa (a resposta fica anônima).
- O painel não guarda o e-mail de quem responde nem o segredo do webhook.

## Ordem de deploy

1. **Site primeiro** (plugin 1.55.0: webhook, busca, convite, `entrada_em`). Painel antigo com site novo: nada muda.
2. Painel (migração 270). Painel novo com site antigo: a tela diz "O site ainda não recebe a pesquisa…" e nenhum convite sai.
3. Configurar: publicar o formulário, webhook + segredo, IDs dos TR35/TR36 no Sender, conferir `pesquisa.tally_url`, aviso de privacidade,
   simular os convites e só então ligar `pesquisa.envio_ativo`.
