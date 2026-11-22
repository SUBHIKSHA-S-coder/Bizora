// Phase 5 charts: cost trend (costing page) and reference price history (market page)
document.addEventListener('DOMContentLoaded', () => {
  if (typeof Chart === 'undefined') return;
  Chart.defaults.font.family = 'Inter, system-ui, sans-serif'; Chart.defaults.color = '#687589';
  const grid = '#eef1f5';
  const t = document.getElementById('trend-data');
  if (t && document.getElementById('chart-trend')) {
    const d = JSON.parse(t.textContent);
    new Chart(document.getElementById('chart-trend'), { type: 'bar', data: { labels: d.map(x => x.month), datasets: [
      { label: 'Material ₹/pkt', data: d.map(x => x.material), backgroundColor: '#1f7a6d', borderRadius: 3 },
      { label: 'Overhead ₹/pkt', data: d.map(x => x.overhead), backgroundColor: '#d9822b', borderRadius: 3 }] },
      options: { maintainAspectRatio: false, plugins: { legend: { position: 'bottom', labels: { boxWidth: 10 } },
        tooltip: { callbacks: { footer: items => 'Total ₹ ' + d[items[0].dataIndex].total.toFixed(2) } } },
        scales: { x: { stacked: true, grid: { display: false } }, y: { stacked: true, grid: { color: grid } } } } });
  }
  const h = document.getElementById('hist-data');
  if (h && document.getElementById('chart-hist')) {
    const d = JSON.parse(h.textContent);
    if (!d.length) return;
    new Chart(document.getElementById('chart-hist'), { type: 'line', data: { labels: d.map(x => x.price_date), datasets: [
      { label: 'Reference ₹ per unit (median of markets)', data: d.map(x => x.ref_rate_per_uom), borderColor: '#1d5fa8', backgroundColor: '#1d5fa8', tension: .25, pointRadius: 3 }] },
      options: { maintainAspectRatio: false, plugins: { legend: { display: false }, tooltip: { callbacks: { afterLabel: c => d[c.dataIndex].n_markets + ' markets · ' + d[c.dataIndex].source_commodity } } },
        scales: { y: { grid: { color: grid } }, x: { grid: { display: false } } } } });
  }
});
