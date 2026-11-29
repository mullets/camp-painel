// CAMP-MELHORIAS-18 (29/11/2026): digitando "TR3" na busca de E-mails → Modelos do Sender ("TR, nome ou variável") o painel trocou
// de tela (3 = Fundos). Atalho de uma tecla nunca vale dentro de campo de texto nem logo depois de digitar num campo.
//  [A] digitar "TR3" na busca de Modelos do Sender: fica na tela e o texto fica no campo
//  [B] em contenteditable, "3" não troca de tela
//  [C] se o foco escapa no meio da digitação (blur logo depois de "TR"), o "3" seguinte não troca de tela
//  [D] fora de campo, sem digitação recente, "3" continua abrindo Fundos (o atalho segue valendo)
// Uso (servidor PRÓPRIO; não use rodar_um.sh em paralelo):
//   CAMP_DB_PATH=/dev/shm/x/m.db python3 tests/semear_banco_teste.py
//   (cd backend && CAMP_DB_PATH=/dev/shm/x/m.db CAMP_COOKIE_SECURE=false python3 -m uvicorn app.main:app --port 8811)
//   CAMP_BASE=http://127.0.0.1:8811 node tests/navegador_atalhos_campo.js
const { chromium } = require(process.env.PLAYWRIGHT_MOD || '/opt/node22/lib/node_modules/playwright');
const BASE = process.env.CAMP_BASE || 'http://127.0.0.1:8811';
const problemas = [], linhas = [];
const chk = (ok, msg) => { linhas.push((ok ? 'ok    ' : 'FALHA ') + msg); if (!ok) problemas.push(msg); };
(async () => {
  const browser = await chromium.launch(process.env.CHROME ? { executablePath: process.env.CHROME } : {});
  const erros = [];
  try {
    const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 });
    const P = await ctx.newPage();
    P.on('pageerror', e => erros.push('pageerror: ' + e.message));
    await P.goto(BASE + '/');
    await P.fill('#lg-email', 'rafael@camp.arq.br'); await P.fill('#lg-senha', 'senha-bem-longa-123'); await P.press('#lg-senha', 'Enter');
    await P.waitForFunction(() => typeof EU !== 'undefined' && !!EU, null, { timeout: 15000 });
    const rota = () => P.evaluate(() => location.hash);
    await P.evaluate(() => { location.hash = '#emails/modelos'; });
    await P.waitForSelector('#es-q', { state: 'visible', timeout: 10000 });
    await P.click('#es-q'); await P.keyboard.type('TR3', { delay: 80 }); await P.waitForTimeout(300);
    chk((await rota()) === '#emails/modelos' && (await P.inputValue('#es-q')) === 'TR3', '[A] "TR3" na busca de Modelos do Sender fica no campo e na tela');
    await P.evaluate(() => { const d = document.createElement('div'); d.id = 't-ce'; d.contentEditable = 'true'; d.textContent = 'x'; document.querySelector('.content.on').prepend(d); });
    await P.click('#t-ce'); await P.keyboard.press('3'); await P.waitForTimeout(300);
    chk((await rota()) === '#emails/modelos', '[B] "3" num contenteditable não troca de tela');
    await P.evaluate(() => document.getElementById('t-ce').remove());
    await P.evaluate(() => { location.hash = '#emails/modelos'; }); await P.waitForSelector('#es-q', { state: 'visible', timeout: 10000 });
    await P.fill('#es-q', ''); await P.click('#es-q'); await P.keyboard.type('TR', { delay: 60 });
    await P.evaluate(() => document.activeElement.blur());
    await P.keyboard.press('3'); await P.waitForTimeout(300);
    chk((await rota()) === '#emails/modelos', '[C] foco escapou no meio da digitação: o "3" seguinte não troca de tela');
    await P.waitForTimeout(1700);
    await P.locator('body').click({ position: { x: 700, y: 5 } }).catch(() => {});
    await P.evaluate(() => document.activeElement && document.activeElement.blur && document.activeElement.blur());
    await P.keyboard.press('3'); await P.waitForTimeout(500);
    chk((await rota()).startsWith('#fundos'), '[D] fora de campo, "3" continua abrindo Fundos');
  } catch (e) { problemas.push('erro: ' + e.message); }
  finally { await browser.close(); }
  for (const e of erros) problemas.push(e);
  console.log(linhas.join('\n'));
  if (problemas.length) { console.log('\nFALHOU:\n- ' + problemas.join('\n- ')); process.exit(1); }
  console.log('\nTUDO OK'); })();
