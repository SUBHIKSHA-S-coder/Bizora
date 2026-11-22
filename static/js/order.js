// Mobile order entry: live totals, +/- steppers, and OFFLINE capture with automatic sync.
// When the phone has no network the order is kept in this browser (localStorage) with a unique client reference,
// and sent to /api/orders as soon as the network returns. The server ignores a reference it has already seen,
// so an order is never created twice even if the phone retries.
(function () {
  const KEY = 'bizora-offline-orders';
  const form = document.getElementById('order-form');
  const box = document.getElementById('offline-box');
  const csrf = (document.querySelector('meta[name=csrf-token]') || {}).content;
  const inr = n => Number(n).toLocaleString('en-IN', { maximumFractionDigits: 2 });
  const load = () => { try { return JSON.parse(localStorage.getItem(KEY) || '[]'); } catch (e) { return []; } };
  const save = q => { try { localStorage.setItem(KEY, JSON.stringify(q)); } catch (e) { /* storage full or blocked */ } };
  const uuid = () => (crypto.randomUUID ? crypto.randomUUID() : Date.now() + '-' + Math.random().toString(16).slice(2));

  function show(msg, kind) { if (!box) return; box.hidden = !msg; box.className = 'note mb-3 ' + (kind || ''); box.textContent = msg || ''; }
  function status() {
    const q = load();
    if (q.length) show(`${q.length} order(s) saved on this phone, waiting for the network. They will be sent automatically.`, 'warn');
  }

  if (form) {
    const lines = form.querySelectorAll('.oline');
    const calc = () => { let t = 0; lines.forEach(l => { const n = +l.querySelector('.qty').value || 0, u = l.querySelector('.unit').value;
      const pk = u === 'cartons' ? n * l.dataset.ppc : n, v = pk * l.dataset.rate; l.querySelector('.pk').textContent = inr(pk); l.querySelector('.ln').textContent = inr(v); t += v; });
      document.getElementById('order-total').textContent = inr(t); };
    form.addEventListener('input', calc); form.addEventListener('change', calc);
    form.querySelectorAll('.step').forEach(b => b.addEventListener('click', () => { const i = b.parentElement.querySelector('.qty');
      const u = b.parentElement.querySelector('.unit').value, step = u === 'cartons' ? 1 : 10; i.value = Math.max(0, (+i.value || 0) + (+b.dataset.d) * step); calc(); }));
    calc();

    form.addEventListener('submit', async e => {
      e.preventDefault();
      const payload = { customer_id: form.customer_id.value, channel: form.channel ? form.channel.value : 'Mobile App', client_ref: uuid(), lines: [],
                        customer_label: form.customer_id.selectedOptions[0] ? form.customer_id.selectedOptions[0].text : '' };
      lines.forEach(l => { const q = +l.querySelector('.qty').value || 0; if (q > 0) payload.lines.push({ product_id: l.querySelector('input[name=product_id]').value, qty: q, unit: l.querySelector('.unit').value }); });
      if (!payload.customer_id || !payload.lines.length) { show('Pick a customer and enter at least one quantity.', 'warn'); return; }
      const r = await send(payload);
      if (r.ok) { window.location = r.url; return; }
      if (r.offline) { const q = load(); const t = new Date(); payload.queued_at = `${t.getFullYear()}-${String(t.getMonth()+1).padStart(2,'0')}-${String(t.getDate()).padStart(2,'0')} ${String(t.getHours()).padStart(2,'0')}:${String(t.getMinutes()).padStart(2,'0')}`; q.push(payload); save(q); show(`No network - order for ${payload.customer_label} saved on this phone. It will be sent automatically when the network returns.`, 'warn');
        form.reset(); calc(); return; }
      show(r.error || 'The order could not be sent.', 'bad');
    });
  }

  async function send(p) {
    try {
      const res = await fetch((form && form.dataset.api) || '/api/orders', { method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf }, body: JSON.stringify(p) });
      if (res.status === 401) return { error: 'Your session ended - sign in again; saved orders will then be sent.', auth: true };
      const j = await res.json().catch(() => ({}));
      if (res.ok) return { ok: true, url: j.url, order_no: j.order_no };
      return { error: j.error || ('Error ' + res.status) };
    } catch (err) { return { offline: true }; }               // network failure: keep the order
  }

  async function flush() {
    const q = load(); if (!q.length || !navigator.onLine) { status(); return; }
    const left = [], sent = [];
    for (const p of q) {
      const r = await send(p);
      if (r.ok) sent.push(r.order_no); else if (r.offline || r.auth) left.push(p); else sent.push(`not sent (${r.error})`);
      if (r.auth) { show(r.error, 'warn'); }
    }
    save(left);
    if (sent.length) show(`Sent ${sent.length} order(s) saved while offline: ${sent.join(', ')}.` + (left.length ? ` ${left.length} still waiting.` : ''), 'good');
  }
  window.addEventListener('online', flush);
  document.addEventListener('DOMContentLoaded', flush); flush();
  if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(() => {});
})();
