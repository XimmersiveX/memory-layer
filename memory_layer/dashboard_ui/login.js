// The sign-in page: takes the token from the link's fragment (never sent anywhere by the browser) or from
// the field, posts it once to /ui/login, and goes to /ui when the cookie is set.

const form = document.getElementById('form');
const field = document.getElementById('token');
const help = document.getElementById('help');
const wait = document.getElementById('wait');
const button = document.getElementById('submit');
const helpText = help.textContent;

function showError(message) {
  help.textContent = message;
  help.classList.add('is-error');
  help.setAttribute('role', 'alert');
  field.setAttribute('aria-invalid', 'true');
}

function clearError() {
  if (!help.classList.contains('is-error')) return;
  help.classList.remove('is-error');
  help.removeAttribute('role');
  field.removeAttribute('aria-invalid');
  help.textContent = helpText;
}

async function signIn(token) {
  let res;
  try {
    res = await fetch('/ui/login', {
      method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ token }),
    });
  } catch {
    throw new Error('The memory service did not answer. Is it running?');
  }
  if (res.ok) return;
  let message = `Sign-in failed (${res.status}).`;
  try { message = sentence((await res.json()).error) || message; } catch { /* keep the default */ }
  throw new Error(message);
}

function sentence(text) {
  if (!text) return '';
  const t = String(text).trim();
  return t.charAt(0).toUpperCase() + t.slice(1) + (/[.!?]$/.test(t) ? '' : '.');
}

form.addEventListener('submit', async (event) => {
  event.preventDefault();
  const token = field.value.trim();
  if (!token) { showError('Paste the service token first.'); field.focus(); return; }
  button.disabled = true;
  button.setAttribute('aria-busy', 'true');
  try {
    await signIn(token);
    location.replace('/ui');
  } catch (err) {
    showError(err.message);
    field.focus();
    field.select();
  } finally {
    button.disabled = false;
    button.removeAttribute('aria-busy');
  }
});
field.addEventListener('input', clearError);

const fromLink = decodeURIComponent(location.hash.replace(/^#/, '')).trim();
if (fromLink) {
  // Take the token out of the address at once, so it is not left in the history.
  history.replaceState(null, '', location.pathname);
  form.hidden = true;
  wait.hidden = false;
  signIn(fromLink).then(() => location.replace('/ui'), (err) => {
    wait.hidden = true;
    form.hidden = false;
    showError(`${err.message} The link’s token was not accepted; paste it here instead.`);
    field.focus();
  });
} else {
  field.focus();
}
