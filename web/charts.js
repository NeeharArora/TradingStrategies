// Small SVG charts. Colours come from CSS classes, so a theme change needs no redraw.
const NS = 'http://www.w3.org/2000/svg';
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

export function svg(tag, attrs = {}, ...kids) {
  const el = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) if (v != null) el.setAttribute(k, v);
  for (const kid of kids) if (kid != null) el.append(kid);
  return el;
}
function div(cls, text) {
  const el = document.createElement('div');
  el.className = cls;
  if (text != null) el.textContent = text;
  return el;
}

// Dates are split by hand: new Date("2026-12-30") would shift a day in US time zones.
export function parts(text) {
  const m = /^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2}))?/.exec(text || '');
  return m ? { y: +m[1], mo: +m[2], d: +m[3], h: m[4] == null ? null : +m[4], mi: m[5] == null ? null : +m[5] } : null;
}
export function dateText(text) {
  const p = parts(text);
  if (!p) return text ? String(text) : '–';
  const day = `${MONTHS[p.mo - 1]} ${p.d}, ${p.y}`;
  if (p.h == null) return day;
  return `${day}, ${p.h % 12 || 12}:${String(p.mi).padStart(2, '0')} ${p.h < 12 ? 'AM' : 'PM'}`;
}

function niceTicks(lo, hi, count) {
  if (!(hi > lo)) { const pad = Math.abs(lo) * 0.05 || 1; lo -= pad; hi += pad; }
  const raw = (hi - lo) / count, mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((k) => k * mag).find((v) => v >= raw * 0.999);
  const ticks = [];
  for (let v = Math.floor(lo / step + 1e-9) * step; v < hi + step * 0.999; v += step) ticks.push(Math.abs(v) < step / 1e6 ? 0 : v);
  return ticks;
}

function dateTicks(dates, max) {
  const first = parts(dates[0]), last = parts(dates[dates.length - 1]);
  if (!first || !last) return [];
  const months = (last.y - first.y) * 12 + last.mo - first.mo;
  const label = (p) => months > 30 ? String(p.y) : months > 3 ? `${MONTHS[p.mo - 1]} ${p.y}` : `${MONTHS[p.mo - 1]} ${p.d}`;
  const ticks = [];
  let prev = label(first);
  dates.forEach((d, i) => {
    const text = label(parts(d) || first);
    if (text !== prev) { ticks.push({ i, text }); prev = text; }
  });
  if (!ticks.length) ticks.push({ i: 0, text: prev });
  const every = Math.ceil(ticks.length / max);
  return ticks.filter((_, k) => k % every === 0);
}

// Shared by every chart: redraw on resize, pointer and arrow-key readout, one tooltip.
function frame({ label, height, count, draw, title, rows }) {
  const wrap = div('chart');
  wrap.tabIndex = 0;
  wrap.setAttribute('role', 'img');
  wrap.setAttribute('aria-label', `${label}. Use the left and right arrow keys to read values.`);
  const tip = div('chart-tip');
  tip.hidden = true;
  const live = div('sr-only');
  live.setAttribute('aria-live', 'polite');
  let root = null, geo = null, at = null, width = 0;

  function hide() { at = null; tip.hidden = true; if (geo) geo.mark(null); }
  function show(i, speak) {
    if (!geo) return;
    at = Math.max(0, Math.min(count - 1, i));
    geo.mark(at);
    tip.replaceChildren(div('chart-tip-title', title(at)));
    for (const r of rows(at)) {
      const row = div('chart-tip-row');
      row.append(div(`key ${r.cls}`), Object.assign(document.createElement('strong'), { textContent: r.value }), div('muted', r.name));
      tip.append(row);
    }
    tip.hidden = false;
    const x = geo.x(at), w = tip.offsetWidth;
    tip.style.left = `${x + 14 + w > width ? Math.max(0, x - 14 - w) : x + 14}px`;
    if (speak) live.textContent = `${title(at)}: ${rows(at).map((r) => `${r.name} ${r.value}`).join(', ')}`;
  }
  function render() {
    const w = Math.floor(wrap.clientWidth);
    if (!w || w === width) return;
    width = w;
    if (root) root.remove();
    root = svg('svg', { width: w, height, viewBox: `0 0 ${w} ${height}`, 'aria-hidden': 'true' });
    geo = draw(root, w, height);
    wrap.prepend(root);
    if (at != null) show(at);
  }
  wrap.addEventListener('pointermove', (e) => geo && show(geo.index(e.clientX - wrap.getBoundingClientRect().left)));
  wrap.addEventListener('pointerleave', hide);
  wrap.addEventListener('blur', hide);
  wrap.addEventListener('keydown', (e) => {
    const big = Math.max(1, Math.round(count / 50));
    const move = { ArrowLeft: -big, ArrowRight: big, Home: -count, End: count }[e.key];
    if (e.key === 'Escape') return hide();
    if (!move) return;
    e.preventDefault();
    show(at == null ? (move < 0 ? 0 : count - 1) : at + move, true);
  });
  wrap.append(tip, live);
  new ResizeObserver(render).observe(wrap);
  return wrap;
}

function axes(root, w, h, m, ticks, y, format) {
  for (const t of ticks) {
    root.append(svg('line', { class: t === 0 ? 'axis' : 'grid', x1: m.l, x2: w - m.r, y1: y(t), y2: y(t) }));
    const text = svg('text', { class: 'tick', x: m.l - 8, y: y(t) + 4, 'text-anchor': 'end' });
    text.textContent = format(t);
    root.append(text);
  }
}

export function legend(items) {
  const el = div('legend');
  for (const it of items) {
    const row = div('legend-item');
    row.append(div(`key ${it.cls}`), document.createTextNode(it.name));
    if (it.value) row.append(Object.assign(document.createElement('strong'), { textContent: it.value }));
    el.append(row);
  }
  return el;
}

// series: [{name, cls: 's1'|'s2', values, area?}]
export function lineChart({ dates, series, format, axisFormat, height = 260, label, split, fromZero }) {
  const n = dates.length;
  const all = series.flatMap((s) => s.values.filter((v) => v != null));
  const splitAt = split ? dates.findIndex((d) => d.slice(0, split.length) >= split) : -1;
  return frame({
    label, height, count: n,
    title: (i) => dateText(dates[i]),
    rows: (i) => series.map((s) => ({ name: s.name, cls: s.cls, value: s.values[i] == null ? '–' : format(s.values[i]) })),
    draw(root, w, h) {
      const m = { l: 60, r: 12, t: splitAt > 0 ? 26 : 10, b: 26 };
      const ticks = niceTicks(Math.min(...all), fromZero ? 0 : Math.max(...all), 4);
      const lo = ticks[0], hi = ticks[ticks.length - 1];
      const x = (i) => m.l + (n < 2 ? 0 : (i / (n - 1)) * (w - m.l - m.r));
      const y = (v) => m.t + ((hi - v) / (hi - lo)) * (h - m.t - m.b);
      if (splitAt > 0) root.append(svg('rect', { class: 'later', x: x(splitAt), y: m.t, width: w - m.r - x(splitAt), height: h - m.t - m.b }));
      axes(root, w, h, m, ticks, y, axisFormat || format);
      let lastX = -1e9;
      for (const t of dateTicks(dates, Math.max(2, Math.floor(w / 95)))) {
        if (x(t.i) - lastX < 60 || x(t.i) > w - 24) continue;
        lastX = x(t.i);
        const text = svg('text', { class: 'tick', x: lastX, y: h - 7, 'text-anchor': t.i === 0 ? 'start' : 'middle' });
        text.textContent = t.text;
        root.append(text);
      }
      const dots = [];
      for (const s of [...series].reverse()) {
        let d = '', pen = false, first = null, last = null;
        s.values.forEach((v, i) => {
          if (v == null) { pen = false; return; }
          d += `${pen ? 'L' : 'M'}${x(i).toFixed(1)},${y(v).toFixed(1)}`;
          pen = true; first ??= i; last = i;
        });
        if (last == null) continue;
        if (s.area) root.append(svg('path', { class: `area ${s.cls}`, d: `${d}L${x(last)},${y(fromZero ? 0 : lo)}L${x(first)},${y(fromZero ? 0 : lo)}Z` }));
        root.append(svg('path', { class: `line ${s.cls}`, d }));
        const dot = svg('circle', { class: `dot ${s.cls}`, r: 4.5 });
        dot.style.display = 'none';
        dots.push({ dot, s });
      }
      if (splitAt > 0) {
        const sx = x(splitAt);
        root.append(svg('line', { class: 'marker', x1: sx, x2: sx, y1: 6, y2: h - m.b }));
        const a = svg('text', { class: 'tick strong', x: sx - 8, y: 16, 'text-anchor': 'end' });
        a.textContent = 'Earlier period';
        const b = svg('text', { class: 'tick strong', x: sx + 8, y: 16 });
        b.textContent = 'Later period';
        root.append(a, b);
      }
      const hair = svg('line', { class: 'hair', y1: m.t, y2: h - m.b });
      hair.style.display = 'none';
      root.append(hair, ...dots.map((o) => o.dot));
      return {
        x,
        index: (px) => Math.round(((px - m.l) / (w - m.l - m.r)) * (n - 1)),
        mark(i) {
          hair.style.display = i == null ? 'none' : '';
          if (i != null) { hair.setAttribute('x1', x(i)); hair.setAttribute('x2', x(i)); }
          for (const { dot, s } of dots) {
            const v = i == null ? null : s.values[i];
            dot.style.display = v == null ? 'none' : '';
            if (v != null) { dot.setAttribute('cx', x(i)); dot.setAttribute('cy', y(v)); }
          }
        },
      };
    },
  });
}

// groups: [{label, values: [strategy, benchmark]}], names and classes per series
export function barChart({ groups, names, classes, format, axisFormat, height = 220, label }) {
  const all = groups.flatMap((g) => g.values.filter((v) => v != null));
  return frame({
    label, height, count: groups.length,
    title: (i) => groups[i].label,
    rows: (i) => names.map((name, k) => ({ name, cls: classes[k], value: groups[i].values[k] == null ? '–' : format(groups[i].values[k]) })),
    draw(root, w, h) {
      const m = { l: 60, r: 12, t: 10, b: 26 };
      const ticks = niceTicks(Math.min(0, ...all), Math.max(0, ...all), 4);
      const lo = ticks[0], hi = ticks[ticks.length - 1];
      const band = (w - m.l - m.r) / groups.length;
      const bw = Math.max(2, Math.min(24, (band * 0.62 - 2) / names.length));
      const y = (v) => m.t + ((hi - v) / (hi - lo)) * (h - m.t - m.b);
      const mid = (i) => m.l + band * (i + 0.5);
      const hover = svg('rect', { class: 'band', y: m.t, width: band, height: h - m.t - m.b });
      hover.style.display = 'none';
      root.append(hover);
      axes(root, w, h, m, ticks, y, axisFormat || format);
      const every = Math.ceil(44 / band);
      groups.forEach((g, i) => {
        g.values.forEach((v, k) => {
          if (v == null) return;
          const x0 = mid(i) - (names.length * bw + (names.length - 1) * 2) / 2 + k * (bw + 2);
          const y0 = y(0), y1 = y(v), r = Math.min(4, bw / 2, Math.abs(y1 - y0)), up = v >= 0 ? 1 : -1;
          root.append(svg('path', { class: `bar ${classes[k]}`, d: `M${x0},${y0}V${y1 + up * r}Q${x0},${y1} ${x0 + r},${y1}H${x0 + bw - r}Q${x0 + bw},${y1} ${x0 + bw},${y1 + up * r}V${y0}Z` }));
        });
        if (i % every === 0) {
          const text = svg('text', { class: 'tick', x: mid(i), y: h - 7, 'text-anchor': 'middle' });
          text.textContent = g.label;
          root.append(text);
        }
      });
      return {
        x: mid,
        index: (px) => Math.floor((px - m.l) / band),
        mark(i) {
          hover.style.display = i == null ? 'none' : '';
          if (i != null) hover.setAttribute('x', mid(i) - band / 2);
        },
      };
    },
  });
}

export function sparkline(values, label) {
  const pts = (values || []).filter((v) => v != null);
  if (pts.length < 2) return null;
  const w = 240, h = 48, lo = Math.min(...pts), hi = Math.max(...pts);
  const y = (v) => 3 + (hi === lo ? 0.5 : (hi - v) / (hi - lo)) * (h - 6);
  const d = pts.map((v, i) => `${i ? 'L' : 'M'}${((i / (pts.length - 1)) * w).toFixed(1)},${y(v).toFixed(1)}`).join('');
  return svg('svg', { class: 'spark', viewBox: `0 0 ${w} ${h}`, preserveAspectRatio: 'none', role: 'img', 'aria-label': label },
    svg('path', { class: 'area s1', d: `${d}L${w},${h}L0,${h}Z` }),
    svg('path', { class: 'line s1', d, 'vector-effect': 'non-scaling-stroke' }));
}
