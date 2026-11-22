// Live feed page: poll the status every 5 s; reload the event list when a new event has arrived.
(() => {
  const box = document.getElementById('feed-status'); if (!box) return;
  let last = null;
  const set = (k, v) => { const el = box.querySelector(`[data-f="${k}"]`); if (el) el.textContent = v; };
  async function poll() {
    try {
      const r = await fetch(box.dataset.api, { credentials: 'same-origin' });
      if (r.status === 401) { location.reload(); return; }
      const s = await r.json();
      if (last !== null && s.last_event !== last && !location.search.includes('type=')) { location.reload(); return; }
      last = s.last_event;
      set('hour', s.last_hour); set('today', s.today);
      set('last', s.last_event ? `last event ${s.last_event} (${s.seconds_ago} s ago)` : 'no events yet');
      const st = box.querySelector('[data-f="status"]');
      if (st) st.innerHTML = `<span class="live ${s.running ? 'on' : ''}"><span class="pulse"></span></span> ${s.running ? 'Running' : (s.started ? 'Stopped' : 'Not started')}`;
    } catch (e) { /* keep trying */ }
  }
  poll(); setInterval(poll, 5000);
})();
