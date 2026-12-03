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

// My Week: Esc closes the selected event's popover, like its × link.
{
  const close = document.querySelector('[data-popover-close]');
  if (close) {
    document.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') window.location.assign(close.href);
    });
  }
}
