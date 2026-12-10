(() => {
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  const steps = document.querySelector('.shopping-steps');
  if (steps && !steps.querySelector('[aria-current="page"]')) {
    const updateStep = () => {
      steps.querySelectorAll('a[href*="#"]').forEach(link => {
        const selected = link.hash === (location.hash === '#tiendas' ? '#tiendas' : '#preparar');
        if (selected) link.setAttribute('aria-current', 'location');
        else link.removeAttribute('aria-current');
      });
    };
    updateStep();
    window.addEventListener('hashchange', updateStep);
  }

  document.querySelectorAll('[data-paper-action]').forEach(form => {
    form.addEventListener('submit', event => {
      if (form.dataset.paperState === 'pending') {
        event.preventDefault();
        return;
      }
      if (form.dataset.paperState === 'submit' || reduced.matches || typeof form.animate !== 'function') return;
      const { paperAction } = form.dataset;
      const targets = {
        tear: '.shopping-notepad',
        check: '.notepad-item',
        undo: '.notepad-item',
        strike: '.notepad-item',
        retract: '[data-shopping-receipt]',
      };
      const target = paperAction === 'retract' ? document.querySelector(targets[paperAction]) : form.closest(targets[paperAction]);
      if (!target) return;
      const submitter = event.submitter;
      event.preventDefault();
      form.dataset.paperState = 'pending';
      target.classList.add(`paper-${paperAction}`);
      const states = {
        tear: [{transform: 'none'}, {transform: 'translateY(25px) rotate(2deg)', opacity: .3}],
        retract: [{clipPath: 'inset(0 -14px -14px)'}, {clipPath: 'inset(0 -14px 100%)', transform: 'translateY(-28px)'}],
        check: [{opacity: 1}, {opacity: .85}],
        undo: [{opacity: .7}, {opacity: 1}],
        strike: [{opacity: 1}, {opacity: .55}],
      };
      const animation = target.animate(states[paperAction], {duration: paperAction === 'tear' ? 270 : 185, easing: 'ease-out', fill: 'forwards'});
      const send = () => {
        form.dataset.paperState = 'submit';
        form.requestSubmit(submitter || undefined);
        delete form.dataset.paperState;
        const restore = event => {
          if (event.persisted) {
            animation.cancel();
            target.classList.remove(`paper-${paperAction}`);
          }
        };
        window.addEventListener('pageshow', restore, {once: true});
      };
      animation.finished.then(send, send);
    });
  });

  document.querySelectorAll('[data-purchase-check]').forEach(input => {
    const key = 'sazon-purchase:' + input.dataset.purchaseCheck;
    try { input.checked = localStorage.getItem(key) === '1'; } catch (_) { /* Private browsing may restrict storage. */ }
    const update = () => input.closest('li').classList.toggle('purchased', input.checked);
    update();
    input.addEventListener('change', () => {
      update();
      try {
        if (input.checked) localStorage.setItem(key, '1');
        else localStorage.removeItem(key);
      } catch (_) { /* Checking still works for this page. */ }
    });
  });
  const currency = new Intl.NumberFormat(document.documentElement.lang, {style: 'currency', currency: 'EUR'});
  document.querySelectorAll('[data-store-checklist]').forEach(store => {
    const items = [...store.querySelectorAll('[data-purchase-check]')];
    const count = store.querySelector('[data-store-collected]');
    const progress = store.querySelector('[data-store-progress]');
    const total = store.querySelector('[data-store-total]');
    const complete = store.querySelector('[data-store-complete]');
    const finishedTrip = store.querySelector('[data-trip-complete]');
    const tripKeys = [...store.querySelectorAll('[data-trip-key]')].map(entry => entry.dataset.tripKey);
    const update = () => {
      const collected = items.filter(input => input.checked);
      count.textContent = collected.length;
      progress.value = collected.length;
      if (total) total.textContent = currency.format(collected.reduce((sum, input) => sum + Number(input.dataset.packageCost), 0) / 100);
      let allDone = false;
      if (finishedTrip) {
        const checkedHere = new Set(collected.map(input => input.dataset.purchaseCheck));
        allDone = tripKeys.every(key => {
          if (checkedHere.has(key)) return true;
          try { return localStorage.getItem('sazon-purchase:' + key) === '1'; } catch (_) { return false; }
        });
        finishedTrip.hidden = !allDone;
      }
      if (complete) complete.hidden = allDone || collected.length !== items.length;
    };
    update();
    store.addEventListener('change', update);
  });
})();
