// CAMP-MELHORIAS-24 (29/11/2026): Vouchers de desconto → abrir campanha → "Salvar campanha" gravava (lista "Ativa"), mas a janela
// perguntava na hora "Sair sem salvar? Há alterações não salvas" e o selo "Alterações não salvas" ficava aceso.
//  [A] mudar o % e salvar: grava, a janela reabre sem a pergunta e sem o selo
//  [B] depois de salvar, fechar a janela não pergunta nada
//  [C] mudar e fechar SEM salvar continua perguntando (a proteção segue valendo)
// Uso (servidor PRÓPRIO; não use rodar_um.sh em paralelo):
//   CAMP_DB_PATH=/dev/shm/x/m.db python3 tests/semear_banco_teste.py
//   (cd backend && CAMP_DB_PATH=/dev/shm/x/m.db CAMP_COOKIE_SECURE=false python3 -m uvicorn app.main:app --port 8811)
//   CAMP_DB_PATH=/dev/shm/x/m.db CAMP_BASE=http://127.0.0.1:8811 node tests/navegador_vouchers_salvar.js
const { execFileSync } = require('child_process');
const { chromium } = require(process.env.PLAYWRIGHT_MOD || '/opt/node22/lib/node_modules/playwright');
const BASE = process.env.CAMP_BASE || 'http://127.0.0.1:8811', DB = process.env.CAMP_DB_PATH;
const problemas = [], linhas = [];
const chk = (ok, msg) => { linhas.push((ok ? 'ok    ' : 'FALHA ') + msg); if (!ok) problemas.push(msg); };
if (!DB) { console.error('informe CAMP_DB_PATH (o mesmo banco do servidor)'); process.exit(2); }
const py = c => execFileSync('python3', ['-c', 'import sqlite3,sys\ncon=sqlite3.connect(sys.argv[1])\n' + c, DB], { encoding: 'utf-8' }).trim();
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
    await P.evaluate(() => { location.hash = '#vouchers'; });
    await P.waitForSelector('#v-vouchers tr[data-vch-abrir]', { timeout: 15000 });
    const id = py("print(con.execute(\"SELECT id FROM voucher_campanha WHERE slug='pesquisa-acervo-online'\").fetchone()[0])");
    await P.click(`#v-vouchers tr[data-vch-abrir="${id}"]`);
    await P.waitForSelector('#vch-f-pct', { timeout: 10000 });
    await P.fill('#vch-f-pct', '9');
    chk(await P.evaluate(() => temAlteracoes('drawer')), '[A] mudar o % marca a janela como alterada');
    await P.click('[data-vch-acao="salvar"]');
    await P.waitForFunction(() => document.getElementById('vch-f-pct') && document.getElementById('vch-f-pct').value === '9' || !!document.getElementById('conf-ov'), null, { timeout: 10000 });
    await P.waitForTimeout(600);
    chk(py(`print(con.execute("SELECT pct FROM voucher_campanha WHERE id=${id}").fetchone()[0])`) === '9', '[A] a campanha foi gravada (9%)');
    const conf = await P.locator('#conf-ov').count();
    chk(conf === 0, '[A] depois de salvar NÃO aparece "Sair sem salvar?"');
    if (conf) await P.click('#conf-ov [data-conf="sim"]').catch(() => {});
    await P.waitForTimeout(300);
    chk(!(await P.evaluate(() => document.getElementById('dirty-state').classList.contains('on') && document.getElementById('dirty-state').textContent.includes('não salvas'))), '[A] o selo "Alterações não salvas" não fica aceso');
    await P.evaluate(() => closeDrawer());
    await P.waitForTimeout(300);
    chk(await P.locator('#conf-ov').count() === 0 && !(await P.evaluate(() => mainEl.classList.contains('with-drawer'))), '[B] fechar depois de salvar não pergunta nada');
    await P.click(`#v-vouchers tr[data-vch-abrir="${id}"]`);
    await P.waitForSelector('#vch-f-pct', { timeout: 10000 });
    await P.fill('#vch-f-pct', '8');
    await P.evaluate(() => closeDrawer());
    await P.waitForTimeout(300);
    chk(await P.locator('#conf-ov').count() === 1, '[C] mudar e fechar sem salvar continua perguntando "Sair sem salvar?"');
    py(`con.execute("UPDATE voucher_campanha SET pct=7 WHERE id=${id}"); con.commit()`);
  } catch (e) { problemas.push('erro: ' + e.message); }
  finally { await browser.close(); }
  for (const e of erros) problemas.push(e);
  console.log(linhas.join('\n'));
  if (problemas.length) { console.log('\nFALHOU:\n- ' + problemas.join('\n- ')); process.exit(1); }
  console.log('\nTUDO OK'); })();
