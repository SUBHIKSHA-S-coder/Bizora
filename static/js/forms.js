// Live totals on order / purchase forms (kept out of the HTML because of the Content-Security-Policy)
document.addEventListener('DOMContentLoaded', () => {
  const inr = v => Number(v || 0).toLocaleString('en-IN', { maximumFractionDigits: 2 });
  // sales order: cartons x packets/carton x rate
  const orderRows = document.querySelectorAll('tr[data-ppc]');
  const orderTotal = () => {
    let t = 0, c = 0;
    orderRows.forEach(r => { const n = +r.querySelector('input').value || 0, v = n * r.dataset.ppc * r.dataset.rate;
      r.querySelector('.pk').textContent = inr(n * r.dataset.ppc); r.querySelector('.ln').textContent = inr(v); t += v; c += n; });
    const el = document.getElementById('order-total'); if (el) el.textContent = inr(t);
    const ec = document.getElementById('order-cartons'); if (ec) ec.textContent = c;
  };
  orderRows.forEach(r => r.querySelector('input').addEventListener('input', orderTotal)); if (orderRows.length) orderTotal();
  // purchase order: qty x rate + GST
  const poRows = document.querySelectorAll('tr[data-gst]');
  const poTotal = () => {
    let t = 0, g = 0;
    poRows.forEach(r => { const q = +r.querySelector('[name=qty]').value || 0, rate = +r.querySelector('[name=rate]').value || 0, v = q * rate;
      r.querySelector('.ln').textContent = v ? inr(v) : ''; t += v; g += v * r.dataset.gst / 100; });
    const s = id => document.getElementById(id); if (s('po-taxable')) { s('po-taxable').textContent = inr(t); s('po-gst').textContent = inr(g); s('po-total').textContent = inr(Math.round(t + g)); }
  };
  poRows.forEach(r => r.querySelectorAll('input').forEach(i => i.addEventListener('input', poTotal))); if (poRows.length) poTotal();
  // material issue: highlight rows issued above the BOM standard
  document.querySelectorAll('tr[data-std]').forEach(r => { const i = r.querySelector('input'); if (!i) return;
    const f = () => { const v = +i.value, s = +r.dataset.std; r.classList.toggle('over', v > s + 1e-9);
      const d = r.querySelector('.var'); if (d) { const x = +(v - s).toFixed(3); d.textContent = !i.value ? '' : x === 0 ? '0' : (x > 0 ? '+' : '') + x; } };
    i.addEventListener('input', f); f(); });
  // completion: show wastage as you type
  const out = document.getElementById('actual_output');
  if (out) { const f = () => { const w = +out.dataset.expected - (+out.value || 0); document.getElementById('waste-preview').textContent = w >= 0 ? w + ' packets wasted (' + (100 * (+out.value || 0) / +out.dataset.expected).toFixed(2) + '% yield)' : 'More than BOM output'; };
    out.addEventListener('input', f); f(); }
  // print button
  document.querySelectorAll('.js-print').forEach(b => b.addEventListener('click', () => window.print()));
});
