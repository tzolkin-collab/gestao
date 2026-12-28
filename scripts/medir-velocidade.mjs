// Mede a abertura das telas num celular simulado: processador 4x mais lento e rede 4G
// (9 Mb/s, 170 ms por ida). Uma aba por vez, para uma medida não atrapalhar a outra.
// Uso: node scripts/medir-velocidade.mjs [endereço] [saida.json]
import { writeFileSync } from 'node:fs';
import { openBrowser, sleep } from './navegador.mjs';

const base = process.argv[2] ?? 'http://127.0.0.1:8411';
const ROUTES = ['/', '/c/tarefas', '/c/lancamentos', '/c/projetos', '/calendario', '/financeiro', '/linha-do-tempo', '/ia', '/ia/notas'];
const UA = 'Mozilla/5.0 (Linux; Android 15; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Mobile Safari/537.36';
const browser = await openBrowser();
const rows = [];
async function open(t, route) {
  let bytes = 0; let last = performance.now(); let live = 0;
  t.on['Network.requestWillBeSent'] = () => { live += 1; last = performance.now(); };
  t.on['Network.loadingFinished'] = (p) => { live -= 1; bytes += p.encodedDataLength; last = performance.now(); };
  t.on['Network.loadingFailed'] = () => { live -= 1; };
  await t.send('Page.navigate', { url: base + route });
  const start = performance.now();
  while (performance.now() - start < 12000 && !(live <= 0 && performance.now() - last > 700)) await sleep(100);
  const { result } = await t.send('Runtime.evaluate', { returnByValue: true, awaitPromise: true, expression: `new Promise((done) => {
    const out = { lcp: 0, travado: 0 };
    new PerformanceObserver((l) => l.getEntries().forEach((e) => { out.lcp = e.startTime; })).observe({ type: 'largest-contentful-paint', buffered: true });
    new PerformanceObserver((l) => l.getEntries().forEach((e) => { out.travado += Math.max(0, e.duration - 50); })).observe({ type: 'longtask', buffered: true });
    const n = performance.getEntriesByType('navigation')[0];
    setTimeout(() => done({ ...out, pronto: n.domContentLoadedEventEnd, elementos: document.querySelectorAll('*').length }), 60);
  })` });
  return { ...result.result.value, kb: bytes / 1024 };
}
const only = process.env.TELAS?.split(',') ?? ROUTES;
for (const route of only) {
  const t = await browser.tab(base);
  await t.send('Network.setUserAgentOverride', { userAgent: UA, userAgentMetadata: { platform: 'Android', platformVersion: '15', architecture: '', model: 'Pixel 8', mobile: true } });
  await t.send('Emulation.setDeviceMetricsOverride', { width: 390, height: 664, deviceScaleFactor: 2, mobile: true });
  await t.send('Emulation.setCPUThrottlingRate', { rate: 4 });
  await t.send('Network.emulateNetworkConditions', { offline: false, latency: 170, downloadThroughput: 9e6 / 8, uploadThroughput: 3e6 / 8 });
  await t.send('Network.clearBrowserCache');
  const cold = await open(t, route);
  const warm = await open(t, route);
  rows.push({ route, cold, warm });
  t.close();
}
browser.close();
const ms = (v) => `${(v / 1000).toFixed(1)}s`.padStart(6);
console.log('tela'.padEnd(17), '1ª vez: aparece  baixou |  depois: aparece  travado  baixou  elementos');
for (const { route, cold, warm } of rows) {
  console.log(route.padEnd(17), ms(cold.lcp).padStart(15), `${Math.round(cold.kb)}KB`.padStart(8), '|', ms(warm.lcp).padStart(15), ms(warm.travado).padStart(8), `${Math.round(warm.kb)}KB`.padStart(8), String(warm.elementos).padStart(8));
}
if (process.argv[3]) writeFileSync(process.argv[3], JSON.stringify(rows, null, 1));
process.exit(0);
