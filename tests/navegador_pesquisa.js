// CAMP-PESQUISA (29/11/2026): tela Pesquisa de público no navegador de verdade (Playwright + Chromium) com um SITE FALSO e ~150 respostas
// FALSAS (tests/pesquisa_semente.py; dado de exemplo só aqui, nunca em produção). Rafael: "Faça o painel de pesquisas de satisfação, onde
// ficam os resultados, gráficos de público etc., bem bom pra relatórios".
//  [A] só admin/master: operador recebe "Sem acesso"; Ingressos e Relatórios levam à tela
//  [B] sem respostas: a tela explica como as respostas chegam (nenhum dado de exemplo)
//  [C] Sincronizar agora: números do topo (n, satisfação, NPS com a barra dividida, comparação ▲/▼), gráficos SVG com título/aria e "Ver como tabela"
//  [D] filtros no endereço (período, sessão, comparar) e recarregar mantém; sessão com poucas respostas mostra os números com o aviso "Poucas respostas"
//  [E] Respostas abertas: busca, "Só detratores", tema marcado à mão fica gravado
//  [F] Convites: Enviar para visitas anteriores simula (e-mails mascarados, nada sai) e depois envia só a quem entrou pela portaria
//  [G] Gerar relatório: página A4 com CAMP, período, n, método e limites, trechos sem e-mail/telefone (PDF e PNG)
//  [H] prints a 1440 nos temas escuro e claro; nenhum erro de JavaScript
// Uso (servidor PRÓPRIO na porta 8795; o site falso sobe aqui na 8796):
//   CAMP_DB_PATH=/dev/shm/pq/m.db python3 tests/semear_banco_teste.py
//   (cd backend && CAMP_DB_PATH=/dev/shm/pq/m.db CAMP_COOKIE_SECURE=false CAMP_SITE_PAUSA_MS=0 python3 -m uvicorn app.main:app --port 8795)
//   CAMP_DB_PATH=/dev/shm/pq/m.db CAMP_BASE=http://127.0.0.1:8795 PRINTS=/caminho node tests/navegador_pesquisa.js
const http = require('http');
const fs = require('fs');
const path = require('path');
const { execFileSync } = require('child_process');
const { chromium } = require(process.env.PLAYWRIGHT_MOD || '/opt/node22/lib/node_modules/playwright');
const BASE = process.env.CAMP_BASE || 'http://127.0.0.1:8795', DB = process.env.CAMP_DB_PATH, PORTA_SITE = +(process.env.SITE_PORTA || 8796);
const PRINTS = process.env.PRINTS || '';
let CHROME = process.env.CHROME || '/opt/pw-browsers/chromium';
if (fs.existsSync(CHROME) && fs.statSync(CHROME).isDirectory()) {
  const cands = [CHROME + '/chrome-linux64/chrome', CHROME + '/chrome-linux/chrome', CHROME + '/chrome'];
  CHROME = cands.find(c => fs.existsSync(c)) || (() => { const d = fs.readdirSync('/opt/pw-browsers').filter(x => /^chromium-\d+$/.test(x)).sort().pop(); return `/opt/pw-browsers/${d}/chrome-linux64/chrome`; })();
}
const problemas = [], linhas = [];
const chk = (ok, msg) => { linhas.push((ok ? 'ok    ' : 'FALHA ') + msg); if (!ok) problemas.push(msg); };
if (!DB) { console.error('informe CAMP_DB_PATH (o mesmo banco do servidor)'); process.exit(2); }
const RAIZ = path.resolve(__dirname, '..');
const py = (codigo, ...a) => execFileSync('python3', ['-c', 'import sqlite3,sys,json\ncon=sqlite3.connect(sys.argv[1])\n' + codigo + '\ncon.commit()', DB, ...a], { encoding: 'utf-8', stdio: ['ignore', 'pipe', 'inherit'] }).trim();
const hoje = new Date();
const RESPOSTAS = JSON.parse(execFileSync('python3', ['-c', `import sys,json,datetime;sys.path.insert(0,${JSON.stringify(path.join(RAIZ, 'tests'))});import pesquisa_semente as s;print(json.dumps(s.gerar(150, datetime.date.today())))`], { encoding: 'utf-8' }));
// uma resposta com dado pessoal no texto: o relatório tem de tirar
RESPOSTAS[0].campos.find(c => /^4\./.test(c.rotulo)).valor = 'A mediadora Maria Fernanda Souza foi ótima, meu contato é joao@exemplo.com ou (11) 98888-7777, adorei a luz natural da sala.';
RESPOSTAS[0].campos.find(c => /^3\./.test(c.rotulo)).valor = 10;

// ---------------- site falso (contrato 1.40) ----------------
const site = { convites: [], servir: false };
const servidor = http.createServer((req, res) => {
  let corpo = ''; req.on('data', c => corpo += c); req.on('end', () => {
    const j = (s, o) => { res.writeHead(s, { 'Content-Type': 'application/json' }); res.end(JSON.stringify(o)); };
    const u = new URL(req.url, 'http://x');
    if (u.pathname === '/wp-json/camp/v1/painel/pesquisas') return j(200, { itens: site.servir ? RESPOSTAS : [], agora: new Date().toISOString() });
    if (u.pathname === '/wp-json/camp/v1/painel/pesquisa/config') return j(200, { segredo_configurado: true, webhook_url: 'https://camp.arq.br/wp-json/camp/v1/pesquisa/tally', template_configurado: true, lembrete_configurado: true });
    if (u.pathname === '/wp-json/camp/v1/painel/pesquisa/convite') { const b = JSON.parse(corpo || '{}'); site.convites.push(b); return j(200, { ok: true, enviado: !b.simular, simulado: !!b.simular, destino: 'pessoa', template: b.lembrete ? 'TR36' : 'TR35' }); }
    j(404, { code: 'rest_no_route', message: 'Nenhuma rota' });
  });
});

async function entrar(browser, email, senha, erros, o = {}) {
  const ctx = await browser.newContext({ viewport: { width: o.w || 1440, height: o.h || 900 }, deviceScaleFactor: 1, colorScheme: o.esquema || 'light' });
  const page = await ctx.newPage();
  page.on('console', m => { const url = ((m.location() || {}).url || ''); if (m.type() === 'error' && !/\/api\/auth\/eu$|\/favicon\.ico$/.test(url) && !/status of 40[13]/.test(m.text())) erros.push(email + ': ' + m.text()); });
  page.on('pageerror', e => erros.push(email + ': pageerror: ' + e.message));
  await page.goto(BASE + '/');
  await page.fill('#lg-email', email); await page.fill('#lg-senha', senha); await page.press('#lg-senha', 'Enter');
  await page.waitForFunction(() => typeof EU !== 'undefined' && !!EU, null, { timeout: 15000 });
  return { ctx, page };
}
const esperarResultados = P => P.waitForFunction(() => { const el = document.getElementById('pq-resultados'); return el && !/Carregando/.test(el.textContent) && el.textContent.length > 20; }, null, { timeout: 15000 });
async function print(P, nome, tema) {
  if (!PRINTS) return;
  await P.evaluate(t => { document.documentElement.setAttribute('data-theme', t); }, tema);
  const vp = P.viewportSize();
  const alto = await P.evaluate(() => { const m = document.querySelector('.main'); if (m) m.scrollTop = 0; return Math.max(900, (m ? m.scrollHeight : document.body.scrollHeight) + 40); });
  await P.setViewportSize({ width: vp.width, height: Math.min(alto, 9000) });
  await P.waitForTimeout(250);
  await P.screenshot({ path: path.join(PRINTS, nome) });
  await P.setViewportSize(vp);
}

(async () => {
  await new Promise(r => servidor.listen(PORTA_SITE, '127.0.0.1', r));
  const d = n => { const x = new Date(hoje.getTime() - n * 864e5); return x.toISOString().slice(0, 10); };
  py(`for k,v in (('wp.url','http://127.0.0.1:${PORTA_SITE}'),('wp.usuario','painel'),('wp.app_password','xxxx yyyy'),('pesquisa.coleta_min','0')):
    con.execute("INSERT INTO configuracao (chave, valor, descricao, sensivel) VALUES (?,?,?,0) ON CONFLICT(chave) DO UPDATE SET valor=excluded.valor",(k,v,k))
ing=[(701,'${d(3)}','10:00','pago',2,'ana.visitante@exemplo.org','Ana Visitante'),(702,'${d(5)}','14:00','pago',0,'beto.semcheckin@exemplo.org','Beto Sem Entrada'),
     (703,'${d(6)}','14:00','cancelado',1,'carla.cancelada@exemplo.org','Carla Cancelada'),(704,'${d(45)}','10:00','pago',1,'davi.antigo@exemplo.org','Davi Antigo'),
     (705,'${d(8)}','16:00','gratuito',1,'eva.compra@exemplo.org','Eva Compra Antiga')]
for sid,data,hora,sit,ent,em,nome in ing:
    con.execute("INSERT OR REPLACE INTO ingresso (site_id, ref, casa, visita, data, hora, nome, email, pessoas, entraram, preco, total, situacao, codigo) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",(sid,'R'+str(sid),'JM','Visita',data,hora,nome,em,2,ent,100,100,sit,'C'+str(sid)))
con.execute("INSERT OR REPLACE INTO ingresso_pessoa (site_id,n,nome,email,tipo,entrou,entrou_em,anonimizado) VALUES (701,1,'Ana Visitante','ana.visitante@exemplo.org','inteira',1,?,0)",('${d(3)} 13:20:00',))
con.execute("INSERT OR REPLACE INTO ingresso_pessoa (site_id,n,nome,email,tipo,entrou,entrou_em,anonimizado) VALUES (701,2,'Bia Acompanhante','bia.acomp@exemplo.org','meia',1,?,0)",('${d(3)} 13:21:00',))`);
  const browser = await chromium.launch({ executablePath: CHROME });
  const erros = [];
  try {
    // ---------------- [A] papéis ----------------
    const op = await entrar(browser, 'operador@camp.arq.br', 'senha-operador-123', erros);
    await op.page.goto(BASE + '/#pesquisa/resultados'); await op.page.waitForTimeout(800);
    chk(/Sem acesso/.test(await op.page.locator('body').textContent()), '[A] operador abre #pesquisa e recebe "Sem acesso"');
    await op.ctx.close();
    const { ctx, page: P } = await entrar(browser, 'rafael@camp.arq.br', 'senha-bem-longa-123', erros);
    await P.goto(BASE + '/#ingressos'); await P.waitForTimeout(500);
    chk(await P.locator('#v-ingressos a[href="#pesquisa/resultados"]').isVisible(), '[A] Ingressos tem o botão Pesquisa de público');
    await P.click('#v-ingressos a[href="#pesquisa/resultados"]');
    // ---------------- [B] vazio ----------------
    await esperarResultados(P);
    const vazio = await P.locator('#pq-resultados').textContent();
    chk(/Ainda não há respostas/.test(vazio) && /portaria/.test(vazio) && /Nada de dado de exemplo/.test(vazio), '[B] sem respostas: explica como chegam (portaria, convite, Tally) e não mostra exemplo');
    // ---------------- [C] sincronizar e números ----------------
    site.servir = true;
    await P.click('#pq-sinc');
    await P.waitForFunction(() => document.querySelector('#pq-resultados .pq-kpis'), null, { timeout: 15000 });
    const kp = await P.locator('#pq-resultados .pq-kpis').textContent();
    chk(/Respostas/.test(kp) && /Satisfação geral/.test(kp) && /NPS/.test(kp) && /promotores/.test(kp) && /Taxa de resposta/.test(kp) && /Voltaria/.test(kp) && /dificuldade/.test(kp), '[C] seis números do topo (respostas, satisfação, NPS com promotores/neutros/detratores, taxa de resposta, voltaria, dificuldade)');
    chk(/[▲▼=] /.test(kp) && /em relação a/.test(kp), '[C] comparação com o período anterior em texto (▲/▼)');
    const figs = await P.$$eval('#pq-resultados .pq-fig', fs_ => fs_.map(f => ({ t: f.querySelector('h3').textContent, aria: f.querySelector('.pq-g').getAttribute('role') === 'img' && !!f.querySelector('.pq-g').getAttribute('aria-labelledby'), svg: !!f.querySelector('svg') })));
    const tit = figs.map(f => f.t).join(' | ');
    chk(figs.length >= 14 && figs.every(f => f.aria), '[C] gráficos com título e aria (role=img, aria-labelledby): ' + figs.length);
    chk(['Satisfação geral ao longo do tempo', 'NPS ao longo do tempo', 'Aspectos da visita', 'Impacto da visita', 'Faixa etária', 'Escolaridade', 'Relação com a arquitetura', 'Frequência', 'Principal motivação', 'Atividades de interesse', 'Canais preferidos', 'Como conheceu a CAMP × como soube da visita', 'De onde vêm', 'Dificuldades por tipo'].every(t => tit.includes(t)), '[C] todos os gráficos pedidos: ' + tit);
    await P.click('#pq-resultados [data-pq-tab="asp"]');
    chk(await P.locator('#pq-resultados [data-pq-fig="asp"] .pq-t table').isVisible() && !(await P.locator('#pq-resultados [data-pq-fig="asp"] .pq-g').isVisible()), '[C] "Ver como tabela" troca o gráfico pela tabela');
    await P.click('#pq-resultados [data-pq-tab="asp"]');
    chk(!/ffffff|#000000/i.test(await P.$eval('#pq-resultados .pq-linha .serie', e => getComputedStyle(e).stroke)), '[C] linha usa o token de cor (não preto/branco fixo)');
    await print(P, 'pesquisa-resultados-claro-1440.png', 'light');
    await print(P, 'pesquisa-resultados-escuro-1440.png', 'dark');
    await P.evaluate(() => document.documentElement.setAttribute('data-theme', 'light'));
    // ---------------- [D] filtros no endereço ----------------
    await P.selectOption('#pq-preset', 'ano'); await esperarResultados(P); await P.waitForTimeout(400);
    chk(/p=ano/.test(await P.evaluate(() => location.hash)), '[D] período vai para o endereço (p=ano)');
    await P.uncheck('#pq-comp'); await P.waitForTimeout(400);
    chk(/c=0/.test(await P.evaluate(() => location.hash)) && !/em relação a/.test(await P.locator('#pq-resultados .pq-kpis').textContent()), '[D] sem comparar: c=0 e os números ficam sem ▲/▼');
    await P.reload(); await P.waitForFunction(() => typeof EU !== 'undefined' && !!EU); await esperarResultados(P); await P.waitForTimeout(300);
    chk(await P.inputValue('#pq-preset') === 'ano' && !(await P.isChecked('#pq-comp')), '[D] recarregar mantém o período e o "comparar"');
    const umaSessao = await P.$eval('#pq-sessao', s => [...s.options].map(o => o.value).filter(Boolean).pop());
    await P.selectOption('#pq-sessao', umaSessao); await P.waitForTimeout(700);
    chk(/Poucas respostas \(n=\d\)/.test(await P.locator('#pq-resultados .pq-aviso').textContent().catch(() => '')) && /\d/.test(await P.locator('#pq-resultados .pq-kpi .v').nth(1).textContent()) && /s=/.test(await P.evaluate(() => location.hash)),
      '[D] sessão com poucas respostas: os números aparecem com o aviso "Poucas respostas (n=…)" e s= no endereço');
    await P.selectOption('#pq-sessao', ''); await P.check('#pq-comp'); await P.selectOption('#pq-preset', 'trimestre'); await P.waitForTimeout(700);
    // ---------------- [E] respostas abertas ----------------
    await P.click('[data-pq-aba="abertas"]');
    await P.waitForFunction(() => document.querySelectorAll('#pq-ab-lista .pq-card').length > 0, null, { timeout: 10000 });
    const total0 = await P.locator('#pq-ab-lista .pq-card').count();
    await P.selectOption('#pq-ab-nota', 'detrator'); await P.waitForTimeout(600);
    const notas = await P.$$eval('#pq-ab-lista .pq-card .meta', ms => ms.map(m => m.textContent));
    chk(notas.length > 0 && notas.length < total0 && notas.every(t => /detrator/.test(t)), '[E] "Só detratores" filtra os cartões');
    await P.selectOption('#pq-ab-nota', ''); await P.fill('#pq-ab-q', 'rampa'); await P.waitForTimeout(800);
    chk(await P.$$eval('#pq-ab-lista .pq-card', cs => cs.length > 0 && cs.every(c => /rampa/i.test(c.textContent))), '[E] a busca acha "rampa" nas respostas');
    await P.fill('#pq-ab-q', ''); await P.waitForTimeout(800);
    const inp = P.locator('#pq-ab-lista .pq-card').first().locator('[data-pq-novo-tema]');
    await inp.fill('Acessibilidade'); await inp.press('Enter'); await P.waitForTimeout(700);
    chk(py(`print(con.execute("SELECT COUNT(*) FROM pesquisa_resposta WHERE temas LIKE '%Acessibilidade%'").fetchone()[0])`) === '1', '[E] tema marcado à mão fica gravado');
    await print(P, 'pesquisa-abertas-claro-1440.png', 'light');
    // ---------------- [F] convites e visitas anteriores ----------------
    await P.evaluate(() => document.documentElement.setAttribute('data-theme', 'light'));
    await P.click('[data-pq-aba="convites"]'); await P.waitForSelector('#pq-retro-sim');
    await P.click('#pq-retro-sim'); await P.waitForSelector('#pq-retro-res table', { timeout: 10000 });
    const prev = await P.locator('#pq-retro-res').textContent();
    chk(/Simulação, nada foi enviado/.test(prev) && /a\*\*\*@exemplo\.org/.test(prev) && !/ana\.visitante@/.test(prev) && site.convites.length === 0, '[F] simulação: e-mails mascarados e nada sai para o site');
    chk(/destinatários: 3/.test(prev) && !/beto|carla|davi/i.test(prev), '[F] só quem entrou pela portaria, nos últimos 30 dias, sem cancelados (Ana, Bia, Eva = 3)');
    await print(P, 'pesquisa-convites-claro-1440.png', 'light');
    await P.click('#pq-retro-env');
    await P.click('#conf-ov [data-conf="sim"]');
    await P.waitForFunction(() => true); for (let i = 0; i < 40 && site.convites.length < 3; i++) await P.waitForTimeout(250);
    chk(site.convites.length === 3 && site.convites.every(c => !c.lembrete && /sessao=JM-/.test(c.link) && /convite=/.test(c.link) && !/@|Ana|Bia|Eva/.test(c.link)), '[F] Enviar: 3 convites (TR35) com link opaco (sessão e convite, sem e-mail nem nome)');
    await P.click('#pq-retro-sim'); await P.waitForTimeout(800);
    chk(/Ninguém a convidar/.test(await P.locator('#pq-retro-res').textContent()), '[F] depois do envio ninguém repete');
    // ---------------- [G] relatório ----------------
    await P.click('[data-pq-aba="resultados"]'); await esperarResultados(P); await P.waitForTimeout(500);
    const [rel] = await Promise.all([ctx.waitForEvent('page'), P.click('#pq-rel')]);
    await rel.waitForFunction(() => /Método e limites/.test(document.body.textContent), null, { timeout: 15000 });
    const rt = await rel.locator('body').textContent();
    chk(/CAMP/.test(rt) && /Período:/.test(rt) && /n = \d+ respostas/.test(rt) && /autorrelatad/.test(rt) && /causa/.test(rt) && /não toda a população/.test(rt), '[G] relatório: CAMP, período, n e nota de método (autorrelatado, não causal, representatividade)');
    chk(!/joao@exemplo\.com|98888|Maria Fernanda/.test(rt), '[G] trechos sem e-mail, telefone ou nome');
    chk(await rel.locator('.pq-kpi').count() === 6 && /Satisfação geral/.test(rt) && /NPS/.test(rt) && /Taxa de resposta/.test(rt) && !/em relação a/.test(rt), '[G] relatório com os seis números do topo (sem a comparação)');
    if (PRINTS) {
      await rel.emulateMedia({ media: 'print' });
      await rel.pdf({ path: path.join(PRINTS, 'pesquisa-relatorio.pdf'), format: 'A4', printBackground: true });
      await rel.setViewportSize({ width: 794, height: 1123 });
      await rel.screenshot({ path: path.join(PRINTS, 'pesquisa-relatorio.png'), fullPage: true });
    }
    await rel.close();
    // ---------------- [H] tema escuro dos convites e erros ----------------
    await P.click('[data-pq-aba="convites"]'); await P.waitForSelector('#pq-retro-sim');
    await print(P, 'pesquisa-convites-escuro-1440.png', 'dark');
    await ctx.close();
  } catch (e) { problemas.push('exceção: ' + (e && e.stack || e)); }
  chk(!erros.length, '[H] nenhum erro de JavaScript' + (erros.length ? ': ' + erros.slice(0, 3).join(' | ') : ''));
  await browser.close(); servidor.close();
  console.log(linhas.join('\n'));
  if (problemas.length) { console.log('\nFALHAS:\n' + problemas.join('\n')); process.exit(1); }
  console.log('\nTUDO OK (' + linhas.length + ' verificações)');
})();
