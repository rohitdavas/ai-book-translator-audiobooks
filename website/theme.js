// Day or night, for every page: as the system asks, until someone presses a switch (a button
// marked data-night), and then as they chose. theme.css holds both sets of colours.
{
  const KEY = 'books-theme', root = document.documentElement, system = matchMedia('(prefers-color-scheme: dark)');
  const kept = () => { try { return localStorage.getItem(KEY); } catch { return null; } };
  let chosen = kept();
  const night = () => chosen ? chosen === 'dark' : system.matches;
  const paint = () => {
    root.dataset.theme = night() ? 'dark' : 'light';
    const [sign, word, label] = night() ? ['☀︎', 'Day', 'Switch to day colours'] : ['☾', 'Night', 'Switch to night colours'];
    for (const button of document.querySelectorAll('[data-night]')) {
      button.innerHTML = `<span aria-hidden="true">${sign}</span><span class="word">${word}</span>`;
      button.title = label;
      button.setAttribute('aria-label', label);
    }
  };
  paint();  // Before anything is drawn, so that a night page never flashes white.
  addEventListener('DOMContentLoaded', paint);  // And again once the switches are there.
  system.addEventListener('change', paint);
  addEventListener('storage', () => { chosen = kept(); paint(); });  // Changed in another tab.
  addEventListener('click', e => {
    if (!e.target.closest?.('[data-night]')) return;
    chosen = night() ? 'light' : 'dark';
    try { localStorage.setItem(KEY, chosen); } catch { /* Chosen for this visit only. */ }
    paint();
  });
}
