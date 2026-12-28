// Abre o Chrome (ou Edge) instalado, sem janela e sem dependências, para os verificadores.
import { spawn } from 'node:child_process';
import { existsSync, mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

export const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

export async function openBrowser() {
  const path = [
    process.env.CHROME_PATH, 'C:/Program Files/Google/Chrome/Application/chrome.exe',
    'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe', '/usr/bin/google-chrome',
    '/usr/bin/chromium', '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  ].find((p) => p && existsSync(p));
  if (!path) throw new Error('Chrome ou Edge não encontrado; defina CHROME_PATH.');
  const port = 9300 + Math.floor(Math.random() * 500);
  const chrome = spawn(path, [
    '--headless=new', `--remote-debugging-port=${port}`, '--no-first-run', '--hide-scrollbars',
    `--user-data-dir=${mkdtempSync(join(tmpdir(), 'chrome-'))}`, 'about:blank',
  ], { stdio: 'ignore' });
  const api = `http://127.0.0.1:${port}/json`;
  for (let i = 0; i < 60; i += 1) {
    try { if ((await fetch(api)).ok) break; } catch { await sleep(150); }
  }
  async function tab(base) {
    const info = await (await fetch(`${api}/new?about:blank`, { method: 'PUT' })).json();
    const ws = new WebSocket(info.webSocketDebuggerUrl);
    await new Promise((r) => { ws.onopen = r; });
    let id = 0; const wait = new Map(); const errors = []; const on = {};
    ws.onmessage = ({ data }) => {
      const m = JSON.parse(data);
      if (m.id) { wait.get(m.id)?.(m); wait.delete(m.id); return; }
      on[m.method]?.(m.params);
      if (m.method === 'Runtime.exceptionThrown') {
        const said = m.params.exceptionDetails.exception?.description?.split('\n')[0] ?? m.params.exceptionDetails.text;
        if (!/Transition was/.test(said)) errors.push(said); // troca de página no meio da animação
      }
      if (m.method === 'Network.responseReceived' && m.params.response.status >= 400) errors.push(`${m.params.response.status} ${m.params.response.url.replace(base, '')}`);
    };
    const send = (method, params = {}) => new Promise((r) => { id += 1; wait.set(id, r); ws.send(JSON.stringify({ id, method, params })); });
    for (const d of ['Page', 'Runtime', 'Network']) await send(`${d}.enable`);
    return { send, errors, on, close: () => ws.close() };
  }
  return { tab, close: () => chrome.kill() };
}
