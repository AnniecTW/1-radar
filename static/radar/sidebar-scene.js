// The sidebar scene's clicks: the radar sends a scan wave and the squirrel and cat hop as it reaches them;
// clicking an animal makes just that one hop. Purely decorative (templates/_sidebar.html).
(() => {
  const scene = document.querySelector('.rs');
  if (!scene) return;
  const radar = scene.querySelector('.rs-radar');
  const pulse = scene.querySelector('.rs-pulse');
  const squirrel = scene.querySelector('.rs-squirrel');
  const cat = scene.querySelector('.rs-cat');

  // Remove the classes, force a reflow, then add them back, so the CSS animation plays again on every click.
  const replay = (element, classes) => {
    element.classList.remove('hop', 'late', 'wave');
    void element.offsetWidth;
    element.classList.add(...classes);
  };

  radar.addEventListener('click', () => {
    replay(pulse, ['wave']);
    replay(squirrel, ['hop', 'late']);
    replay(cat, ['hop', 'late']);
  });
  squirrel.addEventListener('click', () => replay(squirrel, ['hop']));
  cat.addEventListener('click', () => replay(cat, ['hop']));
})();
