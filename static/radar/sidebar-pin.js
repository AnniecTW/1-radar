// The sidebar's pin button: pinned keeps it open. The home page and the other pages each remember their own choice
// (data-sidebar-key on .shell); if storage is blocked the button still works for this page.
(() => {
  const shell = document.querySelector('.shell-collapsible');
  const button = document.querySelector('[data-sidebar-pin]');
  if (!shell || !button) return;
  const show = (pinned) => {
    shell.classList.toggle('sidebar-pinned', pinned);
    button.setAttribute('aria-pressed', String(pinned));
    const label = pinned ? 'Let the menu collapse' : 'Keep the menu open';
    button.setAttribute('aria-label', label);
    button.title = label;
  };
  show(shell.classList.contains('sidebar-pinned'));
  button.addEventListener('click', () => {
    const pinned = !shell.classList.contains('sidebar-pinned');
    show(pinned);
    try { localStorage.setItem(shell.dataset.sidebarKey, pinned ? '1' : '0'); } catch (error) { /* storage blocked */ }
  });
})();
