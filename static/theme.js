(() => {
  const buttons = document.querySelectorAll('[data-theme-toggle]');
  const root = document.documentElement;
  let theme = 'dark';
  try { theme = localStorage.getItem('pgt-theme') === 'light' ? 'light' : 'dark'; } catch {}
  const apply = () => {
    root.dataset.theme = theme;
    buttons.forEach((button) => {
      button.textContent = theme === 'dark' ? 'Light theme' : 'Dark theme';
      button.setAttribute('aria-label', `Switch to ${theme === 'dark' ? 'light' : 'dark'} theme`);
    });
  };
  apply();
  buttons.forEach((button) => {
    button.hidden = false;
    button.addEventListener('click', () => {
      theme = theme === 'dark' ? 'light' : 'dark';
      apply();
      try { localStorage.setItem('pgt-theme', theme); } catch {}
    });
  });
})();
