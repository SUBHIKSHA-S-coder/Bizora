/* Live dashboard: charts + periodic refresh from /api/dashboard (role-filtered on the server). */
(() => {
  const cfg = document.getElementById('dash-config').dataset;
  let data = JSON.parse(document.getElementById('dash-data').textContent);
  const C = { accent: '#d9822b', ink: '#1f3a5f', green: '#1f7a6d', red: '#b4372f', amber: '#e0a458', grid: '#eef1f5', blue: '#1d5fa8', grey: '#9aa6b5' };
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const inr = (v, dec = 0) => Number(v || 0).toLocaleString('en-IN', { minimumFractionDigits: dec, maximumFractionDigits: dec });
  const nice = d => { if (!d) return '-'; const x = new Date(d.slice(0, 10) + 'T00:00:00'); return isNaN(x) ? d : x.toLocaleDateString('en-GB', { day: '2-digit', month: 'short', year: 'numeric' }).replace(/ /g, '-'); };
  const charts = {};

  function chartsDraw(d) {
    if (typeof Chart === 'undefined') return;
    Chart.defaults.font.family = 'Inter, system-ui, sans-serif'; Chart.defaults.color = '#687589';
    const upd = (key, make, apply) => { const el = document.getElementById(key); if (!el) return; if (!charts[key]) charts[key] = new Chart(el, make()); else { apply(charts[key]); charts[key].update(); } };
    if (d.sales) {
      const t = d.sales.trend, labels = t.days.map(x => x.slice(8) + '/' + x.slice(5, 7));
      upd('chart-sales', () => ({ data: { labels, datasets: [
          { type: 'bar', label: 'Sales ₹', data: t.sales, backgroundColor: C.accent, borderRadius: 4, yAxisID: 'y', order: 2 },
          { type: 'line', label: 'Orders', data: t.orders, borderColor: C.ink, backgroundColor: C.ink, tension: .35, pointRadius: 2, yAxisID: 'y1', order: 1 }] },
        options: { maintainAspectRatio: false, interaction: { mode: 'index', intersect: false },
          plugins: { legend: { position: 'bottom', labels: { boxWidth: 10 } }, tooltip: { callbacks: { label: c => c.dataset.yAxisID === 'y' ? ' ₹ ' + inr(c.raw) : ' ' + c.raw + ' orders' } } },
          scales: { y: { grid: { color: C.grid }, ticks: { callback: v => v >= 100000 ? (v / 100000).toFixed(1) + 'L' : (v / 1000) + 'k' } }, y1: { position: 'right', grid: { display: false }, ticks: { precision: 0 } }, x: { grid: { display: false } } } } }),
        ch => { ch.data.labels = labels; ch.data.datasets[0].data = t.sales; ch.data.datasets[1].data = t.orders; });
      const colours = { 'Dispatched': C.green, 'Pending Dispatch': C.blue, 'Pending Verification': C.amber, 'Cancelled': C.grey };
      upd('chart-status', () => ({ type: 'doughnut', data: { labels: d.sales.status.map(s => s.status), datasets: [{ data: d.sales.status.map(s => s.count), backgroundColor: d.sales.status.map(s => colours[s.status] || C.grey), borderWidth: 2 }] },
        options: { maintainAspectRatio: false, cutout: '64%', plugins: { legend: { position: 'bottom', labels: { boxWidth: 10 } } } } }),
        ch => { ch.data.labels = d.sales.status.map(s => s.status); ch.data.datasets[0].data = d.sales.status.map(s => s.count); ch.data.datasets[0].backgroundColor = d.sales.status.map(s => colours[s.status] || C.grey); });
    }
    if (d.production) {
      const bp = d.production.by_product;
      upd('chart-production', () => ({ type: 'bar', data: { labels: bp.map(x => x.product), datasets: [
          { label: 'Good packets', data: bp.map(x => x.output), backgroundColor: C.green, borderRadius: 3 },
          { label: 'Wastage', data: bp.map(x => x.wastage), backgroundColor: C.red, borderRadius: 3 }] },
        options: { indexAxis: 'y', maintainAspectRatio: false, plugins: { legend: { position: 'bottom', labels: { boxWidth: 10 } },
          tooltip: { callbacks: { afterBody: items => 'Yield ' + bp[items[0].dataIndex].yield_pct + '%' } } },
          scales: { x: { stacked: true, grid: { color: C.grid } }, y: { stacked: true, grid: { display: false } } } } }),
        ch => { ch.data.labels = bp.map(x => x.product); ch.data.datasets[0].data = bp.map(x => x.output); ch.data.datasets[1].data = bp.map(x => x.wastage); });
    }
    if (d.receivables) {
      const r = d.receivables, vals = [r.not_due, r.d1_30, r.d31_60, r.d60_plus];
      upd('chart-ageing', () => ({ type: 'bar', data: { labels: ['Not due', '1-30 days', '31-60 days', '60+ days'], datasets: [{ data: vals, backgroundColor: [C.green, C.amber, C.accent, C.red], borderRadius: 4 }] },
        options: { indexAxis: 'y', maintainAspectRatio: false, plugins: { legend: { display: false }, tooltip: { callbacks: { label: c => ' ₹ ' + inr(c.raw) } } },
          scales: { x: { grid: { color: C.grid }, ticks: { callback: v => v >= 100000 ? (v / 100000).toFixed(1) + 'L' : (v / 1000) + 'k' } }, y: { grid: { display: false } } } } }),
        ch => { ch.data.datasets[0].data = vals; });
    }
  }

  function animateNumber(el, to, fmt) {
    const from = Number(el.dataset.value || 0); el.dataset.value = to;
    if (from === to) return;
    const show = v => el.textContent = (fmt === 'inr' ? '₹ ' : '') + inr(v);
    const t0 = performance.now(), dur = 700;
    const step = now => { const k = Math.min(1, (now - t0) / dur), e = 1 - Math.pow(1 - k, 3); show(from + (to - from) * e); if (k < 1) requestAnimationFrame(step); };
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) show(to); else requestAnimationFrame(step);
    el.classList.remove('flash'); void el.offsetWidth; el.classList.add('flash');
  }

  const badge = s => { const m = { 'Pending Verification': 'amber', 'Pending Dispatch': 'blue', 'Dispatched': 'green', 'Cancelled': 'grey', 'Critical': 'red', 'Low': 'amber' }; return `<span class="st st-${m[s] || 'grey'}">${esc(s)}</span>`; };
  const icons = { Sales: 'cart3', Billing: 'receipt', Production: 'gear', Accounts: 'cash-coin', Purchase: 'truck', Stores: 'box-seam', Customers: 'people', Suppliers: 'building', Products: 'tag' };

  function tables(d, prev) {
    const seen = new Set((prev.recent_orders || []).map(o => o.order_no));
    const t = document.getElementById('tbl-orders');
    if (t && d.recent_orders) t.innerHTML = d.recent_orders.map(o => `<tr class="${seen.has(o.order_no) ? '' : 'new'}"><td class="mono">${esc(o.order_no)}</td><td class="nw">${nice(o.order_date)} <span class="muted">${esc(o.order_time)}</span></td>
      <td>${esc(o.customer_name)} <span class="muted">· ${esc(o.city)}</span></td><td class="muted">${esc(o.channel.split(' (')[0])}</td><td class="num">${inr(o.value)}</td><td>${badge(o.status)}</td></tr>`).join('') || '<tr><td colspan="6" class="text-center muted py-4">No orders yet.</td></tr>';
    const b = document.getElementById('tbl-batches');
    if (b && d.production) { const old = new Set((prev.production?.recent || []).map(x => x.batch_no));
      b.innerHTML = d.production.recent.map(x => `<tr class="${old.has(x.batch_no) ? '' : 'new'}"><td class="mono">${esc(x.batch_no)}</td><td class="nw">${nice(x.production_date)}</td><td>${esc(x.product_name)}</td>
        <td class="num">${x.actual_output_packets}/${x.expected_output_packets}</td><td class="num">${x.wastage_packets}</td>
        <td><span class="st st-${x.yield_pct < 90 ? 'red' : x.yield_pct < 95 ? 'amber' : 'green'}">${x.yield_pct}%</span>${x.yield_pct < 90 ? ' <span class="muted" style="font-size:11.5px">' + esc(x.wastage_reason) + '</span>' : ''}</td></tr>`).join(''); }
    const a = document.getElementById('tbl-alerts');
    if (a && d.inventory) { const inv = d.inventory;
      a.innerHTML = inv.rm_alerts.map(x => `<tr><td>${esc(x.name)}</td><td class="muted">Raw material</td><td class="num">${inr(x.balance, 1)} ${esc(x.uom)}</td><td class="num">reorder ${inr(x.reorder_level)}</td>
        <td><div class="bar ${x.severity === 'Critical' ? 'red' : ''}"><span style="width:${Math.min(x.cover_pct, 100)}%"></span></div><div class="muted" style="font-size:11px">${x.cover_pct}% of reorder · ${inr(x.on_order)} on order</div></td><td>${badge(x.severity)}</td></tr>`).join('')
        + inv.fg_alerts.map(x => `<tr><td>${esc(x.name)}</td><td class="muted">Finished goods</td><td class="num">${inr(x.free)} pkts free</td><td class="num">safety ${inr(x.safety_stock)}</td>
        <td><div class="muted" style="font-size:11.5px">${inr(x.in_stock)} in stock − ${inr(x.reserved)} reserved</div></td><td>${badge(x.severity)}</td></tr>`).join('')
        || '<tr><td colspan="6" class="text-center muted py-4">All stock above reorder and safety levels.</td></tr>'; }
    const o = document.getElementById('tbl-overdue');
    if (o && d.receivables) o.innerHTML = d.receivables.top_overdue.map(c => `<tr><td>${esc(c.customer)} <span class="muted">· ${esc(c.city)}</span></td><td class="num">${inr(c.overdue)}</td><td class="nw">${nice(c.oldest_due)}</td></tr>`).join('') || '<tr><td colspan="3" class="text-center muted py-3">Nothing overdue.</td></tr>';
    const f = document.getElementById('feed');
    if (f && d.activity) { const old = new Set((prev.activity?.items || []).map(e => e.ref + e.time));
      f.innerHTML = d.activity.items.map(e => `<li class="${old.has(e.ref + e.time) ? '' : 'new'}"><div class="dot ${esc(e.module)}"><i class="bi bi-${icons[e.module] || 'dot'}"></i></div>
        <div><div class="t">${esc(e.time)} · ${esc(e.module)} · <span class="mono">${esc(e.ref)}</span>${e.simulated ? ' <span class="st st-amber">simulated</span>' : ''}</div><div class="x">${esc(e.text)}</div></div></li>`).join('');
      document.getElementById('activity-source').textContent = ({ event_log: 'live feed events', app: 'transactions made in the app', 'app+event_log': 'app transactions + live feed' })[d.activity.source] || 'latest recorded transactions'; }
  }

  function kpis(d) {
    d.kpis.forEach(k => { const card = document.querySelector(`[data-kpi="${k.key}"]`); if (!card) return;
      animateNumber(card.querySelector('.val'), k.value, k.fmt); card.querySelector('.sub').textContent = k.sub;
      card.className = card.className.replace(/\b(good|warn|bad)\b/g, '').trim() + (k.tone ? ' ' + k.tone : ''); });
  }

  const liveText = document.getElementById('live-text'), liveLabel = document.getElementById('live-label');
  async function refresh() {
    const q = new URLSearchParams(); if (cfg.start) q.set('start', cfg.start); if (cfg.end) q.set('end', cfg.end);
    try {
      const r = await fetch(cfg.api + (q.toString() ? '?' + q : ''), { headers: { Accept: 'application/json' }, credentials: 'same-origin' });
      if (r.status === 401) { location.reload(); return; }       // session ended: back to sign-in
      if (!r.ok) throw new Error(r.status);
      const d = await r.json(); const prev = data; data = d;
      kpis(d); tables(d, prev); chartsDraw(d);
      document.getElementById('period-label').textContent = nice(d.period.start) + ' to ' + nice(d.period.end);
      document.getElementById('latest-label').textContent = nice(d.period.latest_data_date);
      liveText.textContent = 'Live · updated ' + new Date().toLocaleTimeString('en-GB');
      const fc = document.getElementById('feed-chip');
      if (fc && d.feed) { fc.querySelector('.live').classList.toggle('on', d.feed.running);
        document.getElementById('feed-text').textContent = d.feed.running ? 'Live feed running' : (d.feed.started ? 'Live feed stopped' : 'Live feed not started'); }
    } catch (e) { liveText.textContent = 'Live · connection lost, retrying'; }
  }

  chartsDraw(data);
  let timer = setInterval(refresh, Number(cfg.refresh) * 1000);
  document.getElementById('live-toggle').addEventListener('change', e => {
    liveLabel.classList.toggle('on', e.target.checked);
    if (e.target.checked) { refresh(); timer = setInterval(refresh, Number(cfg.refresh) * 1000); }
    else { clearInterval(timer); liveText.textContent = 'Live updates paused'; }
  });
})();
