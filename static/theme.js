(() => {
  const button = document.querySelector('[data-theme-toggle]');
  const root = document.documentElement;
  let theme = 'dark';
  try { theme = localStorage.getItem('pgt-theme') === 'light' ? 'light' : 'dark'; } catch {}
  const apply = () => {
    root.dataset.theme = theme;
    button.textContent = theme === 'dark' ? 'Light theme' : 'Dark theme';
    button.setAttribute('aria-label', `Switch to ${theme === 'dark' ? 'light' : 'dark'} theme`);
  };
  if (!button) return;
  apply();
  button.hidden = false;
  button.addEventListener('click', () => {
    theme = theme === 'dark' ? 'light' : 'dark';
    apply();
    try { localStorage.setItem('pgt-theme', theme); } catch {}
  });
})();
