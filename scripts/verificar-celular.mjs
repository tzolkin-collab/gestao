// Percorre as telas do app em tamanho de celular e aponta o que quebra no layout.
// Uso: node scripts/verificar-celular.mjs [endereço] [pasta-de-saída]   (Node 22+, Chrome ou Edge)
// Use uma cópia de teste com dados de exemplo (python -m gestao.seed), nunca os dados reais.
// Sai com código 1 se alguma tela rolar para o lado, tiver conteúdo cortado ou erro de script.
import { mkdirSync, mkdtempSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { openBrowser, sleep } from './navegador.mjs';

const base = process.argv[2] ?? 'http://127.0.0.1:8411';
const out = process.argv[3] ?? mkdtempSync(join(tmpdir(), 'celular-'));
mkdirSync(out, { recursive: true });
const SIZES = [[390, 664], [360, 640], [768, 1024]];
const ROUTES = [
  '/', '/c/tarefas', '/c/projetos', '/c/lancamentos', '/c/metas', '/c/contatos', '/c/reunioes',
  '/calendario', '/financeiro', '/linha-do-tempo', '/drive', '/comunicacoes', '/cadastros',
  '/integracoes', '/marketplace', '/pc', '/ia', '/ia/notas', '/ia/agendados', '/ia/plugins',
];
// Depois de abrir a tela, o que uma pessoa toca: [tela, nome, código que faz o toque].
const TAPS = [
  ['/', 'menu', `document.querySelector('.sidebar-toggle')?.click()`],
  ['/', 'busca', `document.querySelector('.dock-orb')?.click()`],
  ['/c/tarefas', 'ficha', `document.querySelector('.row-link')?.click()`],
  ['/c/tarefas', 'nova', `document.querySelector('.new-bar')?.click()`],
  ['/c/tarefas', 'filtros', `[...document.querySelectorAll('.topbar-pill .icon-btn')].at(-1)?.click()`],
  ['/c/projetos', 'ficha', `document.querySelector('.open-btn')?.click()`],
  ['/c/lancamentos', 'ficha', `document.querySelector('.open-btn')?.click()`],
  ['/c/lancamentos', 'fim', `[...document.querySelectorAll('.main, main, .scroll')].forEach((e) => { e.scrollTop = e.scrollHeight; })`],
  ['/financeiro', 'fim', `[...document.querySelectorAll('.main, main, .scroll')].forEach((e) => { e.scrollTop = e.scrollHeight; })`],
  ['/integracoes', 'ia', `[...document.querySelectorAll('main a, main button')].find((e) => e.textContent.trim() === 'IA')?.click()`],
  ['/integracoes', 'ambientes', `[...document.querySelectorAll('main a, main button')].find((e) => e.textContent.trim() === 'Ambientes')?.click()`],
  ['/marketplace', 'traz', `document.querySelectorAll('summary').forEach((e) => e.click())`],
  ['/ia', 'painel', `[...document.querySelectorAll('.topbar .icon-btn:not([data-theme-toggle])')].at(-1)?.click()`],
  ['/ia/notas', 'painel', `[...document.querySelectorAll('.topbar .icon-btn:not([data-theme-toggle])')].at(-1)?.click()`],
];
// Roda dentro da página: devolve o que está fora do lugar.
function inspect() {
  const w = document.documentElement.clientWidth;
  const h = innerHeight;
  const name = (e) => `${e.tagName.toLowerCase()}${e.id ? `#${e.id}` : ''}${[...e.classList].slice(0, 3).map((c) => `.${c}`).join('')}`;
  const text = (e) => (e.innerText || e.getAttribute('aria-label') || '').trim().replace(/\s+/g, ' ').slice(0, 40);
  const shown = (e) => e.checkVisibility({ opacityProperty: true, visibilityProperty: true });
  const scrolls = (e) => {
    for (let p = e.parentElement; p; p = p.parentElement) {
      if (/auto|scroll/.test(getComputedStyle(p).overflowX) && p.scrollWidth > p.clientWidth) return true;
    }
    return false;
  };
  // Barra presa, folha ou janela aberta por cima, e a linha inteira que abre o registro: de propósito.
  const inFront = (e) => {
    if (e.closest('dialog, .open-btn, [data-open]')) return true;
    for (let p = e; p; p = p.parentElement) if (/fixed|sticky/.test(getComputedStyle(p).position)) return true;
    return false;
  };
  const off = []; const cut = []; const small = []; const covered = [];
  for (const e of document.body.querySelectorAll('*')) {
    if (!shown(e) || e.closest('svg') && e.tagName !== 'svg') continue;
    const r = e.getBoundingClientRect();
    if (!r.width || !r.height) continue;
    const s = getComputedStyle(e);
    if (r.left < w && r.right > w + 1 && r.right > 0 && !scrolls(e)) off.push(`${name(e)} passa ${Math.round(r.right - w)}px «${text(e)}»`);
    const own = [...e.childNodes].some((n) => n.nodeType === 3 && n.data.trim());
    if (own && s.overflowX === 'hidden' && s.textOverflow !== 'ellipsis' && e.scrollWidth > e.clientWidth + 2) cut.push(`${name(e)} «${text(e)}»`);
    if (e.matches('button, a.btn, [role=button], [role=tab], select, input:not([type=hidden]):not([type=checkbox]):not([type=radio])') && r.top < h && r.bottom > 0 && r.left >= 0 && r.right <= w) {
      // Alvo ampliado por um ::after invisível (`inset` negativo) conta com a sobra.
      const extra = getComputedStyle(e, '::after');
      const grow = extra.content !== 'none' && extra.position === 'absolute' ? Math.max(0, -parseFloat(extra.top) || 0) * 2 : 0;
      if (Math.min(r.width, r.height) + grow < 28) small.push(`${name(e)} ${Math.round(r.width)}x${Math.round(r.height)} «${text(e)}»`);
      const x = r.left + r.width / 2; const y = r.top + r.height / 2;
      const top = y > 0 && y < h ? document.elementFromPoint(x, y) : null;
      if (top && !e.contains(top) && !top.contains(e) && !top.closest('label') && !inFront(top)) covered.push(`${name(e)} «${text(e)}» sob ${name(top)}`);
    }
  }
  const side = Math.max(document.documentElement.scrollWidth, document.body.scrollWidth) - w;
  return { side, off: off.slice(0, 6), cut: cut.slice(0, 6), small: small.slice(0, 8), covered: covered.slice(0, 6), height: document.documentElement.scrollHeight };
}

const browser = await openBrowser();
const jobs = SIZES.flatMap(([w, h]) => [
  ...ROUTES.map((route) => ({ w, h, route, tap: '' })),
  ...(w === 390 ? TAPS : []).map(([route, tap, code]) => ({ w, h, route, tap, code })),
]);
const results = [];
async function worker() {
  const t = await browser.tab(base);
  for (let job = jobs.shift(); job; job = jobs.shift()) {
    const { w, h, route, tap, code } = job;
    t.errors.length = 0;
    await t.send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: 1, mobile: true });
    await t.send('Emulation.setTouchEmulationEnabled', { enabled: true });
    await t.send('Page.navigate', { url: base + route });
    await sleep(1200);
    if (code) { await t.send('Runtime.evaluate', { expression: code, userGesture: true }); await sleep(700); }
    const { result } = await t.send('Runtime.evaluate', { expression: `(${inspect})()`, returnByValue: true });
    const png = await t.send('Page.captureScreenshot', { format: 'png' });
    const file = `${w}${route.replaceAll('/', '_')}${tap && `-${tap}`}.png`;
    writeFileSync(join(out, file), Buffer.from(png.result.data, 'base64'));
    results.push({ w, route: tap ? `${route} › ${tap}` : route, ...(result.result?.value ?? { side: -1, off: [], cut: [], small: [], covered: [] }), errors: [...new Set(t.errors)] });
  }
  t.close();
}
await Promise.all([1, 2, 3, 4, 5, 6].map(worker));
browser.close();

results.sort((a, b) => a.w - b.w || a.route.localeCompare(b.route));
let bad = 0;
for (const r of results) {
  const serious = r.side > 0 || r.off.length || r.cut.length || r.errors.length;
  if (serious) bad += 1;
  const lines = [
    r.side > 0 && `rola ${r.side}px para o lado`, ...r.off.map((x) => `fora: ${x}`), ...r.cut.map((x) => `cortado: ${x}`),
    ...r.covered.map((x) => `coberto: ${x}`), ...r.small.map((x) => `toque pequeno: ${x}`), ...r.errors.map((x) => `erro: ${x}`),
  ].filter(Boolean);
  if (lines.length) console.log(`\n${serious ? '✗' : '·'} ${r.w}px ${r.route}\n   ${lines.join('\n   ')}`);
}
writeFileSync(join(out, 'resultado.json'), JSON.stringify(results, null, 1));
console.log(`\n${results.length} telas, ${bad} com problema sério. Imagens em ${out}`);
process.exit(bad ? 1 : 0);
