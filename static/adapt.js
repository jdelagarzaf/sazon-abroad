const form = document.getElementById('search-form');
const submit = document.getElementById('adapt-submit');
const progress = document.getElementById('adapt-progress');
const label = submit.textContent;
form.addEventListener('submit', event => {
  if (submit.getAttribute('aria-disabled') === 'true') {
    event.preventDefault();
    return;
  }
  if (event.submitter !== submit) return;
  submit.setAttribute('aria-disabled', 'true');
  submit.textContent = submit.dataset.waiting;
  progress.hidden = false;
  form.setAttribute('aria-busy', 'true');
});
window.addEventListener('pageshow', () => {
  submit.removeAttribute('aria-disabled');
  submit.textContent = label;
  progress.hidden = true;
  form.removeAttribute('aria-busy');
});
