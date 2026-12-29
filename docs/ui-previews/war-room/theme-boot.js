/* Apply theme before paint when placed in <head> — keeps day/night across page navigations */
(function () {
  try {
    var t = localStorage.getItem('pdd_preview_theme');
    if (t !== 'light' && t !== 'dark') t = 'dark';
    document.documentElement.classList.toggle('light', t === 'light');
    document.documentElement.classList.toggle('dark', t !== 'light');
  } catch (e) {}
})();
