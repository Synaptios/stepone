export function initWorldGallery({ onPreview }) {
  const gallery = document.querySelector('#world-gallery');
  const track = document.querySelector('#world-list');
  const template = document.querySelector('#world-card-template');
  const previous = document.querySelector('#world-gallery-previous');
  const next = document.querySelector('#world-gallery-next');
  const current = document.querySelector('#world-gallery-current');
  const count = document.querySelector('#world-gallery-count');
  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');

  let worlds = [];
  let slides = [];
  let index = 0;
  let frame;
  let drag;
  let suppressClick = false;

  function updatePosition() {
    if (!track.clientWidth || !slides.length) return;
    const focusedIndex = nearestSlide();
    const stride = slides.length > 1 ? slideCenter(1) - slideCenter(0) : track.clientWidth;
    const midpoint = track.scrollLeft + track.clientWidth / 2;
    slides.forEach((slide, i) => {
      const offset = (slideCenter(i) - midpoint) / stride;
      slide.style.setProperty('--world-offset', Math.max(-2, Math.min(2, offset)));
      slide.dataset.active = String(i === focusedIndex);
      slide.querySelector('button').tabIndex = i === focusedIndex ? 0 : -1;
    });
    index = focusedIndex;
    const position = slides.length > 1 ? `${index + 1} of ${slides.length}` : '';
    if (current.textContent !== worlds[index].name) current.textContent = worlds[index].name;
    if (count.textContent !== position) count.textContent = position;
    previous.setAttribute('aria-disabled', String(index === 0));
    next.setAttribute('aria-disabled', String(index === slides.length - 1));
  }

  function slideCenter(i) {
    return slides[i].offsetLeft + slides[i].offsetWidth / 2;
  }

  function nearestSlide() {
    if (slides.length <= 1) return 0;
    const first = slideCenter(0);
    const stride = slideCenter(1) - first;
    const midpoint = track.scrollLeft + track.clientWidth / 2;
    return Math.max(0, Math.min(slides.length - 1, Math.round((midpoint - first) / stride)));
  }

  function goTo(i, { animate = false, focus = false } = {}) {
    if (!track.clientWidth || i < 0 || i >= slides.length) return;
    const smooth = animate && !reducedMotion.matches;
    const left = slideCenter(i) - track.clientWidth / 2;
    track.scrollTo({ left, behavior: smooth ? 'smooth' : 'instant' });
    if (!smooth) updatePosition();
    if (focus) slides[i].querySelector('button').focus({ preventScroll: true });
  }

  function setWorlds(catalog, initialId) {
    worlds = catalog;
    slides = worlds.map((world) => {
      const slide = template.content.firstElementChild.cloneNode(true);
      const poster = slide.querySelector('button');
      poster.dataset.worldId = world.id;
      poster.setAttribute('aria-label', `Preview ${world.name}`);
      poster.querySelector('.world-gallery-label').textContent = world.name;
      setWorldArtwork(poster, world);
      setWorldArtwork(slide.querySelector('.world-gallery-reflection'), world);
      poster.addEventListener('click', () => onPreview(world, poster));
      return slide;
    });
    index = Math.max(0, worlds.findIndex(({ id }) => id === initialId));
    track.replaceChildren(...slides);
    gallery.dataset.single = String(slides.length === 1);
    previous.hidden = next.hidden = slides.length <= 1;
    gallery.hidden = slides.length === 0;
    goTo(index);
  }

  function move(event, step) {
    const i = index + step;
    goTo(i, { animate: event.detail > 0 });
  }

  previous.addEventListener('click', (event) => move(event, -1));
  next.addEventListener('click', (event) => move(event, 1));
  gallery.addEventListener('keydown', (event) => {
    if (slides.length <= 1 || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    const destinations = { ArrowLeft: index - 1, ArrowRight: index + 1, Home: 0, End: slides.length - 1 };
    if (!Object.hasOwn(destinations, event.key)) return;
    event.preventDefault();
    goTo(destinations[event.key], { focus: true });
  });

  track.addEventListener('scroll', () => {
    if (frame) return;
    frame = requestAnimationFrame(() => {
      frame = undefined;
      updatePosition();
    });
  });
  new ResizeObserver(() => goTo(index)).observe(track);

  track.addEventListener('pointerdown', (event) => {
    if (!event.isPrimary || event.button !== 0) return;
    suppressClick = false;
    drag = {
      id: event.pointerId,
      x: event.clientX,
      y: event.clientY,
      left: track.scrollLeft,
      scrollWithPointer: event.pointerType === 'mouse' && slides.length > 1,
      scrolling: false,
    };
  });

  track.addEventListener('pointermove', (event) => {
    if (drag?.id !== event.pointerId) return;
    const dx = event.clientX - drag.x;
    const dy = event.clientY - drag.y;
    if (!suppressClick) {
      if (Math.max(Math.abs(dx), Math.abs(dy)) < 8) return;
      suppressClick = true;
      if (drag.scrollWithPointer && Math.abs(dx) >= Math.abs(dy)) {
        drag.scrolling = true;
        track.classList.add('is-dragging');
        track.setPointerCapture(event.pointerId);
      }
    }
    if (drag.scrolling) {
      event.preventDefault();
      track.scrollLeft = drag.left - dx;
    }
  });

  function finishDrag(event) {
    if (drag?.id !== event.pointerId) return;
    const { scrolling } = drag;
    drag = undefined;
    if (!scrolling) return;
    const target = nearestSlide();
    track.classList.remove('is-dragging');
    goTo(target, { animate: true });
  }

  track.addEventListener('pointerup', finishDrag);
  track.addEventListener('pointercancel', finishDrag);
  track.addEventListener('lostpointercapture', finishDrag);
  track.addEventListener('pointerleave', (event) => {
    if (!track.hasPointerCapture(event.pointerId)) finishDrag(event);
  });
  track.addEventListener('click', (event) => {
    if (!suppressClick || event.detail === 0) return;
    event.stopImmediatePropagation();
    suppressClick = false;
  }, true);

  return { setWorlds };
}

export function setWorldArtwork(container, world) {
  const image = container.querySelector('img');
  const fallback = image.previousElementSibling;
  fallback.textContent = world.name;
  const source = typeof world.image === 'string' && /^\/(?![\/\\])[^\\]+$/.test(world.image) ? world.image : null;
  if (source === image.getAttribute('src')) return;
  image.hidden = true;
  fallback.hidden = false;
  image.onload = () => {
    image.hidden = false;
    fallback.hidden = true;
  };
  image.onerror = () => {
    image.hidden = true;
    fallback.hidden = false;
  };
  if (source) image.src = source;
  else image.removeAttribute('src');
}
