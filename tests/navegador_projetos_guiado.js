// CAMP-PROJ guiado (28/11/2026). Rafael: "melhore muito o UX e UI, nunca fizemos um projeto e precisamos de toda facilidade possível para fazer".
// Confere, a 1440×900 e a 2000×1100, nos temas claro e escuro: a Visão geral do PRONAC abre com "Onde estamos" (6 fases, Captação atual,
// Proposta e Admissibilidade feitas) e UM próximo passo com botão ("Preencher agora" o prazo de captação); o botão abre o campo na própria
// página com a dica de onde achar; salvar mostra a contagem do prazo na Captação; "Adicionar patrocinador em potencial" entra na lista e
// muda o próximo passo; o guia da fase marca "Feito" com um clique; obrigações agrupadas com progresso (Documentos 3/3 fechado, Acessibilidade
// fechado porque se cumpre na execução); "Registrar avanço" numa meta; "Passar para" mostra a confirmação; sem erro de JS; sem rolagem lateral.
// Uso (servidor PRÓPRIO, porta 9182, banco com tests/semear_banco_teste.py + tests/semente_projetos_guiado.py):
//   TMPDIR=/dev/shm CAMP_BASE=http://127.0.0.1:9182 PRINTS=/dev/shm/prints node tests/navegador_projetos_guiado.js
const fs = require('fs');
const { chromium } = require(process.env.PLAYWRIGHT_MOD || '/opt/node22/lib/node_modules/playwright');
const BASE = process.env.CAMP_BASE || 'http://127.0.0.1:9182';
const PRINTS = process.env.PRINTS || '';
if (PRINTS) fs.mkdirSync(PRINTS, { recursive: true });
const problemas = [], linhas = [];
const chk = (ok, msg) => { linhas.push((ok ? 'ok    ' : 'FALHA ') + msg); if (!ok) problemas.push(msg); };
async function entrar(browser, opts, erros, tema) {
  const ctx = await browser.newContext(opts);
  const page = await ctx.newPage();
  page.on('pageerror', e => erros.push('pageerror: ' + e.message));
  page.on('console', m => { if (m.type() === 'error' && !/status of (40[0-9]|50[0-9])|Failed to load resource|ERR_/.test(m.text())) erros.push('console: ' + m.text()); });
  page.on('dialog', d => d.dismiss().catch(() => {}));
  await page.goto(BASE + '/');
  await page.fill('#lg-email', 'rafael@camp.arq.br'); await page.fill('#lg-senha', 'senha-bem-longa-123'); await page.press('#lg-senha', 'Enter');
  await page.waitForFunction(() => typeof EU !== 'undefined' && !!EU, null, { timeout: 15000 });
  await page.evaluate(t => document.documentElement.setAttribute('data-theme', t), tema);
  return { ctx, page };
}
const semToast = P => P.evaluate(() => { const t = document.getElementById('toast'); if (t) { t.classList.remove('show'); t.style.display = 'none'; } });
const foto = async (P, nome) => { if (!PRINTS) return; await semToast(P);
  await P.addStyleTag({ content: 'html,body{overflow:visible!important;height:auto!important}.app{height:auto!important;grid-template-rows:auto!important}.main,.side{height:auto!important;overflow:visible!important}' }).then(h => h.evaluate(e => e.id = 'print-solto'));
  await P.screenshot({ path: `${PRINTS}/${nome}.png`, fullPage: true }); await P.evaluate(() => document.getElementById('print-solto')?.remove()); };
const semRolagemLateral = P => P.evaluate(() => { const m = document.querySelector('.main') || document.documentElement; return document.documentElement.scrollWidth <= innerWidth + 1 && m.scrollWidth <= m.clientWidth + 1; });
const pronto = P => P.waitForFunction(() => typeof PC !== 'undefined' && PC.det && document.querySelector('.pc-hero'), null, { timeout: 20000 });

(async () => {
  const browser = await chromium.launch({ args: ['--no-sandbox'] });
  let pid = null, interagiu = false;
  for (const [larg, alt] of [[1440, 900], [2000, 1100]]) for (const tema of ['dark', 'light']) {
    const rot = `${larg}-${tema}`, erros = [];
    const { ctx, page: P } = await entrar(browser, { viewport: { width: larg, height: alt }, deviceScaleFactor: 1 }, erros, tema);
    if (!pid) pid = await P.evaluate(async () => (await API('/api/projetos-camp')).projetos[0].id);
    await P.evaluate(id => nav('projetos_camp/' + id), pid); await pronto(P);
    if (!interagiu) {
      const fases = await P.$$eval('.pc-fases li', ls => ls.map(l => l.dataset.e + ':' + l.querySelector('b').textContent));
      chk(fases.length === 6 && fases[2] === 'atual:Captação' && fases[0].startsWith('feita') && fases[1].startsWith('feita'), `${rot}: 6 fases, Captação atual, Proposta e Admissibilidade feitas (${fases.join(', ')})`);
      const passo = await P.$eval('.pc-passo', e => e.innerText);
      chk(/Próximo passo/i.test(passo) && /prazo de captação/i.test(passo), `${rot}: próximo passo = preencher o prazo de captação`);
      chk(await P.$$eval('.pc-grupo > summary', s => s.length) >= 4, `${rot}: obrigações em grupos`);
      const grupos = await P.$$eval('#pc-obrigacoes details.pc-grupo', ds => ds.map(d => [d.querySelector('summary b').textContent, d.open, d.querySelector('.pc-grupo-n').textContent]));
      const g = n => grupos.find(x => x[0] === n) || [];
      chk(g('Documentos enviados ao SALIC')[2] === '3/3' && g('Documentos enviados ao SALIC')[1] === false, `${rot}: Documentos 3/3 e fechado`);
      chk(g('Acessibilidade')[1] === false && g('Direitos')[1] === true, `${rot}: Acessibilidade fechada (execução), Direitos aberto (antes da execução)`);
      chk(await P.$$eval('#pc-obrigacoes select', s => s.length) === 0 && await P.$$eval('#pc-obrigacoes .pc-seg', s => s.length) >= 20, `${rot}: obrigações com botões de situação (sem caixas de seleção)`);
      chk(/As metas são cumpridas na execução/.test(await P.$eval('#pc-metas', e => e.innerText)), `${rot}: metas explicam que 0% é o esperado na captação`);
    }
    await foto(P, `projeto-geral-${rot}`);
    if (!interagiu) {
      interagiu = true;
      await P.click('.pc-passo [data-pc-acao="0"]'); await P.waitForSelector('form.pc-inline[data-campo="prazo_captacao"]', { timeout: 5000 });
      chk(/SALIC/.test(await P.$eval('form.pc-inline[data-campo="prazo_captacao"]', f => f.innerText)), `${rot}: o campo abre na página com a dica de onde achar`);
      await P.screenshot({ path: PRINTS ? `${PRINTS}/campo-na-pagina-${rot}.png` : '/dev/null', clip: await (await P.$('form.pc-inline[data-campo="prazo_captacao"]')).evaluate(f => { f.scrollIntoView({ block: 'center' }); const c = f.closest('.pc-card') || f; const r = c.getBoundingClientRect(); return { x: Math.max(0, r.x - 8), y: Math.max(0, r.y - 8), width: Math.min(innerWidth, r.width + 16), height: r.height + 16 }; }) }).catch(() => {});
      const daqui = await P.evaluate(() => { const d = new Date(); d.setDate(d.getDate() + 45); return d.toISOString().slice(0, 10); });
      await P.fill('form.pc-inline[data-campo="prazo_captacao"] [name=v]', daqui); await P.click('form.pc-inline[data-campo="prazo_captacao"] button[type=submit]');
      await P.waitForFunction(() => PC.det.projeto.prazo_captacao, null, { timeout: 8000 });
      chk(/vence em 4[45] dias/.test(await P.$eval('#pc-captacao', e => e.innerText)), `${rot}: depois de salvar, a Captação mostra a contagem do prazo`);
      chk(!/prazo de captação/i.test(await P.$eval('.pc-passo h3', e => e.textContent)), `${rot}: o próximo passo muda`);
      await P.click('#pc-captacao [data-pc-pot=""]'); await P.waitForSelector('form[data-pc-form="pot"]', { timeout: 5000 });
      await P.fill('form[data-pc-form="pot"] [name=empresa]', 'Empresa Exemplo'); await P.fill('form[data-pc-form="pot"] [name=valor_previsto]', '30000');
      await P.click('form[data-pc-form="pot"] button[type=submit]');
      await P.waitForFunction(() => PC.det.captacao.potenciais === 1, null, { timeout: 8000 });
      chk(/Empresa Exemplo/.test(await P.$eval('#pc-captacao', e => e.innerText)), `${rot}: patrocinador em potencial entra na lista`);
      const ch = await P.$eval('#pc-guia .pc-guia li[data-s="a_fazer"]', l => l.id.replace('pc-guia-', ''));
      await P.click(`#pc-guia [data-pc-guia-sit="${ch}|feita"]`);
      await P.waitForFunction(c => document.querySelector('#pc-guia-' + c)?.dataset.s === 'feita', ch, { timeout: 8000 });
      chk(true, `${rot}: item do guia marcado como feito com um clique (${ch})`);
      await P.click('#pc-metas [data-pc-avanco]'); await P.waitForSelector('form[data-pc-form="avanco"]', { timeout: 5000 });
      await P.fill('form[data-pc-form="avanco"] [name=atual]', '1'); await P.click('form[data-pc-form="avanco"] button[type=submit]');
      await P.waitForFunction(() => PC.det.objetivos.some(o => o.atual === 1), null, { timeout: 8000 });
      chk(true, `${rot}: "Registrar avanço" salva o número da meta`);
      await P.click('[data-pc-fase-avancar]'); await P.waitForTimeout(300);
      chk(/Passar de fase/.test(await P.evaluate(() => document.body.innerText)), `${rot}: "Passar para" pede confirmação`);
      await P.keyboard.press('Escape');
      await foto(P, `projeto-geral-depois-${rot}`);
    }
    chk(await semRolagemLateral(P), `${rot}: sem rolagem lateral`);
    chk(erros.length === 0, `${rot}: sem erro de JavaScript ${erros.join(' | ').slice(0, 300)}`);
    await ctx.close();
  }
  await browser.close();
  console.log(linhas.join('\n'));
  console.log(problemas.length ? `\n${problemas.length} FALHA(S)` : '\nTUDO OK');
  process.exit(problemas.length ? 1 : 0);
})().catch(e => { console.error(e); process.exit(2); });
