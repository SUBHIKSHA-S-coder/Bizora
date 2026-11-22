// Forecast screen: draw the charts passed from the server as JSON.
document.addEventListener('DOMContentLoaded', () => {
  const el = document.getElementById('fc-charts');
  if (!el || !window.BizChart) return;
  const charts = JSON.parse(el.textContent);
  document.querySelectorAll('.js-chart').forEach(h => window.BizChart.render(h, charts[h.dataset.chart]));
});
