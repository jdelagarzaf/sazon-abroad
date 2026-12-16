(() => {
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  const notepad = document.querySelector('.shopping-notepad');
  if (notepad) {
    const workspace = notepad.closest('.shopping-workspace');
    const feedback = notepad.querySelector('[data-notepad-error]');
    const pending = new Set();
    let edits = Promise.resolve();
    notepad.classList.add('notepad--inline');

    function closeAmount(form, restoreFocus = false) {
      const details = form.closest('details');
      details.open = false;
      if (restoreFocus) details.querySelector('summary').focus({preventScroll: true});
    }

    notepad.addEventListener('toggle', event => {
      if (event.target.tagName !== 'DETAILS' || !event.target.open) return;
      const field = event.target.querySelector('[data-notepad-edit="amount"] [name="amount"]');
      if (!field) return;
      field.focus({preventScroll: true});
      field.select();
    }, true);

    notepad.addEventListener('keydown', event => {
      const form = event.target.closest('[data-notepad-edit="amount"]');
      if (event.key !== 'Escape' || !form || pending.has(form)) return;
      event.preventDefault();
      form.elements.amount.value = form.elements.amount.defaultValue;
      closeAmount(form, true);
    });

    notepad.addEventListener('focusout', event => {
      const form = event.target.closest('[data-notepad-edit="amount"]');
      if (!form || !form.closest('details').open || pending.has(form) || form.contains(event.relatedTarget)) return;
      if (form.elements.amount.value === form.elements.amount.defaultValue) closeAmount(form);
      else form.requestSubmit();
    });

    function setPantry(row, owned) {
      row.classList.toggle('is-owned', owned);
      row.querySelector('.shopping-ink-check').setAttribute('aria-pressed', String(owned));
    }

    function applyEdit(updated, row, form) {
      const freshRow = updated.querySelector(`[data-notepad-item="${CSS.escape(row.dataset.notepadItem)}"]`);
      if (form.dataset.notepadEdit === 'pantry') {
        const freshForm = freshRow.querySelector('[data-notepad-edit="pantry"]');
        setPantry(row, freshRow.classList.contains('is-owned'));
        form.elements.owned.value = freshForm.elements.owned.value;
      } else {
        const amount = freshRow.querySelector('[name="amount"]').value;
        form.elements.amount.defaultValue = amount;
        form.elements.amount.value = amount;
        row.querySelector('[data-notepad-amount]').textContent = freshRow.querySelector('[data-notepad-amount]').textContent;
        closeAmount(form, form.contains(document.activeElement));
      }

      workspace.dataset.cartRevision = updated.dataset.cartRevision;
      workspace.querySelectorAll('input[name="revision"]').forEach(field => { field.value = updated.dataset.cartRevision; });
      for (const selector of ['[data-pantry-count]', '[data-shopping-summary]', '.shopping-steps', '.cart-sidebar']) {
        const current = workspace.querySelector(selector);
        const fresh = updated.querySelector(selector);
        if (current && fresh && current.innerHTML !== fresh.innerHTML) current.replaceChildren(...fresh.childNodes);
      }
    }

    notepad.addEventListener('submit', event => {
      const form = event.target;
      const action = form.dataset.notepadEdit;
      if (!action) return;
      event.preventDefault();
      if (pending.has(form)) return;

      if (action === 'amount' && form.elements.amount.value === form.elements.amount.defaultValue) {
        closeAmount(form, form.contains(document.activeElement));
        return;
      }

      const row = form.closest('[data-notepad-item]');
      const wasOwned = row.classList.contains('is-owned');
      const data = new FormData(form);
      data.set('action', action);
      if (action === 'pantry') setPantry(row, data.get('owned') === '1');
      if (action === 'amount') form.elements.amount.readOnly = true;
      pending.add(form);
      form.setAttribute('aria-busy', 'true');

      // Cart revisions are shared across rows. Send each edit with the last acknowledged revision.
      edits = edits.then(async () => {
        feedback.hidden = true;
        let errorMessage = notepad.dataset.saveError;
        try {
          data.set('revision', workspace.dataset.cartRevision);
          const response = await fetch(form.getAttribute('action') || location.href, {
            method: 'POST', headers: {'X-Notepad-Edit': '1'}, body: data,
          });
          const updated = new DOMParser().parseFromString(await response.text(), 'text/html');
          const fresh = updated.querySelector('.shopping-workspace');
          if (!response.ok || !fresh) {
            errorMessage = updated.querySelector('[data-cart-error]')?.textContent || errorMessage;
            throw new Error(errorMessage);
          }
          applyEdit(fresh, row, form);
        } catch {
          if (action === 'pantry') setPantry(row, wasOwned);
          feedback.textContent = errorMessage;
          feedback.hidden = false;
        } finally {
          if (action === 'amount') form.elements.amount.readOnly = false;
          pending.delete(form);
          form.removeAttribute('aria-busy');
        }
      });
    });

    workspace.addEventListener('submit', event => {
      const form = event.target;
      if (!pending.size || form.dataset.notepadEdit) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      const button = event.submitter;
      edits.then(() => {
        if (!feedback.hidden) return;
        if (form.isConnected) form.requestSubmit(button || undefined);
        else if (button?.value === 'discover') {
          const search = workspace.querySelector('.shopping-printer-search button[value="discover"]');
          if (search) search.form.requestSubmit(search);
        }
      });
    }, true);
  }

  document.addEventListener('submit', event => {
    const form = event.target;
    const { paperAction } = form.dataset;
    if (!paperAction) return;
    if (form.dataset.paperState === 'pending') {
      event.preventDefault();
      return;
    }
    if (form.dataset.paperState === 'submit' || reduced.matches || typeof form.animate !== 'function') return;
    const targets = {
      tear: '.shopping-notepad',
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
