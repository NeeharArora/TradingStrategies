import { lineChart, barChart, sparkline, legend, svg, dateText } from '/web/charts.js';

/* ---------- small helpers ---------- */
const $app = document.getElementById('app');
const query = new URLSearchParams(location.search);
const DEMO = query.get('demo');                 // "1" = example data, "login" or "setup" = those screens with example data
const store = {
  get(key, fallback) { try { return JSON.parse(localStorage.getItem(`lab.${key}`)) ?? fallback; } catch { return fallback; } },
  set(key, value) { try { localStorage.setItem(`lab.${key}`, JSON.stringify(value)); } catch { /* private window */ } },
};
const state = { health: null, signals: null, signalsError: null, unread: 0, firstMessage: null, onSignals: null };

// All text goes in through text nodes, so data from the server can never become markup.
function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v == null || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k === 'value') el.value = v;
    else el.setAttribute(k, v === true ? '' : v);
  }
  add(el, kids);
  return el;
}
function add(el, kids) {
  for (const kid of kids.flat(3)) if (kid != null && kid !== false) el.append(kid.nodeType ? kid : String(kid));
  return el;
}
const ICONS = {
  logo: 'M3 17l6-7 4 4 8-9', cards: 'M4 5h7v6H4zM13 5h7v6h-7zM4 13h7v6H4zM13 13h7v6h-7z', chat: 'M4 5h16v11H10l-5 4v-4H4z',
  practice: 'M4 19h16M7 19v-6M12 19V6M17 19v-9', bell: 'M6 16V11a6 6 0 0112 0v5l2 2H4zM10 21h4', moon: 'M20 14A8 8 0 1110 4a7 7 0 0010 10z',
  out: 'M10 4H5v16h5M14 8l4 4-4 4M18 12H9', pass: 'M12 3a9 9 0 100 18 9 9 0 000-18zM8 12l3 3 5-6', warn: 'M12 4l9 16H3zM12 10v4M12 17v.1',
  fail: 'M12 3a9 9 0 100 18 9 9 0 000-18zM9 9l6 6M15 9l-6 6', none: 'M12 3a9 9 0 100 18 9 9 0 000-18zM8 12h8', info: 'M12 3a9 9 0 100 18 9 9 0 000-18zM12 11v5M12 8v.1',
};
const icon = (name) => svg('svg', { class: 'icon', viewBox: '0 0 24 24', 'aria-hidden': 'true' }, svg('path', { d: ICONS[name] }));

const isNum = (v) => typeof v === 'number' && Number.isFinite(v);
const plain = (v, d) => Math.abs(v).toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d });
const signed = (v, text, plus) => `${v < 0 && /[1-9]/.test(text) ? '-' : plus && v > 0 ? '+' : ''}${text}`;
const money = (v, plus) => isNum(v) ? signed(v, `$${plain(v, 2)}`, plus) : '–';
const pct = (v, plus) => isNum(v) ? signed(v, `${plain(v * 100, 1)}%`, plus) : '–';
const num = (v, d = 2) => isNum(v) ? signed(v, plain(v, d)) : '–';
const shares = (v) => isNum(v) ? v.toLocaleString('en-US', { maximumFractionDigits: 4 }) : '–';
const axisMoney = (v) => `${v < 0 ? '-' : ''}$${Math.abs(v).toLocaleString('en-US', { maximumFractionDigits: Math.abs(v) < 10 ? 2 : 0 })}`;
const axisPct = (v) => `${+(v * 100).toFixed(1)}%`;
const tone = (v) => !isNum(v) || v === 0 ? '' : v > 0 ? 'good' : 'bad';
function measure(v, format) {
  if (typeof v === 'string') return v || '–';
  if (format === 'percent') return pct(v);
  if (format === 'money') return money(v);
  if (format === 'int') return num(v, 0);
  return num(v);
}
const list = (v) => Array.isArray(v) ? v : [];
const intervals = () => state.health?.config?.intervals || [];
const BARS = { '1m': '1-minute bars', '5m': '5-minute bars', '15m': '15-minute bars', '30m': '30-minute bars', '60m': '1-hour bars', '1d': 'Daily bars' };
const barText = (id) => BARS[id] || intervals().find((i) => i.id === id)?.label || id || '–';
const symbolName = (s) => list(state.health?.config?.symbols).find((x) => x.symbol === s)?.name || s;
const sideText = (s) => s === 'short' ? 'Short' : s === 'long' ? 'Buy' : s || '–';
const REASONS = { signal: 'Strategy signal', stop: 'Stop-loss', target: 'Profit target', 'end of day': 'End of day', open: 'Still open' };
const wait = (ms) => new Promise((r) => setTimeout(r, ms));

/* ---------- server ---------- */
class LoginNeeded extends Error {}
const UNREACHABLE = 'The app is not answering. Check that Strategy Lab is still running on this PC, then try again.';

async function api(path, { method = 'GET', body } = {}) {
  if (DEMO) return demoApi(path, method, body);
  let res, data;
  try {
    res = await fetch(path, { method, credentials: 'same-origin', headers: body ? { 'Content-Type': 'application/json' } : {}, body: body ? JSON.stringify(body) : undefined });
  } catch { throw new Error(UNREACHABLE); }
  try { data = await res.json(); } catch { throw new Error(res.status >= 500 ? 'Something went wrong inside the app. Try again.' : UNREACHABLE); }
  if (res.ok) return data;
  const detail = typeof data?.detail === 'string' ? data.detail : 'Some of those values were not accepted. Check them and try again.';
  if (res.status === 401 && path !== '/api/login') { showLogin(); throw new LoginNeeded(detail); }
  throw new Error(detail);
}
const post = (path, body = {}) => api(path, { method: 'POST', body });

// ?demo=1 only: answers from web/fixtures. Nothing here runs without the switch.
const demo = { loggedIn: DEMO === '1', fresh: DEMO === 'setup', chat: null };
async function demoApi(path, method, body) {
  const file = async (name) => {
    const res = await fetch(`/web/fixtures/${name}.json`);
    if (!res.ok) throw new Error('That example is not available.');
    return res.json();
  };
  await wait(150);
  const [, , root, id, action] = path.split('/');
  if (root === 'auth') return { setup_needed: demo.fresh, logged_in: demo.loggedIn };
  if (root === 'login' && body.password === 'wrong') throw new Error('That password is not right.');
  if (root === 'login' || root === 'setup') { demo.loggedIn = true; demo.fresh = false; return { ok: true }; }
  if (root === 'logout') { demo.loggedIn = false; return { ok: true }; }
  if (root === 'strategies') return method === 'DELETE' ? { ok: true } : file(id ? `strategy_${id}` : 'strategies');
  if (root === 'backtest') { await wait(1500); return (await file(`strategy_${body.strategy_id}`)).result || file('result_new'); }
  if (root === 'reality-check') { await wait(1200); return file('reality'); }
  if (root === 'paper') { const all = await file('paper'); return id ? all.find((p) => p.id === id) || all[0] : method === 'POST' ? all[0] : all; }
  if (root === 'chat' && !id) return (demo.chat = await file('chat_new'));
  if (root === 'chat' && action === 'message') {
    await wait(1800);
    demo.chat = await file(demo.chat?.stage === 'asking' && demo.chat.messages.length < 3 ? 'chat_asking' : 'chat_ready');
    return demo.chat;
  }
  if (root === 'chat' && action === 'save') return { strategy_id: 'my_gap', chat: { ...await file('chat_ready'), stage: 'saved', saved_strategy_id: 'my_gap' } };
  if (root === 'chat') return demo.chat?.chat_id === id ? demo.chat : file(`chat_${id}`);
  if (root === 'data') return (await file('health')).data;
  return file(root);
}

/* ---------- shared pieces ---------- */
const working = (text) => h('div', { class: 'working', role: 'status' }, h('span', { class: 'spin' }), h('span', null, text));
const githubNote = (g, id) => g && (g.state === 'sent'
  ? note('info', 'Sent to GitHub. ', g.url && h('a', { href: g.url, target: '_blank', rel: 'noopener' }, g.url.includes('/pull/') ? 'Open the pull request to merge it' : 'See it on GitHub'))
  : note('warn', `Not on GitHub yet: ${g.message} `, button('Try again', async (e) => { const b = e.currentTarget, box = b.closest('.note'); await busy(b, 'Sending…', async () => box.replaceWith(githubNote(await post(`/api/strategies/${encodeURIComponent(id)}/github`), id) || '')); }, 'slim')));
const note = (kind, ...kids) => h('div', { class: `note ${kind === 'warn' ? '' : kind}`, role: kind === 'error' ? 'alert' : null }, icon(kind === 'error' ? 'fail' : kind), h('div', null, ...kids));
const empty = (title, text, ...actions) => h('div', { class: 'state' }, h('h2', null, title), h('p', null, text), h('div', { class: 'row' }, ...actions));
const failed = (err, retry) => h('div', { class: 'state', role: 'alert' }, h('h2', null, 'This did not load'), h('p', null, err.message), retry && h('button', { class: 'btn', onclick: retry }, 'Try again'));
const button = (text, onclick, cls = '') => h('button', { type: 'button', class: `btn ${cls}`, onclick }, text);
const tag = (text, cls = '') => h('span', { class: `tag ${cls}` }, text);
const stat = (label, value, sub, cls = '') => h('div', { class: 'stat' }, h('dt', null, label), h('dd', { class: cls }, value, sub && h('span', { class: 'sub' }, sub)));
const section = (title, sub, ...kids) => h('section', { class: 'section' }, h('h2', null, title), sub && h('p', { class: 'muted' }, sub), ...kids);
function head(title, sub, actions, back) {
  document.title = `${title} · Strategy Lab`;
  return h('header', { class: 'head' }, h('div', null, back && h('a', { class: 'back', href: back[1] }, `← ${back[0]}`), h('h1', { tabindex: '-1' }, title), sub), actions && h('div', { class: 'row' }, ...actions));
}
let toastTimer;
function toast(text) {
  const el = document.getElementById('toast');
  el.textContent = text;
  el.classList.add('on');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove('on'), 4000);
}
function confirmBox({ title, text, action, danger }) {
  return new Promise((resolve) => {
    const box = h('dialog', { 'aria-label': title }, h('h2', null, title), h('p', null, text),
      h('div', { class: 'row' }, button('Cancel', () => box.close('')), button(action, () => box.close('yes'), danger ? 'danger' : 'primary')));
    box.addEventListener('close', () => { box.remove(); resolve(box.returnValue === 'yes'); });
    document.body.append(box);
    box.showModal();
  });
}
// Leaving a page counts as Cancel, for example with the browser's Back button.
function closeDialogs() { for (const box of document.querySelectorAll('dialog[open]')) box.close(''); }
// Runs a button's work: disables it, shows the wait text, reports a failure in plain words.
async function busy(btn, text, work) {
  const label = btn.textContent;
  btn.disabled = true;
  btn.textContent = text;
  try { return await work(); } catch (err) { if (!(err instanceof LoginNeeded)) toast(err.message); } finally { btn.disabled = false; btn.textContent = label; }
}
function tabs(items, label, onpick) {
  const panel = h('div', { role: 'tabpanel' });
  let current = null;
  const buttons = items.map((it) => h('button', { type: 'button', role: 'tab', onclick: () => pick(it.id) }, it.label));
  const bar = h('div', { class: 'tabs', role: 'tablist', 'aria-label': label }, buttons);
  bar.addEventListener('keydown', (e) => {
    const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
    if (!step) return;
    const i = (items.findIndex((it) => it.id === current) + step + items.length) % items.length;
    pick(items[i].id);
    buttons[i].focus();
  });
  function pick(id) {
    current = id;
    items.forEach((it, i) => { buttons[i].setAttribute('aria-selected', it.id === id); buttons[i].tabIndex = it.id === id ? 0 : -1; });
    panel.replaceChildren(items.find((it) => it.id === id).view());
    onpick?.(id);
  }
  return { bar, panel, pick, refresh: () => pick(current), get current() { return current; }, buttons };
}

/* ---------- results ---------- */
const S = { name: 'Strategy', cls: 's1' }, B = { name: 'Buy and hold', cls: 's2' };

function headline(r) {
  const m = r.metrics || {}, b = r.benchmark_metrics || {}, cash = r.settings?.initial_cash;
  if (!isNum(m.final_equity) || !isNum(cash)) return null;
  return h('p', { class: 'lead' }, `In this test, ${money(cash)} became ${money(m.final_equity)}.`,
    isNum(b.final_equity) && ` Buying and holding the same ${list(r.symbols).length === 1 ? 'market' : 'markets'} would have given ${money(b.final_equity)}.`);
}
function keyStats(r) {
  const m = r.metrics || {}, b = r.benchmark_metrics || {};
  return h('div', null, h('dl', { class: 'stats big' },
    stat('Return', pct(m.total_return, true), `Buy and hold ${pct(b.total_return, true)}`),
    stat('Largest drop', pct(m.max_drawdown), `Buy and hold ${pct(b.max_drawdown)}`),
    stat('Win rate', pct(m.win_rate), 'of finished trades'),
    stat('Trades', num(m.num_trades, 0), m.avg_hold_text ? `held ${m.avg_hold_text} on average` : null)),
  r.period_text && h('p', { class: 'muted', style: 'margin-top:10px' }, `Based on ${r.period_text}${r.start ? ` (${dateText(r.start)} to ${dateText(r.end)})` : ''}.`));
}
const warningsNote = (r) => list(r.warnings).length ? note('warn', h('h3', null, 'Before you trust these numbers'), h('ul', null, r.warnings.map((w) => h('li', null, w)))) : null;

function equityChart(series, { split, height } = {}) {
  const dates = list(series?.dates);
  if (dates.length < 2) return h('p', { class: 'muted' }, 'Not enough prices yet to draw a chart.');
  const lines = [{ ...S, values: list(series.equity) }];
  if (list(series.benchmark).length) lines.push({ ...B, values: series.benchmark });
  const last = (v) => money(v[v.length - 1]);
  return h('div', null, legend(lines.map((l) => ({ ...l, value: last(l.values) }))),
    lineChart({ dates, series: lines, format: money, axisFormat: axisMoney, split, height, label: 'Account value over time' }));
}
function drawdownChart(series, height = 180) {
  const dates = list(series?.dates);
  if (dates.length < 2 || !list(series.drawdown).length) return null;
  const lines = [{ ...S, values: series.drawdown, area: true }];
  if (list(series.benchmark_drawdown).length) lines.push({ ...B, values: series.benchmark_drawdown });
  return h('div', null, legend(lines), lineChart({ dates, series: lines, format: pct, axisFormat: axisPct, fromZero: true, height, label: 'Drop from the highest point so far' }));
}
function measuresTable(r) {
  let info = list(state.health?.metric_info);
  if (!info.length) info = Object.keys(r.metrics || {}).map((key) => ({ key, label: key.replaceAll('_', ' '), format: 'number', explain: '' }));
  return h('div', { class: 'scroll' }, h('table', { class: 'measures' },
    h('thead', null, h('tr', null, h('th', { scope: 'col' }, 'Measure'), h('th', { scope: 'col', class: 'n' }, 'Strategy'), h('th', { scope: 'col', class: 'n' }, 'Buy and hold'), h('th', { scope: 'col' }, 'What it means'))),
    h('tbody', null, info.map((i) => h('tr', null, h('th', { scope: 'row' }, i.label), h('td', { class: 'n' }, measure(r.metrics?.[i.key], i.format)), h('td', { class: 'n' }, measure(r.benchmark_metrics?.[i.key], i.format)), h('td', null, i.explain))))));
}
function yearly(r) {
  const rows = list(r.yearly_returns);
  if (!rows.length) return null;
  return section('Year by year', null, legend([S, B]),
    barChart({ groups: rows.map((y) => ({ label: String(y.year), values: [y.strategy, y.benchmark] })), names: [S.name, B.name], classes: ['s1', 's2'], format: (v) => pct(v, true), axisFormat: axisPct, label: 'Return in each year' }),
    h('details', null, h('summary', null, 'Show as a table'), h('table', null,
      h('thead', null, h('tr', null, h('th', { scope: 'col' }, 'Year'), h('th', { class: 'n', scope: 'col' }, 'Strategy'), h('th', { class: 'n', scope: 'col' }, 'Buy and hold'))),
      h('tbody', null, rows.map((y) => h('tr', null, h('th', { scope: 'row' }, y.year), h('td', { class: 'n' }, pct(y.strategy, true)), h('td', { class: 'n' }, pct(y.benchmark, true))))))));
}
function monthly(r) {
  const years = Object.keys(r.monthly_returns || {}).sort();
  if (!years.length) return null;
  const biggest = Math.max(0.001, ...years.flatMap((y) => list(r.monthly_returns[y]).filter(isNum).map(Math.abs)));
  const cell = (v) => isNum(v)
    ? h('td', { class: 'n', style: v === 0 ? null : `--tone:var(--${v > 0 ? 'pos' : 'neg'});--mix:${Math.round(15 + 75 * Math.sqrt(Math.abs(v) / biggest))}%` }, pct(v, true))
    : h('td', { class: 'n none muted' }, '–');
  return section('Month by month', 'Strategy return in each month. Blue is a gain, red is a loss, and a stronger colour is a bigger move.', h('div', { class: 'scroll' }, h('table', { class: 'months' },
    h('thead', null, h('tr', null, h('th', { scope: 'col' }, 'Year'), 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split(' ').map((m) => h('th', { class: 'n', scope: 'col' }, m)), h('th', { class: 'n', scope: 'col' }, 'Year'))),
    h('tbody', null, years.map((y) => {
      const months = Array.from({ length: 12 }, (_, i) => r.monthly_returns[y]?.[i]);
      const known = months.filter(isNum);
      const total = list(r.yearly_returns).find((x) => String(x.year) === y)?.strategy ?? (known.length ? known.reduce((a, v) => a * (1 + v), 1) - 1 : null);
      return h('tr', null, h('th', { scope: 'row' }, y), months.map(cell), h('td', { class: 'n total' }, pct(total, true)));
    })))));
}
function tradesTable(trades, limit = 100) {
  const rows = [...list(trades)].reverse();
  if (!rows.length) return h('p', { class: 'muted' }, 'No trades.');
  const body = h('tbody');
  const line = (t) => h('tr', null,
    h('th', { scope: 'row', title: symbolName(t.symbol) }, t.symbol), h('td', null, sideText(t.side)),
    h('td', { class: 'nowrap' }, dateText(t.entry_time)), h('td', { class: 'n' }, money(t.entry_price)),
    h('td', { class: 'nowrap' }, t.exit_time ? dateText(t.exit_time) : '–'), h('td', { class: 'n' }, money(t.exit_price)),
    h('td', { class: 'n' }, money(t.stop_price)), h('td', { class: 'n' }, money(t.target_price)), h('td', { class: 'n' }, money(t.value)),
    h('td', { class: `n ${tone(t.pnl)}` }, money(t.pnl, true)), h('td', { class: 'n' }, pct(t.account_pct, true)), h('td', { class: 'nowrap' }, REASONS[t.reason] || t.reason || '–'));
  add(body, rows.slice(0, limit).map(line));
  const cols = [['Market'], ['Side'], ['Opened'], ['Price in', 1], ['Closed'], ['Price out', 1], ['Stop', 1], ['Target', 1], ['Size', 1], ['Profit or loss', 1], ['Of account', 1], ['Why it closed']];
  const table = h('div', { class: 'scroll', tabindex: '0', role: 'region', 'aria-label': 'Trades' }, h('table', null, h('thead', null, h('tr', null, cols.map(([c, n]) => h('th', { scope: 'col', class: n ? 'n' : null }, c)))), body));
  if (rows.length <= limit) return table;
  const more = button(`Show all ${rows.length.toLocaleString('en-US')} trades`, () => { add(body, rows.slice(limit).map(line)); more.remove(); }, 'slim');
  return h('div', null, table, h('div', { style: 'margin-top:12px' }, more));
}
function positionsTable(rows) {
  if (!list(rows).length) return h('p', { class: 'muted' }, 'Nothing open right now.');
  const cols = [['Market'], ['Side'], ['Opened'], ['Price in', 1], ['Shares', 1], ['Value', 1], ['Stop', 1], ['Target', 1], ['Profit or loss', 1]];
  return h('div', { class: 'scroll' }, h('table', null, h('thead', null, h('tr', null, cols.map(([c, n]) => h('th', { scope: 'col', class: n ? 'n' : null }, c)))),
    h('tbody', null, rows.map((p) => h('tr', null, h('th', { scope: 'row', title: symbolName(p.symbol) }, p.symbol), h('td', null, sideText(p.side)), h('td', { class: 'nowrap' }, dateText(p.entry_time)),
      h('td', { class: 'n' }, money(p.entry_price)), h('td', { class: 'n' }, shares(p.shares)), h('td', { class: 'n' }, money(p.value)), h('td', { class: 'n' }, money(p.stop_price)), h('td', { class: 'n' }, money(p.target_price)), h('td', { class: `n ${tone(p.pnl)}` }, money(p.pnl, true)))))));
}
function renderResult(r, { small } = {}) {
  return h('div', { class: 'stack' }, h('div', { class: 'stack', style: 'gap:20px' }, headline(r), keyStats(r), warningsNote(r)),
    section('Account value', 'Strategy against simply buying and holding the same markets.', equityChart(r.series, { height: small ? 210 : 280 })),
    section('Drops along the way', 'How far the account was below its highest point so far.', drawdownChart(r.series, small ? 140 : 180) || h('p', { class: 'muted' }, 'Not enough prices yet.')),
    section('All measures', null, measuresTable(r)), !small && yearly(r), !small && monthly(r),
    small && section('Trades', null, tradesTable(r.trades, 20)));
}
function codeBlock(text, label) {
  const copy = button('Copy', async () => {
    try { await navigator.clipboard.writeText(text); } catch {
      const range = document.createRange();
      range.selectNodeContents(box);
      getSelection().removeAllRanges();
      getSelection().addRange(range);
      if (!document.execCommand('copy')) return toast('Copy did not work. The code is selected: press Ctrl+C.');
    }
    toast(`${label} copied`);
  }, 'slim');
  const box = h('pre', { tabindex: '0', 'aria-label': label }, text);
  return h('div', null, h('div', { class: 'row', style: 'justify-content:flex-end;margin-top:12px' }, copy), box);
}
const pythonView = (code) => code ? codeBlock(code, 'Python code') : h('p', { class: 'muted', style: 'margin-top:14px' }, 'No Python code yet.');
const pineView = (pine) => pine
  ? h('div', null, h('p', { class: 'muted', style: 'margin-top:14px' }, 'To use it in TradingView: open a chart, open the Pine Editor, paste this code, then choose Add to chart. TradingView uses its own prices and order rules, so its results will differ a little.'), codeBlock(pine, 'Pine Script'))
  : h('p', { class: 'muted', style: 'margin-top:14px' }, 'There is no Pine Script for this strategy.');

/* ---------- login ---------- */
async function showLogin() {
  closeDialogs();
  renderId++;
  clearTimeout(pollTimer);
  let auth;
  try { auth = await api('/api/auth'); } catch (err) { return void $app.replaceChildren(failed(err, boot)); }
  if (auth.logged_in) return boot();
  const first = auth.setup_needed;
  document.title = 'Log in · Strategy Lab';
  const pass = h('input', { type: 'password', id: 'pass', required: true, minlength: first ? 8 : null, autocomplete: first ? 'new-password' : 'current-password' });
  const again = h('input', { type: 'password', id: 'again', required: true, autocomplete: 'new-password' });
  const problem = h('div');
  const go = h('button', { class: 'btn primary', type: 'submit' }, first ? 'Create password' : 'Log in');
  const form = h('form', { novalidate: true, onsubmit: async (e) => {
    e.preventDefault();
    problem.replaceChildren();
    const complain = (text, el) => { problem.replaceChildren(note('error', text)); el.focus(); };
    if (first && pass.value.length < 8) return complain('Use at least 8 characters.', pass);
    if (!pass.value) return complain('Type your password.', pass);
    if (first && pass.value !== again.value) return complain('The two passwords are not the same.', again);
    go.disabled = true;
    try {
      await post(first ? '/api/setup' : '/api/login', { password: pass.value });
      await boot();
    } catch (err) { go.disabled = false; complain(err.message, pass); }
  } }, h('div', { class: 'brand' }, icon('logo'), 'Strategy Lab'),
  h('div', null, h('h1', null, first ? 'Create a password' : 'Log in'), h('p', { class: 'muted', style: 'margin-top:6px' }, first ? 'This keeps the app to you alone. It is stored only on this PC, in a scrambled form.' : 'Type the password you created for this app.')),
  h('div', { class: 'field' }, h('label', { for: 'pass' }, 'Password'), pass, first && h('span', { class: 'hint' }, 'At least 8 characters')),
  first && h('div', { class: 'field' }, h('label', { for: 'again' }, 'Same password again'), again), problem, go);
  $app.replaceChildren(h('main', { class: 'login' }, form));
  pass.focus();
}

/* ---------- shell and routes ---------- */
let renderId = 0, $view = null, $nav = null;
const PAGES = [['#/', 'cards', 'Strategies'], ['#/build', 'chat', 'Build by chat'], ['#/practice', 'practice', 'Practice'], ['#/signals', 'bell', 'Signals']];

function dark() { return (document.documentElement.dataset.theme || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light')) === 'dark'; }
function shell() {
  const themeText = h('span', null, dark() ? 'Light theme' : 'Dark theme');
  $nav = h('nav', { class: 'side', 'aria-label': 'Main' }, h('div', { class: 'brand' }, icon('logo'), 'Strategy Lab'),
    PAGES.map(([href, ic, text]) => h('a', { href }, icon(ic), text)), h('div', { class: 'spacer' }),
    h('button', { type: 'button', onclick: () => {
      const next = dark() ? 'light' : 'dark';
      document.documentElement.dataset.theme = next;
      store.set('theme', next);
      themeText.textContent = next === 'dark' ? 'Light theme' : 'Dark theme';
    } }, icon('moon'), themeText),
    h('button', { type: 'button', onclick: async () => { try { await post('/api/logout'); } catch { /* the login screen checks again */ } showLogin(); } }, icon('out'), 'Log out'));
  $view = h('main', { class: 'view', id: 'view' });
  const upTo = h('span');
  const showDate = (data) => { upTo.textContent = data?.last_date ? `Prices up to ${dateText(data.last_date)}, from ${data.source || 'Yahoo Finance (free)'}` : 'No prices downloaded yet'; };
  showDate(state.health?.data);
  const refresh = h('button', { type: 'button', class: 'btn quiet slim', onclick: () => busy(refresh, 'Updating…', async () => {
    const data = await post('/api/data/refresh');
    showDate(data);
    toast(list(data.errors).length ? 'Some prices could not be updated.' : 'Prices updated');
  }) }, 'Update prices');
  $app.replaceChildren(h('div', { class: 'shell' }, $nav, h('div', { class: 'main' },
    DEMO && h('div', { class: 'demo', role: 'note' }, 'Demo: every number on this page is made up.'), $view,
    h('footer', { class: 'foot' }, h('span', null, 'Tests on past prices with fake money. Not financial advice.'), h('span', { class: 'row' }, upTo, refresh)))));
}

async function boot() {
  try {
    const auth = await api('/api/auth');
    if (!auth.logged_in) return showLogin();
    state.health = await api('/api/health');
  } catch (err) {
    if (!(err instanceof LoginNeeded)) $app.replaceChildren(failed(err, boot));
    return;
  }
  shell();
  route();
  poll();
}
const seg = () => location.hash.replace(/^#\/?/, '').split('/').map(decodeURIComponent);

async function route() {
  closeDialogs();
  if (!$view?.isConnected) return;
  const id = ++renderId, alive = () => id === renderId;
  const [page = '', arg] = seg();
  const active = { strategy: '#/', '': '#/' }[page] || `#/${page}`;
  for (const a of $nav.querySelectorAll('a')) a.getAttribute('href') === active ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current');
  state.onSignals = null;
  const view = { '': homeView, strategy: strategyView, build: arg ? chatView : buildView, practice: practiceView, signals: signalsView }[page] || homeView;
  $view.replaceChildren(working('Loading…'));
  try {
    const content = await view(arg, alive);
    if (!alive() || !content) return;
    $view.replaceChildren(...[content].flat());
    scrollTo(0, 0);
    $view.querySelector('h1')?.focus({ preventScroll: true });
  } catch (err) {
    if (alive() && !(err instanceof LoginNeeded)) { console.warn(err); $view.replaceChildren(failed(err, route)); }
  }
}
addEventListener('hashchange', route);

/* ---------- strategies ---------- */
function strategyCard(s) {
  const m = s.summary, syms = list(s.symbols);
  return h('a', { class: 'card', href: `#/strategy/${encodeURIComponent(s.id)}` },
    h('div', { class: 'row' }, tag(s.style || 'Swing'), tag(barText(s.interval), 'plain')), h('h3', { style: 'font-size:17px' }, s.name), h('p', { class: 'desc' }, s.description),
    h('p', { class: 'small muted', title: syms.map(symbolName).join(', ') }, syms.slice(0, 5).join(', '), syms.length > 5 && ` and ${syms.length - 5} more`),
    h('div', { class: 'push' }, m ? [sparkline(s.spark, `${s.name}: account value during the test`),
      h('dl', { class: 'stats' }, stat('Return', pct(m.total_return, true)), stat('Largest drop', pct(m.max_drawdown)), stat('Win rate', pct(m.win_rate)), stat('Trades', num(m.num_trades, 0))),
      h('p', { class: 'small muted' }, s.period_text && `Based on ${s.period_text}. `, isNum(s.benchmark_summary?.total_return) && `Buy and hold: ${pct(s.benchmark_summary.total_return, true)}.`)]
      : h('p', { class: 'muted' }, 'Not tested yet. Open it to run a test.')));
}
async function homeView() {
  const all = list(await api('/api/strategies'));
  const mine = all.filter((s) => s.kind === 'user'), builtIn = all.filter((s) => s.kind !== 'user');
  const build = () => h('a', { class: 'btn primary', href: '#/build' }, 'Build a strategy by chat');
  return [head('Strategies', h('p', null, 'Pick one to see its rules, how it did on past prices, and whether it holds up.'), [build()]),
    h('div', { class: 'stack' },
      section('Starter strategies', null, builtIn.length ? h('div', { class: 'cards' }, builtIn.map(strategyCard)) : empty('No starter strategies found', 'They live in the lab/strategies/presets folder.')),
      section('My strategies', null, mine.length ? h('div', { class: 'cards' }, mine.map(strategyCard)) : h('p', { class: 'muted', style: 'margin-top:8px' }, 'Nothing here yet. Describe an idea in the chat, test it, and save it. It will show up here.')))];
}

/* ---------- strategy page ---------- */
function field(label, control, hint) {
  const id = control.id || (control.id = `f${Math.random().toString(36).slice(2, 9)}`);
  return h('div', { class: 'field' }, h('label', { for: id }, label), control, hint && h('span', { class: 'hint' }, hint));
}
function settingsForm(s, onrun, reveal) {
  const cfg = state.health?.config || {};
  const params = {};
  const used = s.result?.params || {};
  const paramFields = Object.entries(s.params || {}).map(([key, p]) => {
    const value = used[key] ?? p.default;
    if (typeof p.default === 'boolean') {
      const box = h('input', { type: 'checkbox' });
      box.checked = value;
      params[key] = () => box.checked;
      return h('label', { class: 'check' }, box, p.label || key);
    }
    const input = h('input', { type: 'number', required: true, min: p.min, max: p.max, step: p.step ?? 'any', value });
    params[key] = () => Number(input.value);
    return field(p.label || key, input, p.min != null && p.max != null ? `${p.min} to ${p.max}` : null);
  });

  let symbols = [...list(s.result?.symbols).length ? s.result.symbols : list(s.symbols)];
  const chips = h('div', { class: 'chips' });
  const drawChips = () => chips.replaceChildren(...symbols.map((sym) => h('span', { class: 'chip', title: symbolName(sym) }, sym, s.symbols_editable && h('button', { type: 'button', 'aria-label': `Remove ${sym}`, onclick: () => { symbols = symbols.filter((x) => x !== sym); drawChips(); } }, '×'))),
    ...symbols.length ? [] : [h('span', { class: 'hint muted' }, 'Add at least one market.')]);
  drawChips();
  const newSym = h('input', { id: 'add-symbol', list: 'symbol-list', placeholder: 'e.g. MSFT', maxlength: 12, autocomplete: 'off', onkeydown: (e) => { if (e.key === 'Enter') { e.preventDefault(); addSym(); } } });
  function addSym() {
    const sym = newSym.value.trim().toUpperCase().replace('.', '-');
    if (!sym) return newSym.focus();
    if (!symbols.includes(sym)) symbols.push(sym);
    newSym.value = '';
    drawChips();
    newSym.focus();
  }
  const markets = h('div', { class: 'field wide', role: 'group', 'aria-label': 'Markets' }, h('span', { class: 'label' }, 'Markets'), chips,
    s.symbols_editable ? [h('label', { for: 'add-symbol', class: 'sr-only' }, 'Add a market by its ticker'), h('div', { class: 'add' }, newSym, button('Add', addSym)), h('datalist', { id: 'symbol-list' }, list(cfg.symbols).map((x) => h('option', { value: x.symbol }, x.name)))] : h('span', { class: 'hint' }, 'This strategy only works with these markets.'));

  const start = h('input', { type: 'date' }), end = h('input', { type: 'date' });
  const interval = h('select', { onchange: () => { start.value = ''; end.value = ''; } }, list(s.intervals).map((i) => h('option', { value: i }, barText(i))));
  interval.value = s.result?.interval || s.interval;
  const fee = h('input', { type: 'number', required: true, min: 0, max: 5, step: 'any', value: +((cfg.cost_bps ?? 10) / 100).toFixed(4) });
  const cash = h('input', { type: 'number', required: true, min: 1, step: 'any', value: cfg.initial_cash ?? 1000 });
  const risk = h('input', { type: 'number', required: true, min: 0.01, max: 1, step: 'any', value: +((cfg.risk_per_trade ?? 0.01) * 100).toFixed(4) });
  const short = h('input', { type: 'checkbox' });
  short.checked = cfg.allow_short ?? true;
  const run = h('button', { type: 'submit', class: 'btn primary wide' }, 'Run test');
  const form = h('form', { class: 'settings', 'aria-label': 'Test settings', onsubmit: (e) => { e.preventDefault(); if (check()) onrun(run); } },
    h('h2', null, 'Settings'), paramFields, paramFields.length > 0 && h('hr'), markets, field('Bar size', interval),
    h('div', { class: 'two wide' }, field('From', start), field('To', end)), h('span', { class: 'hint muted small wide' }, 'Leave the dates empty to use as much history as this bar size normally has.'), h('hr'),
    field('Fee on each buy and sell (%)', fee), field('Starting cash ($)', cash), field('Most one trade may lose (%)', risk, 'of the account, at its stop. Your limit is 1%.'),
    s.direction !== 'long' && h('label', { class: 'check' }, short, 'Allow short trades'), run,
    button('Back to default settings', () => route(), 'quiet slim wide'));
  function check() {
    if (!symbols.length || !form.checkValidity()) reveal();   // the form is hidden on the Trades and Code tabs
    if (!symbols.length) { toast('Add at least one market first.'); newSym.focus(); return false; }
    if (start.value && end.value && start.value >= end.value) { toast('The From date must be before the To date.'); start.focus(); return false; }
    return form.reportValidity();
  }
  const setup = () => ({ strategy_id: s.id, params: Object.fromEntries(Object.entries(params).map(([k, get]) => [k, get()])), symbols: [...symbols], interval: interval.value });
  const full = () => ({ ...setup(), ...start.value && { start: start.value }, ...end.value && { end: end.value },
    settings: { cost_bps: +(fee.value * 100).toFixed(4), initial_cash: Number(cash.value), risk_per_trade: +(risk.value / 100).toFixed(6), allow_short: short.checked } });
  return { form, check, setup, full, cash: () => Number(cash.value), run };
}

async function strategyView(id, alive) {
  const s = await api(`/api/strategies/${encodeURIComponent(id)}`);
  let result = s.result, testing = false, problem = null, reality = null, checking = false, checkProblem = null;
  const canTest = () => !testing;
  const form = settingsForm(s, async () => {
    if (!canTest()) return;
    testing = true; problem = null;
    form.run.disabled = true;
    form.run.textContent = 'Testing…';
    view.pick('results');
    try { result = await post('/api/backtest', form.full()); if (alive()) toast('Test finished'); } catch (err) { problem = err; }
    testing = false;
    if (!alive()) return;
    form.run.disabled = false;
    form.run.textContent = 'Run test';
    view.buttons[1].textContent = tradesLabel();
    view.refresh();
  }, () => { if (split.classList.contains('wide')) view.pick('results'); });
  const split = h('div', { class: 'split' });
  const tradesLabel = () => `Trades${result ? ` (${list(result.trades).length.toLocaleString('en-US')})` : ''}`;
  const wrap = (content) => h('div', { class: 'stack', style: 'gap:20px;margin-top:22px' }, testing && working('Testing on past prices. This can take up to 20 seconds.'),
    problem && note('error', h('strong', null, 'The test did not finish. '), problem.message),
    result ? h('div', { class: testing ? 'stale' : '' }, content()) : !testing && empty('Not tested yet', 'Check the settings, then choose Run test to see how this strategy did on past prices.'));

  async function runCheck() {
    if (checking || !form.check()) return;
    checking = true; checkProblem = null;
    view.pick('real');
    try { reality = await post('/api/reality-check', form.setup()); } catch (err) { checkProblem = err; }
    checking = false;
    if (alive() && view.current === 'real') view.refresh();
  }
  const realView = () => h('div', { class: 'stack', style: 'gap:20px;margin-top:22px' }, checking && working('Checking on later prices and with higher fees. This can take a minute.'),
    checkProblem && note('error', h('strong', null, 'The check did not finish. '), checkProblem.message),
    reality ? h('div', { class: checking ? 'stale' : '' }, realityReport(reality)) : !checking && empty('Does it work in real life?', 'A good result on old prices can be luck. This check tries the strategy on a later period it was not judged on, with higher fees and slightly different settings.', button('Run the check', runCheck, 'primary')),
    !checking && h('p', { class: 'small muted' }, 'The check uses the numbers, markets and bar size from Settings. Dates, fee and cash stay at their defaults.', reality && ' ', reality && h('button', { type: 'button', class: 'btn slim quiet', onclick: runCheck }, 'Run it again')));
  const view = tabs([
    { id: 'results', label: 'Results', view: () => wrap(() => renderResult(result)) },
    { id: 'trades', label: tradesLabel(), view: () => wrap(() => section('Trades', 'Newest first. Every price already includes splits and dividends.', tradesTable(result.trades))) },
    { id: 'real', label: 'Real-life check', view: realView },
    { id: 'code', label: 'Code', view: () => {
      const code = tabs([{ id: 'py', label: 'Python code', view: () => pythonView(s.code) }, { id: 'pine', label: 'Pine Script', view: () => pineView(s.pine) }], 'Code');
      code.pick('py');
      return h('div', { style: 'margin-top:14px' }, code.bar, code.panel);
    } },
  ], 'Strategy details', (t) => split.classList.toggle('wide', t === 'trades' || t === 'code'));   // wide tables get the full width
  view.pick('results');

  const practise = button('Practise with fake money', async () => {
    if (!form.check()) return;
    const setup = { ...form.setup(), cash: form.cash() };
    if (!await confirmBox({ title: 'Start practising?', text: `This opens an account with ${money(setup.cash)} of fake money. ${s.name} will trade ${setup.symbols.join(', ')} on ${barText(setup.interval).toLowerCase()}, starting from now. No real orders are ever placed.`, action: 'Start' })) return;
    await busy(practise, 'Starting…', async () => { const acc = await post('/api/paper', setup); toast('Practice account started'); location.hash = `#/practice/${encodeURIComponent(acc.id)}`; });
  });
  const remove = s.kind === 'user' && button('Remove', async () => {
    if (!await confirmBox({ title: `Remove ${s.name}?`, text: `Its rules, code and saved results will be deleted. This cannot be undone.${s.github?.url ? ' The copy on GitHub stays there.' : ''}`, action: 'Remove', danger: true })) return;
    await busy(remove, 'Removing…', async () => { await api(`/api/strategies/${encodeURIComponent(s.id)}`, { method: 'DELETE' }); toast(`${s.name} removed`); location.hash = '#/'; });
  }, 'danger');
  return [head(s.name, h('p', null, s.description), [button('Does it work in real life?', runCheck, 'primary'), practise, remove], ['Strategies', '#/']),
    h('div', { class: 'row', style: 'margin:-10px 0 18px' }, tag(s.style || 'Swing'), tag(s.category || 'Other', 'plain'), tag({ long: 'Buys only', short: 'Shorts only' }[s.direction] || 'Buys and shorts', 'plain'), s.flat_at_close && tag('Closes everything each day', 'plain')),
    s.github && h('div', { style: 'margin-bottom:22px' }, githubNote(s.github, s.id)),
    list(s.rules).length > 0 && h('section', { style: 'margin-bottom:26px' }, h('h2', { style: 'margin-bottom:6px' }, 'Rules in plain English'), h('ol', { class: 'rules' }, s.rules.map((r) => h('li', null, r)))),
    add(split, [h('div', { style: 'min-width:0' }, view.bar, view.panel), h('aside', null, form.form)])].filter(Boolean);
}

const VERDICTS = { passed: ['pass', 'Passed'], mixed: ['warn', 'Mixed'], failed: ['fail', 'Failed'], not_enough_data: ['none', 'Not enough data'] };
const CHECKS = { pass: ['pass', 'Pass'], warn: ['warn', 'Warning'], fail: ['fail', 'Fail'] };
function realityReport(r) {
  const [ic, word] = VERDICTS[r.verdict] || VERDICTS.not_enough_data;
  const m = (x) => (x?.metrics && typeof x.metrics === 'object' ? x.metrics : {});
  const before = m(r.split?.before), after = m(r.split?.after), bench = m(r.split?.benchmark_after);
  const rows = [['Return', 'total_return', (v) => pct(v, true)], ['Largest drop', 'max_drawdown', pct], ['Win rate', 'win_rate', pct], ['Trades', 'num_trades', (v) => num(v, 0)]];
  return h('div', { class: 'stack' },
    h('div', { class: 'verdict' }, h('span', { class: `is-${ic}` }, icon(ic)), h('div', null, h('h2', null, `${word}${isNum(r.passed) && isNum(r.total) ? `: ${r.passed} of ${r.total} checks passed` : ''}`), h('p', null, r.headline), r.period_text && h('p', { class: 'small muted' }, `Based on ${r.period_text}.`))),
    h('ul', { class: 'checks' }, list(r.checks).map((c) => {
      const [i, w] = CHECKS[c.status] || CHECKS.warn;
      return h('li', null, h('span', { class: `mark is-${i}` }, icon(i), w), h('div', null, h('h3', null, c.name), h('p', null, c.summary), h('p', { class: 'small muted' }, c.why)));
    })),
    r.split?.date && section('Earlier and later period', `The strategy is judged on prices after ${dateText(r.split.date)}, which were held back.`, equityChart(r.series, { split: r.split.date }),
      h('table', { style: 'margin-top:14px' }, h('thead', null, h('tr', null, h('th', { scope: 'col' }, 'Measure'), ['Earlier period', 'Later period', 'Buy and hold, later'].map((t) => h('th', { scope: 'col', class: 'n' }, t)))),
        h('tbody', null, rows.map(([label, key, f]) => h('tr', null, h('th', { scope: 'row' }, label), [before, after, bench].map((x) => h('td', { class: 'n' }, f(x[key])))))))),
    r.disclaimer && h('p', { class: 'small muted' }, r.disclaimer));
}

/* ---------- build by chat ---------- */
const modeTag = (mode) => tag(`Mode: ${mode === 'claude' ? 'Claude' : 'Guided'}`, 'plain');
const STAGES = { asking: 'In progress', ready: 'Tested', saved: 'Saved', error: 'Needs attention' };
async function startChat(text, btn, mode) {
  await busy(btn, 'Starting…', async () => {
    const chat = await post('/api/chat', mode ? { mode } : undefined);
    state.firstMessage = text ? { id: chat.chat_id, text } : null;
    location.hash = `#/build/${encodeURIComponent(chat.chat_id)}`;
  });
}
function composer(onsend, label, placeholder) {
  const box = h('textarea', { rows: 2, 'aria-label': label, placeholder, maxlength: 4000, onkeydown: (e) => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); } } });
  const btn = h('button', { type: 'submit', class: 'btn primary' }, 'Send');
  const send = () => { const text = box.value.trim(); if (text && !btn.disabled) onsend(text, btn, box); };
  return { el: h('form', { class: 'compose', onsubmit: (e) => { e.preventDefault(); send(); } }, box, btn), box, btn };
}
async function buildView() {
  const chats = list(await api('/api/chats'));
  const talk = composer((text, btn) => startChat(text, btn), 'Describe your strategy', 'For example: buy the Nasdaq 100 when RSI drops below 30, and get out when it is back above 50');
  talk.el.style.cssText = 'padding:0;border:0';
  const claude = state.health?.chat_mode === 'claude';
  const guide = button(claude ? 'Use the guided chat instead (free, no AI)' : 'Ask me questions instead', () => startChat(null, guide, 'guided'));
  return [head('Build by chat', h('p', null, 'Describe an idea in plain English. The chat asks what it needs to know, writes the strategy, and tests it.'), [modeTag(state.health?.chat_mode)]),
    h('div', { class: 'start' }, talk.el, h('div', null, guide),
      claude && h('p', { class: 'small muted' }, 'Claude answers in this chat. What you type is sent to Anthropic, and each answer uses a little of your API credit.')),
    section('Earlier chats', null, chats.length ? h('ul', { class: 'list' }, chats.map((c) => h('li', null, h('a', { href: `#/build/${encodeURIComponent(c.chat_id)}` }, h('span', null, c.title || 'Untitled chat'), h('span', { class: 'muted small nowrap' }, [STAGES[c.stage] || c.stage, c.updated && dateText(c.updated)].filter(Boolean).join(' · ')))))) : h('p', { class: 'muted', style: 'margin-top:8px' }, 'No chats yet.'))];
}
async function chatView(id, alive) {
  let chat = await api(`/api/chat/${encodeURIComponent(id)}`), sending = false, problem = null, draftTab = 'results';
  const log = h('div', { class: 'log', role: 'log', 'aria-live': 'polite', 'aria-label': 'Conversation', tabindex: '0' });
  const side = h('aside', { class: 'draft', 'aria-label': 'Draft strategy' });
  const talk = composer((text) => send(text), 'Your message', 'Type your answer');

  function drawLog(pending) {
    const msgs = list(chat.messages);
    const last = msgs[msgs.length - 1];
    log.replaceChildren(...msgs.map((m) => h('div', { class: `msg ${m.role === 'user' ? 'user' : ''}` }, h('span', { class: 'sr-only' }, m.role === 'user' ? 'You: ' : 'Strategy Lab: '), m.text)),
      ...pending ? [h('div', { class: 'msg user' }, pending), working(chat.mode === 'claude' ? 'Claude is working on it. Writing and testing a strategy can take a minute or two.' : 'Working on it. A test can take up to 20 seconds.')] : [],
      ...problem ? [note('error', problem.message)] : [],
      ...!pending && last?.role !== 'user' && list(last?.options).length ? [quickReplies(last)] : []);
    log.scrollTop = log.scrollHeight;
    talk.btn.disabled = !!pending;
  }
  function quickReplies(m) {
    if (!m.multi) return h('div', { class: 'options' }, m.options.map((o) => button(o, () => send(o), 'slim')));
    const picked = new Set();
    const done = button('Done', () => send(m.options.filter((o) => picked.has(o)).join(', ')), 'slim primary');
    done.disabled = true;
    return h('div', { class: 'options', role: 'group', 'aria-label': 'Pick one or more' }, m.options.map((o) => {
      const b = button(o, () => { picked.has(o) ? picked.delete(o) : picked.add(o); b.setAttribute('aria-pressed', picked.has(o)); done.disabled = !picked.size; }, 'slim');
      b.setAttribute('aria-pressed', 'false');
      return b;
    }), done);
  }
  async function send(text) {
    if (sending) return;
    sending = true; problem = null;
    talk.box.value = '';
    drawLog(text);
    side.classList.toggle('stale', !!chat.draft);
    try { chat = await post(`/api/chat/${encodeURIComponent(id)}/message`, { text }); } catch (err) { problem = err; if (alive()) talk.box.value = text; }
    sending = false;
    if (!alive()) return;
    side.classList.remove('stale');
    drawLog();
    drawDraft();
    talk.box.focus();
  }
  function drawDraft() {
    const d = chat.draft;
    if (!d) return side.replaceChildren(h('h2', null, 'Your strategy'), h('p', { class: 'muted' }, 'The rules, test results and code will show up here once the chat knows enough.'));
    const problems = list(d.problems), unsafe = d.lookahead && d.lookahead.ok === false;
    const name = h('input', { id: 'draft-name', maxlength: 60, value: d.name || chat.title || '' });
    const save = h('button', { type: 'submit', class: 'btn primary' }, 'Save');
    save.disabled = problems.length > 0 || unsafe || !d.code || !d.lookahead?.ok;
    const saveForm = h('form', { onsubmit: (e) => {
      e.preventDefault();
      if (!name.value.trim()) { toast('Give the strategy a name first.'); return name.focus(); }
      busy(save, 'Saving…', async () => {
        const out = await post(`/api/chat/${encodeURIComponent(id)}/save`, { name: name.value.trim() });
        chat = out.chat || { ...chat, stage: 'saved', saved_strategy_id: out.strategy_id };
        toast('Saved to My strategies');
        if (alive()) { drawLog(); drawDraft(); }
      });
    } }, h('div', { class: 'save' }, h('div', { class: 'field' }, h('label', { for: 'draft-name' }, 'Name'), name), save),
    save.disabled && h('p', { class: 'small muted', style: 'margin-top:6px' }, 'It can be saved once the test runs without problems.'));
    const view = tabs([
      { id: 'results', label: 'Results', view: () => h('div', { style: 'margin-top:16px' }, d.result ? renderResult(d.result, { small: true }) : h('p', { class: 'muted' }, 'No test results yet.')) },
      { id: 'rules', label: 'Rules', view: () => h('div', { style: 'margin-top:16px' }, list(d.rules).length ? h('ol', { class: 'rules' }, d.rules.map((r) => h('li', null, r))) : h('p', { class: 'muted' }, 'No rules yet.')) },
      { id: 'py', label: 'Python code', view: () => pythonView(d.code) }, { id: 'pine', label: 'Pine Script', view: () => pineView(d.pine) }], 'Draft', (t) => { draftTab = t; });
    view.pick(!d.result && draftTab === 'results' ? 'rules' : draftTab);
    side.replaceChildren(...[h('h2', null, 'Your strategy'),
      problems.length > 0 && note('error', h('h3', null, 'This draft has problems'), h('ul', null, problems.map((p) => h('li', null, p)))),
      unsafe && note('error', h('strong', null, 'It uses prices from the future, so its results cannot be trusted. '), d.lookahead.detail),
      chat.saved_strategy_id ? note('info', 'Saved. ', h('a', { href: `#/strategy/${encodeURIComponent(chat.saved_strategy_id)}` }, 'Open the strategy')) : saveForm,
      chat.saved_strategy_id && githubNote(chat.github, chat.saved_strategy_id),
      h('div', null, view.bar, view.panel)].filter(Boolean));
  }
  drawLog();
  drawDraft();
  const first = state.firstMessage;
  state.firstMessage = null;
  if (first?.id === id) send(first.text);
  setTimeout(() => { log.scrollTop = log.scrollHeight; });
  return [head(chat.title || 'New strategy', null, [modeTag(chat.mode), h('a', { class: 'btn', href: '#/build' }, 'New chat')], ['Earlier chats', '#/build']), h('div', { class: 'chat' }, h('div', { class: 'talk' }, log, talk.el), side)];
}

/* ---------- practice ---------- */
async function practiceView(id) {
  const all = list(await api('/api/paper')).sort((a, b) => (a.status === 'stopped') - (b.status === 'stopped'));
  const top = head('Practice', h('p', null, 'Strategies trading fake money on new prices as they arrive. Accounts update when you open this page.'));
  if (!all.length) return [top, empty('No practice accounts yet', 'Open a strategy and choose Practise with fake money. It starts from that moment, so you see how it does on prices nobody has seen yet.', h('a', { class: 'btn primary', href: '#/' }, 'Choose a strategy'))];
  const pick = all.find((a) => a.id === id) || all[0];
  const a = await api(`/api/paper/${encodeURIComponent(pick.id)}`);
  const stopped = a.status === 'stopped';
  const stop = button('Stop', async () => {
    if (!await confirmBox({ title: `Stop practising ${a.name}?`, text: 'The account stops trading and keeps its history. It cannot be started again, but you can open a new one.', action: 'Stop', danger: true })) return;
    await busy(stop, 'Stopping…', async () => { await post(`/api/paper/${encodeURIComponent(a.id)}/stop`); toast('Practice account stopped'); route(); });
  }, 'danger');
  return [top, all.length > 1 && h('div', { class: 'cards', style: 'margin:0 0 32px' }, all.map((x) => h('a', { class: 'card', href: `#/practice/${encodeURIComponent(x.id)}`, 'aria-current': x.id === a.id ? 'true' : null },
    h('div', { class: 'row', style: 'justify-content:space-between' }, h('h3', null, x.name), tag(x.status === 'stopped' ? 'Stopped' : 'Running', x.status === 'stopped' ? 'plain' : '')),
    h('dl', { class: 'stats' }, stat('Account', money(x.equity)), stat('Return', pct(x.return, true)))))),
  h('div', { class: 'stack' }, h('div', { class: 'stack', style: 'gap:20px' },
    h('div', { class: 'row', style: 'justify-content:space-between' }, h('div', null, h('h2', null, a.name), h('p', { class: 'muted' }, `${stopped ? 'Stopped. ' : ''}${list(a.symbols).join(', ')} on ${barText(a.interval).toLowerCase()}, started ${dateText(a.started)}`)), h('div', { class: 'row' }, h('a', { class: 'btn', href: `#/strategy/${encodeURIComponent(a.strategy_id)}` }, 'Open strategy'), !stopped && stop)),
    h('dl', { class: 'stats big' }, stat('Account value', money(a.equity), `started with ${money(a.cash)}`), stat('Return', pct(a.return, true), `Buy and hold ${pct(a.benchmark_return, true)}`), stat('Days running', num(a.days, 0)), stat('Trades', num(list(a.trades).length, 0))),
    !stopped && a.next_action && note('info', h('strong', null, 'What happens next: '), a.next_action), a.note && h('p', { class: 'muted' }, a.note)),
  list(a.series?.dates).length > 1 && section('Account value', null, equityChart(a.series, { height: 240 })),
  section('Open positions', null, positionsTable(a.open_positions)), section('Trades', null, tradesTable(a.trades)))].filter(Boolean);
}

/* ---------- signals ---------- */
let pollTimer;
const MINUTE = 60_000;
const alertsOn = () => 'Notification' in window && Notification.permission === 'granted' && store.get('alerts', false);
const remember = (key, ids) => store.set(key, [...new Set([...store.get(key, []), ...ids])].slice(-500));

async function poll() {
  clearTimeout(pollTimer);
  const shellNow = $nav;
  try {
    state.signals = await api('/api/signals');
    state.signalsError = null;
  } catch (err) {
    if (err instanceof LoginNeeded) return;
    state.signalsError = err;
  }
  if ($nav !== shellNow || !$nav.isConnected) return;
  const fresh = list(state.signals?.signals).filter((s) => s.is_new);
  if (alertsOn()) {
    const told = new Set(store.get('notified', []));
    for (const s of fresh.filter((x) => !told.has(x.id))) {
      try {
        const n = new Notification(`${DEMO ? 'Demo: ' : ''}${actionText(s.action)} ${s.symbol}`, { body: s.text, tag: s.id });
        n.onclick = () => { focus(); location.hash = '#/signals'; n.close(); };
      } catch { /* blocked by the browser */ }
    }
    remember('notified', fresh.map((s) => s.id));
  }
  state.onSignals?.();
  drawBadge();
  pollTimer = setTimeout(poll, MINUTE);
}
function drawBadge() {
  const seen = new Set(store.get('seen', []));
  const unread = list(state.signals?.signals).filter((s) => s.is_new && !seen.has(s.id)).length;
  const link = $nav?.querySelector('a[href="#/signals"]');
  link?.querySelector('.badge')?.remove();
  if (unread) link?.append(h('span', { class: 'badge' }, unread, h('span', { class: 'sr-only' }, ' new')));
}
const actionText = (a) => ({ BUY: 'Buy', SHORT: 'Short', CLOSE: 'Close', HOLD: 'Hold', NONE: 'No action' }[a] || a);
function signalsView() {
  const alerts = h('div'), body = h('div', { class: 'stack' });
  const drawAlerts = () => {
    const p = 'Notification' in window ? Notification.permission : 'unsupported';
    alerts.replaceChildren(alertsOn() ? h('div', { class: 'row' }, h('span', { class: 'mark is-pass' }, icon('pass'), 'Alerts are on'), button('Turn off', () => { store.set('alerts', false); drawAlerts(); }, 'slim'))
      : p === 'denied' ? h('p', { class: 'muted' }, 'This browser is blocking alerts for this page. Allow notifications in the site settings beside the address bar, then reload.')
        : p === 'unsupported' ? h('p', { class: 'muted' }, 'This browser cannot show alerts.')
          : button('Turn on alerts', async () => {
            if (await Notification.requestPermission() === 'granted') {
              store.set('alerts', true);
              remember('notified', list(state.signals?.signals).filter((s) => s.is_new).map((s) => s.id));   // already on screen
              toast('Alerts are on');
            }
            drawAlerts();
          }, 'primary'));
  };
  const table = (rows) => h('div', { class: 'scroll' }, h('table', null, h('thead', null, h('tr', null, [['Signal'], ['Market'], ['Strategy'], ['Formed on'], ['Price', 1], ['Stop', 1], ['Target', 1], ['Shares', 1]].map(([c, n]) => h('th', { scope: 'col', class: n ? 'n' : null }, c)))),
    h('tbody', null, rows.map((s) => h('tr', null, h('th', { scope: 'row' }, h('span', { class: 'row' }, actionText(s.action), s.is_new && tag('New')), h('span', { class: 'small muted', style: 'display:block;font-weight:400;max-width:46ch' }, s.text)),
      h('td', { title: symbolName(s.symbol) }, s.symbol), h('td', null, h('a', { href: `#/strategy/${encodeURIComponent(s.strategy_id)}` }, s.name)), h('td', { class: 'nowrap' }, dateText(s.time)),
      h('td', { class: 'n' }, money(s.price)), h('td', { class: 'n' }, money(s.stop_price)), h('td', { class: 'n' }, money(s.target_price)), h('td', { class: 'n' }, shares(s.suggested_shares)))))));
  function draw() {
    const all = list(state.signals?.signals);
    const act = all.filter((s) => ['BUY', 'SHORT', 'CLOSE'].includes(s.action)).sort((a, b) => (b.is_new === true) - (a.is_new === true) || String(b.time).localeCompare(String(a.time)));
    const quiet = all.filter((s) => !act.includes(s));
    body.replaceChildren(...[state.signalsError && note('error', state.signalsError.message, ' Trying again every minute.'),
      !state.signals && !state.signalsError && working('Checking for signals…'),
      state.signals && !all.length && empty('No signals yet', 'Signals come from your running practice accounts. Start one from a strategy page.', h('a', { class: 'btn', href: '#/' }, 'Choose a strategy')),
      act.length > 0 && section('Signals to act on', 'What each strategy wants to do at the next open, for practice.', table(act)),
      quiet.length > 0 && section('Nothing to do', null, table(quiet)),
      state.signals?.checked && h('p', { class: 'small muted' }, `Last checked ${dateText(state.signals.checked)}. This page checks again every minute.`)].filter(Boolean));
    remember('seen', all.filter((s) => s.is_new).map((s) => s.id));
    drawBadge();
  }
  state.onSignals = draw;
  drawAlerts();
  draw();
  const now = button('Check now', () => busy(now, 'Checking…', poll));
  return [head('Signals', h('p', null, 'What your practice accounts want to do next. Alerts only work while this app is open in your browser.'), [alerts, now]), body];
}

/* ---------- start ---------- */
const savedTheme = store.get('theme', null);
if (savedTheme) document.documentElement.dataset.theme = savedTheme;
boot();
