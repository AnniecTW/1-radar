// My Week preferences: the − and + buttons beside each weekly limit. Without JavaScript the number fields still work.
document.querySelectorAll('[data-stepper]').forEach((stepper) => {
  const input = stepper.querySelector('input');
  stepper.querySelectorAll('[data-step]').forEach((button) => {
    button.addEventListener('click', () => {
      const min = Number(input.min), max = Number(input.max);
      const current = Number(input.value) || min;
      input.value = Math.min(max, Math.max(min, current + Number(button.dataset.step)));
    });
  });
});

// My Week: Load more shows the next seven "More for you" cards.
document.querySelectorAll('[data-load-more]').forEach((button) => {
  button.addEventListener('click', () => {
    const hidden = [...document.querySelectorAll('[data-extra][hidden]')];
    hidden.slice(0, 7).forEach((card) => { card.hidden = false; });
    if (hidden.length <= 7) button.remove();
    hidden[0]?.querySelector('h3 a')?.focus();  // the first new card's title link
  });
});

// My Week: clicking an event on the calendar opens its details right away. Every event's details are already in
// the page, hidden; the address changes to ?event= so reloading or sharing it opens the same one. × or Esc closes
// it. Without JavaScript the links and × load the page instead.
{
  const blocks = [...document.querySelectorAll('.week-event[data-event]')];
  const popovers = new Map([...document.querySelectorAll('[data-popover]')].map((p) => [p.dataset.popover, p]));
  let openId = document.querySelector('[data-popover]:not([hidden])')?.dataset.popover || null;

  const show = (id) => {
    popovers.forEach((popover, key) => { popover.hidden = key !== id; });
    blocks.forEach((block) => {
      const picked = block.dataset.event === id;
      block.classList.toggle('is-selected', picked);
      if (picked) block.setAttribute('aria-current', 'true'); else block.removeAttribute('aria-current');
    });
    openId = id;
  };

  const close = () => {
    if (!openId) return;
    const block = blocks.find((b) => b.dataset.event === openId);
    const closeLink = popovers.get(openId).querySelector('[data-popover-close]');
    show(null);
    history.replaceState(null, '', closeLink.href);
    block?.focus();
  };

  blocks.forEach((block) => {
    block.addEventListener('click', (event) => {
      const popover = popovers.get(block.dataset.event);
      if (!popover || event.metaKey || event.ctrlKey || event.shiftKey || event.button !== 0) return;
      event.preventDefault();
      show(block.dataset.event);
      const url = new URL(block.href);
      url.hash = '';
      history.replaceState(null, '', url);
      popover.scrollIntoView({ block: 'nearest' });
      popover.focus({ preventScroll: true });
    });
  });
  popovers.forEach((popover) => {
    popover.querySelector('[data-popover-close]').addEventListener('click', (event) => {
      event.preventDefault();
      close();
    });
  });
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') close();
  });
}
