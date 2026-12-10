(() => {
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
    const update = () => {
      const collected = items.filter(input => input.checked);
      count.textContent = collected.length;
      progress.value = collected.length;
      if (total) total.textContent = currency.format(collected.reduce((sum, input) => sum + Number(input.dataset.packageCost), 0) / 100);
    };
    update();
    store.addEventListener('change', update);
  });
})();
