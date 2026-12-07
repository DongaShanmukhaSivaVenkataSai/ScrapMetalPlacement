// Sign-in and first-run admin setup for the Yard Operations dashboard.

let setupMode = false;

document.addEventListener('DOMContentLoaded', async () => {
  try {
    const res = await fetch('/api/auth/status');
    const status = await res.json();
    if (status.authenticated) {
      window.location.replace('/');
      return;
    }
    if (status.needs_setup) enterSetupMode();
  } catch (err) {
    showError('Cannot reach the server. Check that the dashboard is running.');
  }

  document.getElementById('auth-form').addEventListener('submit', onSubmit);
});

function enterSetupMode() {
  setupMode = true;
  document.getElementById('auth-title').textContent = 'Create administrator';
  document.getElementById('auth-subtitle').textContent =
    'No accounts exist yet. Create the first admin account for this plant.';
  document.getElementById('field-display-name').hidden = false;
  document.getElementById('field-confirm').hidden = false;
  document.getElementById('input-password').setAttribute('autocomplete', 'new-password');
  document.getElementById('input-password').setAttribute('placeholder', 'At least 8 characters');
  document.getElementById('auth-submit').textContent = 'Create admin & sign in';
  document.getElementById('auth-footnote').textContent =
    'Setup is only accepted from the server machine (http://localhost).';
}

async function onSubmit(e) {
  e.preventDefault();
  hideError();

  const username = document.getElementById('input-username').value.trim();
  const password = document.getElementById('input-password').value;
  if (!username || !password) {
    showError('Enter a username and password.');
    return;
  }

  let url = '/api/auth/login';
  let body = { username, password };

  if (setupMode) {
    if (password !== document.getElementById('input-confirm').value) {
      showError('Passwords do not match.');
      return;
    }
    url = '/api/auth/setup';
    body.display_name = document.getElementById('input-display-name').value.trim();
  }

  const submit = document.getElementById('auth-submit');
  submit.disabled = true;
  try {
    const res = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    if (res.ok) {
      window.location.replace('/');
      return;
    }
    const data = await res.json().catch(() => ({}));
    showError(formatDetail(data.detail) || 'Sign in failed.');
    if (res.status === 409) {
      // Someone else finished setup first: fall back to normal sign in.
      window.location.reload();
    }
  } catch (err) {
    showError('Network error. Please try again.');
  } finally {
    submit.disabled = false;
  }
}

function formatDetail(detail) {
  if (Array.isArray(detail)) return detail.map(d => d.msg).join('; ');
  return detail;
}

function showError(msg) {
  const el = document.getElementById('auth-error');
  el.textContent = msg;
  el.hidden = false;
}

function hideError() {
  document.getElementById('auth-error').hidden = true;
}
