const form = document.getElementById('adapt-form');
const submit = document.getElementById('adapt-submit');
const progress = document.getElementById('adapt-progress');
const label = submit.textContent;
form.addEventListener('submit', () => {
  submit.disabled = true;
  submit.textContent = submit.dataset.waiting;
  progress.hidden = false;
  form.setAttribute('aria-busy', 'true');
});
window.addEventListener('pageshow', () => {
  submit.disabled = false;
  submit.textContent = label;
  progress.hidden = true;
  form.removeAttribute('aria-busy');
});
