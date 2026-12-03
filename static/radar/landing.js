// Hero carousel: the background photo and its caption card change together every 6 s.
// Pauses on hover/focus, and stays still for people who prefer reduced motion.
document.querySelectorAll('.hero-carousel').forEach((carousel) => {
  const slides = [...carousel.querySelectorAll('.carousel-slide')];
  const captions = [...carousel.querySelectorAll('.hero-caption')];
  const dots = [...carousel.querySelectorAll('.carousel-dot')];
  if (slides.length < 2) return;

  let current = 0;
  let timer;
  const show = (index) => {
    current = (index + slides.length) % slides.length;
    slides.forEach((slide, i) => slide.classList.toggle('is-active', i === current));
    captions.forEach((caption, i) => {
      caption.classList.toggle('is-active', i === current);
      caption.hidden = i !== current;
    });
    dots.forEach((dot, i) => {
      dot.classList.toggle('is-active', i === current);
      dot.setAttribute('aria-current', String(i === current));
    });
  };
  const stop = () => window.clearInterval(timer);
  const start = () => {
    stop();
    if (!window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
      timer = window.setInterval(() => show(current + 1), 6000);
    }
  };

  carousel.querySelector('.previous').addEventListener('click', () => { show(current - 1); start(); });
  carousel.querySelector('.next').addEventListener('click', () => { show(current + 1); start(); });
  dots.forEach((dot, i) => dot.addEventListener('click', () => { show(i); start(); }));
  carousel.addEventListener('mouseenter', stop);
  carousel.addEventListener('mouseleave', start);
  carousel.addEventListener('focusin', stop);
  carousel.addEventListener('focusout', (event) => {
    if (!carousel.contains(event.relatedTarget)) start();
  });
  document.addEventListener('visibilitychange', () => (document.hidden ? stop() : start()));
  start();
});

// Category chips stay on one line: chips that don't fit fold into "More", last first.
// Phones scroll the row sideways instead, so nothing folds there.
const categoryRow = document.querySelector('[data-category-row]');
const moreMenu = categoryRow && categoryRow.querySelector('.chip-more');
if (categoryRow && moreMenu) {
  const phoneQuery = window.matchMedia('(max-width: 760px)');
  const foldableChips = [...categoryRow.querySelectorAll(':scope > .chip[data-slug]')];
  const menuEntryFor = (chip) => moreMenu.querySelector(`.chip-menu-list a[data-slug="${chip.dataset.slug}"]`);
  const alwaysInMenu = moreMenu.querySelectorAll('.chip-menu-list a:not([data-slug])').length;

  const fitChips = () => {
    foldableChips.forEach((chip) => { chip.hidden = false; menuEntryFor(chip).hidden = true; });
    moreMenu.hidden = false;
    if (!phoneQuery.matches) {
      const firstLineTop = categoryRow.firstElementChild.offsetTop;
      const wraps = () => moreMenu.offsetTop > firstLineTop;
      for (let i = foldableChips.length - 1; i >= 0 && wraps(); i -= 1) {
        const chip = foldableChips[i];
        if (chip.classList.contains('selected')) continue; // keep the active filter visible
        chip.hidden = true;
        menuEntryFor(chip).hidden = false;
      }
    }
    const folded = foldableChips.filter((chip) => chip.hidden).length;
    moreMenu.hidden = folded + alwaysInMenu === 0;
  };

  let resizeFrame;
  window.addEventListener('resize', () => {
    cancelAnimationFrame(resizeFrame);
    resizeFrame = requestAnimationFrame(fitChips);
  });
  // Icons and web fonts change chip widths, so measure again once they are in.
  fitChips();
  window.addEventListener('DOMContentLoaded', () => requestAnimationFrame(fitChips));
  document.fonts?.ready.then(fitChips);

  // Close on outside click, the sheet's backdrop or close button, Escape, or picking a category.
  document.addEventListener('click', (event) => {
    if (!moreMenu.open) return;
    const onBackdrop = event.target === moreMenu;
    if (onBackdrop || !moreMenu.contains(event.target) || event.target.closest('.chip-menu-close')) moreMenu.open = false;
  });
  document.addEventListener('keydown', (event) => { if (event.key === 'Escape') moreMenu.open = false; });
}

// Card rows (e.g. Recommended for you) use the same card width as the All upcoming events grid.
// The grid is looked up each time because a category chip swaps it for a new one.
const homeMain = document.querySelector('.home-main');
if (homeMain) {
  const syncCardWidth = () => {
    const browseGrid = document.querySelector('#browse .event-grid');
    const columnWidth = browseGrid && parseFloat(getComputedStyle(browseGrid).gridTemplateColumns);
    if (columnWidth) homeMain.style.setProperty('--grid-card-width', `${columnWidth}px`);
  };
  new ResizeObserver(syncCardWidth).observe(homeMain);
  syncCardWidth();
}

// Delegated, so rows swapped in later (Recommended for you, after sharing a location) scroll too.
document.addEventListener('click', (event) => {
  const button = event.target.closest('[data-scroll]');
  if (!button) return;
  const row = button.closest('.section').querySelector('[data-row]');
  row.scrollBy({ left: Number(button.dataset.scroll) * row.clientWidth * 0.8, behavior: 'smooth' });
});

const mapElement = document.getElementById('map-preview');
if (mapElement && window.maplibregl && mapElement.dataset.maptilerKey) {
  const points = JSON.parse(document.getElementById('map-points').textContent);
  const userLocationScript = document.getElementById('user-location');
  const userLocation = userLocationScript ? JSON.parse(userLocationScript.textContent) : null;
  const center = (Array.isArray(userLocation) && userLocation)
    || JSON.parse(document.getElementById('map-center').textContent) || [40.102, -88.2272];
  // Same MapTiler style as the Explore Map.
  const map = new maplibregl.Map({
    container: mapElement,
    style: `https://api.maptiler.com/maps/streets-v2/style.json?key=${encodeURIComponent(mapElement.dataset.maptilerKey)}`,
    center: [center[1], center[0]],
    zoom: 14.5,
    scrollZoom: false,
    attributionControl: { compact: true },
  });
  new ResizeObserver(() => map.resize()).observe(mapElement);

  // Popularity heatmap, styled like the Explore Map's.
  const maxWeight = Math.max(1, ...points.map((point) => point.weight));
  map.on('load', () => {
    map.addSource('event-heat', {
      type: 'geojson',
      data: {
        type: 'FeatureCollection',
        features: points.map((point) => ({
          type: 'Feature',
          geometry: { type: 'Point', coordinates: [point.lng, point.lat] },
          properties: { weight: 0.4 + 0.6 * (point.weight / maxWeight) },
        })),
      },
    });
    map.addLayer({
      id: 'event-heat',
      type: 'heatmap',
      source: 'event-heat',
      paint: {
        'heatmap-weight': ['get', 'weight'],
        'heatmap-intensity': ['interpolate', ['linear'], ['zoom'], 10, 1.6, 16, 3],
        'heatmap-radius': ['interpolate', ['linear'], ['zoom'], 10, 30, 13, 55, 16, 90],
        'heatmap-opacity': 0.75,
        'heatmap-color': ['interpolate', ['linear'], ['heatmap-density'],
          0, 'rgba(255,253,249,0)', 0.08, 'rgba(150,190,230,0.5)', 0.3, 'rgba(244,210,110,0.72)',
          0.55, 'rgba(240,140,75,0.82)', 0.85, 'rgba(198,80,36,0.9)'],
      },
    });
  });

  const popupContent = (point) => {
    const popup = document.createElement('a');
    popup.className = 'map-popup';
    popup.href = `/events/${encodeURIComponent(point.slug)}/`;
    const title = document.createElement('b');
    title.textContent = point.title;
    const where = document.createElement('small');
    where.textContent = point.place;
    const when = document.createElement('small');
    when.textContent = new Date(point.start).toLocaleString([], { weekday: 'short', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });
    popup.append(title, where, when);
    return popup;
  };
  let busiest = null;
  points.forEach((point) => {
    const dot = document.createElement('div');
    dot.className = 'map-dot';
    const marker = new maplibregl.Marker({ element: dot })
      .setLngLat([point.lng, point.lat])
      .setPopup(new maplibregl.Popup({ offset: 10, closeButton: false }).setDOMContent(popupContent(point)))
      .addTo(map);
    if (!busiest || point.weight > busiest.point.weight) busiest = { point, marker };
  });
  // An "approximate location" circle (map-location.js) once the user shares their location
  // (landing-location.js), or if they shared it recently anywhere in Radar. It replaces the busiest-event popup.
  let approximate = null;
  const showUserLocation = ([lat, lng]) => {
    approximate?.remove();
    approximate = window.radarApproximateLocation(map, [lat, lng]);
    mapElement.setAttribute('aria-label', 'Heat map of upcoming campus events, with a shaded circle around your approximate location');
    // The "centered on campus" hint on the heading no longer applies.
    document.querySelector('[data-map-hint]')?.remove();
    document.getElementById('map-title')?.classList.remove('has-hint');
    map.easeTo({ center: [lng, lat] });
  };
  document.addEventListener('radar:location', (event) => showUserLocation(event.detail));
  if (Array.isArray(userLocation)) showUserLocation(userLocation);
  // Show the most popular event straight away, like a preview of what the full map offers.
  else if (busiest) map.once('load', () => busiest.marker.togglePopup());
}

// Category chips, Clear filters and the weekend card's category links swap only the results grid: the server sends just that
// section (?partial=browse) and the carousels, map and rail stay as they are. Grids fetched in the last minute
// are reused; saving an event clears them. The address changes too, so reloading or sharing shows the same
// category. Search results keep loading the whole page (their category links include the search).
{
  const homeMain = document.querySelector('.home-main');
  const searching = new URLSearchParams(location.search).has('q');
  if (homeMain && !searching) {
    const CACHE_MS = 60000;
    const cache = new Map();
    homeMain.addEventListener('submit', () => cache.clear(), true);
    let latestRequest = 0;

    const pageUrl = (slug) => (slug ? `/?category=${encodeURIComponent(slug)}` : '/');

    // Marks the chosen category in the chip row and the More menu, and keeps the top-bar search inside it.
    const showSelected = (slug) => {
      document.querySelectorAll('.category-row a[data-category]').forEach((link) => {
        link.classList.toggle('selected', link.dataset.category === slug);
      });
      const more = document.querySelector('.category-row .chip-more');
      const summary = more?.querySelector('summary');
      if (summary) {
        // Categories that only live in More (no data-slug) show their name on the More button when chosen.
        const onlyInMore = [...more.querySelectorAll('.chip-menu-list a[data-category]:not([data-slug])')]
          .find((link) => link.dataset.category === slug);
        summary.classList.toggle('selected', Boolean(onlyInMore));
        const label = [...summary.childNodes].find((node) => node.nodeType === Node.TEXT_NODE && node.textContent.trim());
        if (label) label.textContent = onlyInMore ? onlyInMore.textContent.trim() : 'More';
        more.open = false;
      }
      window.dispatchEvent(new Event('resize')); // fold the chips again so the chosen one stays visible
      const search = document.querySelector('form.search[role="search"]');
      if (search) {
        search.querySelectorAll('input[type="hidden"][name="category"]').forEach((input) => input.remove());
        if (slug) {
          const input = document.createElement('input');
          Object.assign(input, { type: 'hidden', name: 'category', value: slug });
          search.append(input);
        }
      }
    };

    const loadSection = async (slug) => {
      const url = new URL('/', location.origin);
      if (slug) url.searchParams.set('category', slug);
      url.searchParams.set('partial', 'browse');
      const hit = cache.get(url.href);
      if (hit && Date.now() - hit.at < CACHE_MS) return hit.html;
      const response = await fetch(url, { headers: { Accept: 'text/html' } });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const html = await response.text();
      cache.set(url.href, { at: Date.now(), html });
      return html;
    };

    document.addEventListener('click', async (event) => {
      const link = event.target.closest('a[data-category]');
      if (!link || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      // Clicking the chosen category again clears it.
      const slug = link.closest('.category-row') && link.classList.contains('selected') ? '' : link.dataset.category;
      const request = ++latestRequest;
      showSelected(slug);
      const current = document.getElementById('browse');
      current?.setAttribute('aria-busy', 'true');
      let html;
      try {
        html = await loadSection(slug);
      } catch {
        location.assign(link.href); // fall back to loading the page
        return;
      }
      if (request !== latestRequest) return; // a newer click replaced this one
      const template = document.createElement('template');
      template.innerHTML = html;
      const section = template.content.querySelector('#browse');
      if (!section) { location.assign(link.href); return; }
      // Without JavaScript a Save button returns to its "next" page, so point it at the page, not the section.
      section.querySelectorAll('input[name="next"]').forEach((input) => { input.value = pageUrl(slug); });
      // Moving the list makes the browser shift the page to follow what was on screen, so note where it was.
      const scrollTop = window.scrollY;
      document.getElementById('browse')?.remove();
      // Like the page itself: a chosen category's grid comes first, the full list comes after the carousels.
      if (slug) homeMain.prepend(section); else homeMain.append(section);
      window.lucide?.createIcons();
      history.replaceState(null, '', pageUrl(slug));
      // The page stays where it was, so you can pick another category right away. Two exceptions: Clear filters,
      // clicked further down a long list, goes back to the chips; the weekend card (below the list on phones)
      // shows the list when it isn't on screen.
      window.scrollTo({ top: scrollTop, behavior: 'instant' });
      const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
      const chips = document.querySelector('[data-category-row]');
      const top = section.getBoundingClientRect().top;
      if (current?.contains(link) && chips && chips.getBoundingClientRect().top < 0) {
        chips.scrollIntoView({ behavior: reduced ? 'auto' : 'smooth', block: 'start' });
      } else if (!current?.contains(link) && !link.closest('.category-row') && (top < 0 || top > window.innerHeight - 120)) {
        section.scrollIntoView({ behavior: reduced ? 'auto' : 'smooth', block: 'start' });
      }
    });
  }
}

// Clearing the top-bar search box (or its ×) on search results drops the search and keeps the chosen category.
{
  const params = new URLSearchParams(location.search);
  const input = document.querySelector('form.search[role="search"] input[name="q"]');
  if (input && params.get('q')) {
    input.addEventListener('input', () => {
      if (input.value.trim()) return;
      const category = params.get('category');
      location.assign(category ? `/?category=${encodeURIComponent(category)}` : '/');
    });
  }
}
