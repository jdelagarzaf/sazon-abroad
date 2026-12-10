(() => {
  const results = document.querySelector('[data-discovery-results]');
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  const motionAllowed = () => !reduced.matches && typeof Element.prototype.animate === 'function';
  const cookbookIcon = document.querySelector('[data-cookbook-nav] svg');
  results?.addEventListener('submit', event => {
    const form = event.target;
    const button = event.submitter;
    if (button?.value !== 'save' || form.dataset.saveMotion === 'submit') return;
    if (form.dataset.saveMotion === 'pending') {
      event.preventDefault();
      return;
    }
    if (!motionAllowed() || !cookbookIcon) return;
    const photo = form.closest('.recipe-preview')?.querySelector('.recipe-card-photo');
    const target = cookbookIcon.getBoundingClientRect();
    if (!photo?.complete || !photo.naturalWidth || target.bottom <= 0 || target.top >= innerHeight) return;

    event.preventDefault();
    form.dataset.saveMotion = 'pending';
    const start = button.getBoundingClientRect();
    const flight = document.createElement('span');
    flight.className = 'recipe-save-flight';
    flight.setAttribute('aria-hidden', 'true');
    const image = new Image();
    image.alt = '';
    image.referrerPolicy = 'no-referrer';
    image.src = photo.currentSrc;
    flight.append(image);
    document.body.append(flight);
    flight.style.left = `${start.left}px`;
    flight.style.top = `${start.top}px`;
    const x = target.left - start.left;
    const y = target.top - start.top;
    const effect = flight.animate([
      { transform: 'translate(0, 0) rotate(-5deg)' },
      { transform: `translate(${x * .35}px, ${y * .35 - 30}px) rotate(7deg) scale(.8)`, offset: .44 },
      { transform: `translate(${x}px, ${y}px) rotate(-8deg) scale(.24)`, opacity: .16 },
    ], { duration: 315, easing: 'ease-in-out' });
    const submit = () => {
      flight.remove();
      form.dataset.saveMotion = 'submit';
      form.requestSubmit(button);
      delete form.dataset.saveMotion;
    };
    effect.finished.then(submit, submit);
  });

  const box = document.querySelector('[data-recipe-box]');
  if (!box) return;
  const rail = box.querySelector('.recipe-box-tabs');
  const tabs = [...rail.querySelectorAll('[data-box-tab]')];
  const cards = [...box.querySelectorAll('[data-box-card]')];
  const deck = box.querySelector('[data-box-cards]');
  const status = box.querySelector('[data-box-status]');
  let active = tabs.findIndex(tab => tab.hasAttribute('aria-current'));
  let outgoing;
  let departure;
  let gesture;
  let suppressClick = false;

  function showTab(tab) {
    const start = tab.offsetLeft;
    const end = start + tab.offsetWidth;
    if (start < rail.scrollLeft) rail.scrollLeft = start;
    else if (end > rail.scrollLeft + rail.clientWidth) rail.scrollLeft = end - rail.clientWidth;
  }

  function clearDeparture() {
    if (!outgoing) return;
    outgoing.hidden = true;
    outgoing.inert = false;
    outgoing.classList.remove('cuisine-postcard--leaving');
    departure.cancel();
    outgoing = null;
    departure = null;
  }

  function select(index, direction = Math.sign(index - active), shuffle = false) {
    if (index === active) return;
    clearDeparture();
    const previous = cards[active];
    if (previous.contains(document.activeElement)) tabs[index].focus({ preventScroll: true });
    tabs[active].removeAttribute('aria-current');
    active = index;
    const tab = tabs[active];
    const card = cards[active];
    tab.setAttribute('aria-current', 'true');
    card.hidden = false;
    showTab(tab);
    if (results) results.hidden = true;
    const url = new URL(tab.href);
    url.hash = '';
    history.replaceState(history.state, '', url);
    status.textContent = card.querySelector('h3').textContent;

    if (!motionAllowed()) {
      previous.hidden = true;
      return;
    }

    outgoing = previous;
    outgoing.inert = true;
    outgoing.classList.add('cuisine-postcard--leaving');
    departure = outgoing.animate([
      { transform: 'none', opacity: .8 },
      { transform: `translate3d(${-18 * direction}px, 26px, -20px) rotateZ(${-3 * direction}deg)`, opacity: 0 },
    ], { duration: 225, easing: 'ease-in', fill: 'forwards' });
    const animation = departure;
    animation.onfinish = () => {
      if (departure === animation) clearDeparture();
    };
    const arriving = [
      { transform: `translate3d(${22 * direction}px, 36px, -40px) rotateX(-11deg) rotateZ(${direction * 3}deg)`, opacity: .15 },
      { transform: `translate3d(${-4 * direction}px, -5px, 0) rotateZ(${-direction}deg)`, opacity: 1, offset: .78 },
      { transform: 'none', opacity: 1 },
    ];
    if (shuffle) {
      deck.animate([
        { transform: 'rotateZ(0deg)' },
        { transform: 'translateX(-11px) rotateZ(-2deg)' },
        { transform: 'translateX(10px) rotateZ(2deg)' },
        { transform: 'rotateZ(0deg)' },
      ], { duration: 350, easing: 'ease-in-out' });
    }
    card.animate(arriving, { duration: shuffle ? 520 : 375, easing: 'cubic-bezier(.15,.55,.3,1)' });
  }

  const relative = step => (active + step + tabs.length) % tabs.length;
  tabs.forEach((tab, index) => {
    tab.addEventListener('click', event => {
      if (event.button || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
      event.preventDefault();
      select(index);
    });
  });
  rail.addEventListener('keydown', event => {
    if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
    event.preventDefault();
    const step = event.key === 'ArrowLeft' ? -1 : 1;
    const index = event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length - 1 : relative(step);
    select(index);
    tabs[index].focus({ preventScroll: true });
  });
  box.querySelectorAll('[data-box-step]').forEach(button => {
    button.addEventListener('click', () => {
      const step = Number(button.dataset.boxStep);
      select(relative(step), step);
    });
  });
  box.querySelector('[data-box-shuffle]').addEventListener('click', () => {
    const step = 1 + Math.floor(Math.random() * (tabs.length - 1));
    select(relative(step), 1, true);
  });

  deck.addEventListener('pointerdown', event => {
    if (!event.isPrimary || event.button !== 0) return;
    gesture = { id: event.pointerId, x: event.clientX, y: event.clientY, horizontal: false };
  });
  deck.addEventListener('pointermove', event => {
    if (!gesture || gesture.id !== event.pointerId) return;
    if (event.pointerType === 'mouse' && !(event.buttons & 1)) {
      resetGesture();
      return;
    }
    const distance = event.clientX - gesture.x;
    if (!gesture.horizontal && Math.abs(distance) > 12 && Math.abs(distance) > 1.3 * Math.abs(event.clientY - gesture.y)) {
      gesture.horizontal = true;
      deck.setPointerCapture(event.pointerId);
    }
    if (gesture.horizontal && motionAllowed()) {
      deck.style.setProperty('--drag-distance', `${Math.max(-38, Math.min(38, distance / 3))}px`);
    }
  });
  function resetGesture() {
    gesture = null;
    deck.style.removeProperty('--drag-distance');
  }
  deck.addEventListener('pointerup', event => {
    if (!gesture || gesture.id !== event.pointerId) return;
    const distance = event.clientX - gesture.x;
    const dragged = gesture.horizontal;
    resetGesture();
    if (!dragged) return;
    suppressClick = true;
    setTimeout(() => { suppressClick = false; }, 0);
    if (Math.abs(distance) >= 45) {
      const step = distance < 0 ? 1 : -1;
      select(relative(step), step);
    }
  });
  deck.addEventListener('pointercancel', resetGesture);
  deck.addEventListener('click', event => {
    if (!suppressClick) return;
    event.preventDefault();
    event.stopPropagation();
  }, true);

  box.querySelector('.recipe-box-controls').hidden = false;
  showTab(tabs[active]);
})();
