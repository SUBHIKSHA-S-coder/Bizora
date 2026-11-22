// BIZORA mini charts: small SVG bar / horizontal bar / line charts built with DOM calls only.
// No external library, works offline and under the strict Content-Security-Policy. Used by the assistant and the Forecast screen.
(function () {
  const NS = 'http://www.w3.org/2000/svg';
  const C = { navy: '#1f3a5f', orange: '#e8862a', grey: '#9aa7b6', red: '#c0392b', band: 'rgba(232,134,42,.16)', grid: '#e6ebf1', text: '#5b6b7f' };
  const s = (tag, attrs, text) => { const e = document.createElementNS(NS, tag); for (const k in attrs) e.setAttribute(k, attrs[k]); if (text !== undefined) e.textContent = text; return e; };
  const fmt = (v, unit) => {
    if (v === null || v === undefined) return '';
    const a = Math.abs(v);
    let t = a >= 1e7 ? (v / 1e7).toFixed(2) + ' Cr' : a >= 1e5 ? (v / 1e5).toFixed(2) + ' L' : a >= 1e3 ? (v / 1e3).toFixed(1) + 'k' : (Math.round(v * 100) / 100).toLocaleString('en-IN');
    return unit === '₹' ? '₹' + t : t;
  };
  const nice = (max) => { if (max <= 0) return 1; const p = Math.pow(10, Math.floor(Math.log10(max))); const n = max / p; return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 5 ? 5 : 10) * p; };

  function hbar(spec, W) {
    const vals = spec.series[0].values, n = vals.length, rowH = 24, left = Math.min(190, W * 0.38), right = 70, top = 6;
    const H = top + n * rowH + 6, svg = s('svg', { viewBox: `0 0 ${W} ${H}`, width: '100%', role: 'img', 'aria-label': spec.title || 'chart' });
    const max = Math.max(...vals.map(v => Math.abs(v || 0)), 1), hasNeg = vals.some(v => v < 0);
    const plotW = W - left - right, zero = hasNeg ? left + plotW * (Math.abs(Math.min(...vals)) / (max + Math.abs(Math.min(...vals)))) : left;
    const scale = hasNeg ? plotW / (max + Math.abs(Math.min(...vals))) : plotW / max;
    vals.forEach((v, i) => {
      const y = top + i * rowH, w = Math.abs(v || 0) * scale, x = v < 0 ? zero - w : zero;
      const red = (spec.negative && v < 0) || (spec.alert && spec.alert[i]);
      svg.appendChild(s('text', { x: left - 8, y: y + 15, 'text-anchor': 'end', 'font-size': 11.5, fill: '#24364f' }, String(spec.labels[i]).slice(0, 28)));
      svg.appendChild(s('rect', { x, y: y + 4, width: Math.max(w, 1), height: rowH - 8, rx: 3, fill: red ? C.red : (i === 0 && !spec.alert ? C.orange : C.navy) }));
      svg.appendChild(s('text', { x: (v < 0 ? x - 4 : x + w + 4), y: y + 15, 'text-anchor': v < 0 ? 'end' : 'start', 'font-size': 11, fill: C.text }, fmt(v, spec.unit)));
    });
    if (hasNeg) svg.appendChild(s('line', { x1: zero, x2: zero, y1: 0, y2: H, stroke: C.grey, 'stroke-width': 1 }));
    return svg;
  }

  function xy(spec, W, kind) {
    const H = 210, L = 56, R = 28, T = 10, B = 34, n = spec.labels.length, plotW = W - L - R, plotH = H - T - B;
    const all = [];
    spec.series.forEach(sr => sr.values.forEach(v => { if (v !== null && v !== undefined) all.push(v); }));
    if (spec.band) spec.band.high.forEach(v => { if (v !== null && v !== undefined) all.push(v); });
    const max = nice(Math.max(...all, 1)), svg = s('svg', { viewBox: `0 0 ${W} ${H}`, width: '100%', role: 'img', 'aria-label': spec.title || 'chart' });
    const X = i => L + (kind === 'bar' ? (i + 0.5) * plotW / n : (n === 1 ? plotW / 2 : i * plotW / (n - 1)));
    const Y = v => T + plotH - (v / max) * plotH;
    for (let k = 0; k <= 4; k++) {
      const v = max * k / 4;
      svg.appendChild(s('line', { x1: L, x2: W - R, y1: Y(v), y2: Y(v), stroke: C.grid }));
      svg.appendChild(s('text', { x: L - 6, y: Y(v) + 4, 'text-anchor': 'end', 'font-size': 10.5, fill: C.text }, fmt(v, spec.unit)));
    }
    const every = Math.max(1, Math.ceil(n / 9));
    spec.labels.forEach((lb, i) => { if (i % every === 0 || i === n - 1) svg.appendChild(s('text', { x: X(i), y: H - 12, 'text-anchor': 'middle', 'font-size': 10.5, fill: C.text }, lb)); });
    if (kind === 'bar') {
      const bw = Math.max(2, plotW / n * 0.7);
      spec.series[0].values.forEach((v, i) => { if (v !== null) svg.appendChild(s('rect', { x: X(i) - bw / 2, y: Y(Math.max(v, 0)), width: bw, height: Math.abs(Y(0) - Y(v)), rx: 2, fill: C.navy })); });
      return svg;
    }
    if (spec.band) {
      const pts = [], back = [];
      spec.band.high.forEach((v, i) => { if (v !== null && v !== undefined) { pts.push(`${X(i)},${Y(v)}`); back.unshift(`${X(i)},${Y(spec.band.low[i])}`); } });
      if (pts.length) svg.appendChild(s('polygon', { points: pts.concat(back).join(' '), fill: C.band }));
    }
    spec.series.forEach((sr, k) => {
      let d = '', pen = false;
      sr.values.forEach((v, i) => { if (v === null || v === undefined) { pen = false; return; } d += (pen ? 'L' : 'M') + X(i) + ' ' + Y(v) + ' '; pen = true; });
      const col = sr.style === 'dashed' ? C.orange : (k === 0 ? C.navy : C.grey);
      svg.appendChild(s('path', { d, fill: 'none', stroke: col, 'stroke-width': 2.2, 'stroke-dasharray': sr.style === 'dashed' ? '6 4' : '' }));
      sr.values.forEach((v, i) => { if (v !== null && v !== undefined) svg.appendChild(s('circle', { cx: X(i), cy: Y(v), r: 2.6, fill: col })); });
    });
    return svg;
  }

  function render(host, spec) {
    host.textContent = '';
    if (!spec || !spec.labels || !spec.labels.length) return;
    const W = Math.max(320, Math.min(host.clientWidth || 640, 820));
    const box = document.createElement('figure'); box.className = 'minichart';
    if (spec.title) { const cap = document.createElement('figcaption'); cap.textContent = spec.title; box.appendChild(cap); }
    box.appendChild(spec.type === 'hbar' ? hbar(spec, W) : xy(spec, W, spec.type === 'bar' ? 'bar' : 'line'));
    if (spec.type === 'line' && spec.series.length > 1) {
      const lg = document.createElement('div'); lg.className = 'legend';
      spec.series.forEach((sr, k) => { const it = document.createElement('span'); it.className = 'k' + (sr.style === 'dashed' ? ' f' : k ? ' g' : ''); it.textContent = sr.name; lg.appendChild(it); });
      if (spec.band) { const b = document.createElement('span'); b.className = 'k b'; b.textContent = '80% range'; lg.appendChild(b); }
      box.appendChild(lg);
    }
    host.appendChild(box);
  }
  window.BizChart = { render };
})();
