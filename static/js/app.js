// Shared behaviour (no inline scripts: the Content-Security-Policy forbids them)
document.addEventListener('DOMContentLoaded', () => {
  // login page: demo account buttons fill the form
  document.querySelectorAll('.js-demo').forEach(b => b.addEventListener('click', () => {
    document.getElementById('u').value = b.dataset.user;
    document.getElementById('p').value = b.dataset.pass;
    document.getElementById('p').focus();
  }));
  // forms that need a confirmation
  document.querySelectorAll('form[data-confirm]').forEach(f => f.addEventListener('submit', e => {
    if (!confirm(f.dataset.confirm)) e.preventDefault();
  }));
});
