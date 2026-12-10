(() => {
  const book = document.querySelector('[data-cookbook]');
  const title = book.querySelector('#cookbook-title');
  const stage = book.querySelector('.cookbook-stage');
  const coverStack = book.querySelector('[data-cookbook-cover]');
  const cover = book.querySelector('[data-open-cover]');
  const closeCover = book.querySelector('[data-close-cover]');
  const index = book.querySelector('#cookbook-index');
  const spread = book.querySelector('.cookbook-spread');
  const leaves = [...spread.querySelectorAll('[data-cookbook-leaf]')];
  const endpaper = spread.querySelector('[data-cookbook-endpaper]');
  const pagination = book.querySelector('.cookbook-corners');
  const status = book.querySelector('[data-cookbook-status]');
  const previous = book.querySelector('[data-cookbook-prev]');
  const next = book.querySelector('[data-cookbook-next]');
  const wide = matchMedia('(min-width: 64rem)');
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  const url = new URL(location.href);
  const requested = Number(url.searchParams.get('page'));
  let selected = Number.isSafeInteger(requested) && requested > 0 ? Math.min(leaves.length, requested) - 1 : 0;
  let opened = url.searchParams.has('page');
  let busy = false;
  let autoOpen;
  let coverMotion = [];
  let pageTurn;

  const columns = () => wide.matches ? 2 : 1;
  const firstLeaf = () => selected - selected % columns();
  const animate = () => !reduced.matches && typeof cover.animate === 'function';

  function rememberPage() {
    if (opened) url.searchParams.set('page', selected + 1);
    else url.searchParams.delete('page');
    history.replaceState(history.state, '', url);
  }

  function showLeaves() {
    const first = firstLeaf();
    const last = Math.min(first + columns(), leaves.length);
    leaves.forEach((leaf, position) => {
      leaf.hidden = position < first || position >= last;
      leaf.classList.toggle('cookbook-leaf--opposite', position === first + 1);
    });
    endpaper.hidden = columns() === 1 || last - first === 2;
    pagination.hidden = book.dataset.bookState !== 'open' || leaves.length <= columns();
    previous.setAttribute('aria-disabled', first === 0);
    next.setAttribute('aria-disabled', last === leaves.length);
    if (opened && document.activeElement === previous && first === 0) next.focus({ preventScroll: true });
    if (opened && document.activeElement === next && last === leaves.length) previous.focus({ preventScroll: true });
    const format = first + 1 === last ? book.dataset.folioSingle : book.dataset.folioPair;
    status.textContent = format.replace('{first}', first + 1).replace('{last}', last).replace('{total}', leaves.length);
  }

  function showBook() {
    book.dataset.bookState = opened ? 'open' : 'closed';
    coverStack.hidden = opened;
    index.inert = !opened;
    closeCover.hidden = false;
    closeCover.disabled = !opened;
    showLeaves();
  }

  async function turnCover(open, automatic = false) {
    if (busy || open === opened) return;
    clearTimeout(autoOpen);
    const coverFocused = coverStack.contains(document.activeElement);
    busy = true;
    if (animate()) {
      const paired = wide.matches;
      const coverBack = paired ? copyLeaf(leaves[firstLeaf()]) : null;
      if (coverBack) {
        coverBack.classList.add('cookbook-cover-back');
        coverStack.append(coverBack);
      }
      coverStack.hidden = false;
      pagination.hidden = true;
      index.inert = true;
      book.dataset.bookState = 'moving-cover';
      const frames = (start, end) => (open ? [start, end] : [end, start]).map(transform => ({ transform }));
      const timing = { duration: 720, easing: 'cubic-bezier(.42, .04, .24, 1)', fill: 'both' };
      coverMotion = [coverStack.animate(frames('rotateY(0deg)', `rotateY(-${paired ? 180 : 90}deg)`), timing)];
      if (paired) coverMotion.push(stage.animate(frames('translateX(-25%)', 'translateX(0)'), timing));
      await Promise.all(coverMotion.map(effect => effect.finished));
      coverMotion.forEach(effect => effect.cancel());
      coverMotion = [];
      coverBack?.remove();
    }
    opened = open;
    showBook();
    rememberPage();
    if (!automatic || coverFocused) (open ? title : cover).focus({ preventScroll: true });
    busy = false;
  }

  function copyLeaf(original) {
    const copy = original.cloneNode(true);
    copy.hidden = false;
    copy.setAttribute('aria-hidden', 'true');
    copy.inert = true;
    copy.querySelectorAll('[id]').forEach(element => element.removeAttribute('id'));
    copy.querySelectorAll('img').forEach(image => { image.loading = 'eager'; });
    return copy;
  }

  function placeOver(element, original) {
    Object.assign(element.style, {
      left: `${original.offsetLeft}px`, top: `${original.offsetTop}px`,
      width: `${original.offsetWidth}px`, height: `${original.offsetHeight}px`,
    });
  }

  async function turnLeaf(direction) {
    if (busy || !opened) return;
    const size = columns();
    const first = firstLeaf();
    const destination = first + direction * size;
    if (destination < 0 || destination >= leaves.length) return;
    selected = destination;
    rememberPage();
    if (!animate()) {
      showLeaves();
      return;
    }

    busy = true;
    const forward = direction > 0;
    const paired = size === 2;
    const leaving = (paired && forward ? leaves[first + 1] : leaves[first]) || endpaper;
    const entering = leaves[paired && !forward ? destination + 1 : destination] || endpaper;
    const turn = document.createElement('div');
    turn.className = 'cookbook-turn';
    turn.inert = true;
    turn.setAttribute('aria-hidden', 'true');
    placeOver(turn, leaving);
    turn.style.transformOrigin = forward ? 'left center' : 'right center';
    const front = copyLeaf(leaving);
    front.classList.add('cookbook-turn-face');
    turn.append(front);

    let stationary;
    if (paired) {
      const back = copyLeaf(entering);
      back.classList.add('cookbook-turn-face', 'cookbook-turn-back');
      back.classList.toggle('cookbook-leaf--opposite', !forward && entering !== endpaper);
      turn.append(back);
      const still = (forward ? leaves[first] : leaves[first + 1]) || endpaper;
      stationary = copyLeaf(still);
      stationary.classList.add('cookbook-turn-still');
      placeOver(stationary, still);
      spread.append(stationary);
    }
    if (spread.contains(document.activeElement)) (forward ? next : previous).focus({ preventScroll: true });
    spread.inert = true;
    showLeaves();
    spread.append(turn);
    const angle = -(paired ? 180 : 93) * direction;
    pageTurn = turn.animate([{ transform: 'rotateY(0)' }, { transform: `rotateY(${angle}deg)` }], {
      duration: paired ? 580 : 390,
      easing: 'cubic-bezier(.45, .08, .3, 1)',
    });
    try {
      await pageTurn.finished;
    } finally {
      turn.remove();
      stationary?.remove();
      spread.inert = false;
      pageTurn = null;
      busy = false;
    }
  }

  cover.addEventListener('click', () => turnCover(true));
  closeCover.addEventListener('click', () => turnCover(false));
  previous.addEventListener('click', () => turnLeaf(-1));
  next.addEventListener('click', () => turnLeaf(1));
  book.addEventListener('keydown', event => {
    if (!opened || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
      event.preventDefault();
      turnLeaf(event.key === 'ArrowLeft' ? -1 : 1);
    }
  });
  book.addEventListener('submit', event => {
    const page = event.target.elements.namedItem('page');
    if (page) page.value = selected + 1;
  });
  wide.addEventListener('change', () => {
    coverMotion.forEach(effect => effect.finish());
    pageTurn?.finish();
    showLeaves();
  });
  reduced.addEventListener('change', () => {
    if (reduced.matches) {
      coverMotion.forEach(effect => effect.finish());
      pageTurn?.finish();
    }
  });
  showBook();
  if (opened) rememberPage();
  else autoOpen = setTimeout(() => turnCover(true, true), 3000);
})();
