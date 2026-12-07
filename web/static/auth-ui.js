// Authentication UI: session bootstrap, role-based control gating, user menu,
// change-password and admin user management dialogs.
// Loaded before app.js, which uses apiFetch(), hasRole() and initAuth().

let currentUser = null;

const ROLE_RANK = { viewer: 0, operator: 1, admin: 2 };

function hasRole(required) {
  return !!currentUser && ROLE_RANK[currentUser.role] >= ROLE_RANK[required];
}

// fetch() wrapper: sends the session cookie, bounces to /login when the session
// expires, and surfaces permission errors as a toast.
async function apiFetch(url, options = {}) {
  const res = await fetch(url, { credentials: 'same-origin', ...options });
  if (res.status === 401) {
    window.location.replace('/login');
    throw new Error('Session expired');
  }
  if (res.status === 403) {
    const data = await res.clone().json().catch(() => ({}));
    showToast(data.detail || 'You do not have permission for this action.');
  }
  return res;
}

async function initAuth() {
  try {
    const res = await apiFetch('/api/auth/me');
    if (!res.ok) return null;
    currentUser = await res.json();
  } catch (err) {
    return null;
  }
  renderUserChip();
  setupUserMenu();
  return currentUser;
}

function renderUserChip() {
  const name = currentUser.display_name || currentUser.username;
  document.getElementById('user-name').textContent = name;
  document.getElementById('user-avatar').textContent = name.charAt(0).toUpperCase();
  const badge = document.getElementById('user-role');
  badge.textContent = currentUser.role;
  badge.className = `role-badge role-${currentUser.role}`;
}

// Mirror the server's role checks in the UI so users don't hit dead buttons.
function applyRolePermissions() {
  const operatorControls = [
    'btn-commit-placement', 'toggle-manual-mode', 'toggle-gps-mode', 'btn-run-simulation',
    'btn-sim-start', 'btn-sim-step', 'btn-sim-autoplay', 'btn-sim-reset',
    'demand-f1', 'demand-f2', 'demand-f3', 'demand-f4',
    'sim-use-heats', 'sim-heat-hours', 'sim-scenario', 'sim-start-yard', 'sim-opening', 'sim-supply', 'sim-seed',
    'btn-sched-run',
  ];
  if (!hasRole('operator')) {
    operatorControls.forEach(id => {
      const el = document.getElementById(id);
      if (!el) return;
      el.disabled = true;
      el.title = 'Requires the operator role';
      el.closest('.mode-toggle-group')?.classList.add('is-disabled');
    });
  }

  if (!hasRole('admin')) {
    ['btn-clear-yard', 'btn-reset-yard'].forEach(id => {
      const el = document.getElementById(id);
      if (el) el.hidden = true;
    });
  }
  document.getElementById('menu-manage-users').hidden = !hasRole('admin');
}

// -----------------------------------------------------------------------------
// User menu
// -----------------------------------------------------------------------------

function setupUserMenu() {
  const chip = document.getElementById('btn-user-menu');
  const dropdown = document.getElementById('user-dropdown');

  const setOpen = (open) => {
    dropdown.hidden = !open;
    chip.setAttribute('aria-expanded', String(open));
  };

  chip.addEventListener('click', (e) => {
    e.stopPropagation();
    setOpen(dropdown.hidden);
  });
  document.addEventListener('click', () => setOpen(false));
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') setOpen(false); });

  document.getElementById('menu-sign-out').addEventListener('click', signOut);
  document.getElementById('menu-change-password').addEventListener('click', () => {
    setOpen(false);
    document.getElementById('form-change-password').reset();
    hideInlineError('change-password-error');
    document.getElementById('dialog-change-password').showModal();
  });
  document.getElementById('menu-manage-users').addEventListener('click', () => {
    setOpen(false);
    openUsersDialog();
  });

  document.querySelectorAll('[data-close-dialog]').forEach(btn => {
    btn.addEventListener('click', () => btn.closest('dialog').close());
  });

  document.getElementById('form-change-password').addEventListener('submit', submitChangePassword);
  document.getElementById('form-add-user').addEventListener('submit', submitAddUser);
}

async function signOut() {
  try {
    await fetch('/api/auth/logout', { method: 'POST', credentials: 'same-origin' });
  } finally {
    window.location.replace('/login');
  }
}

async function submitChangePassword(e) {
  e.preventDefault();
  hideInlineError('change-password-error');
  const res = await apiFetch('/api/auth/change-password', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      current_password: document.getElementById('input-current-password').value,
      new_password: document.getElementById('input-new-password').value,
    }),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    showInlineError('change-password-error', formatApiDetail(data.detail));
    return;
  }
  document.getElementById('dialog-change-password').close();
  showToast('Password updated.');
}

// -----------------------------------------------------------------------------
// Admin: user management
// -----------------------------------------------------------------------------

async function openUsersDialog() {
  hideInlineError('users-error');
  document.getElementById('form-add-user').reset();
  document.getElementById('dialog-users').showModal();
  await refreshUsersTable();
}

async function refreshUsersTable() {
  const res = await apiFetch('/api/users');
  if (!res.ok) return;
  const users = await res.json();
  const tbody = document.getElementById('users-table-body');
  tbody.replaceChildren();

  users.forEach(u => {
    const tr = document.createElement('tr');
    const isSelf = u.username === currentUser.username;

    const nameTd = document.createElement('td');
    const nameEl = document.createElement('span');
    nameEl.className = 'users-name';
    nameEl.textContent = u.display_name || u.username;
    const handleEl = document.createElement('span');
    handleEl.className = 'users-handle';
    handleEl.textContent = isSelf ? `@${u.username} (you)` : `@${u.username}`;
    nameTd.append(nameEl, handleEl);

    const roleTd = document.createElement('td');
    const select = document.createElement('select');
    ['viewer', 'operator', 'admin'].forEach(r => {
      const opt = document.createElement('option');
      opt.value = r;
      opt.textContent = r.charAt(0).toUpperCase() + r.slice(1);
      opt.selected = r === u.role;
      select.appendChild(opt);
    });
    select.disabled = isSelf;
    select.addEventListener('change', () => updateUser(u.username, { role: select.value }));
    roleTd.appendChild(select);

    const createdTd = document.createElement('td');
    createdTd.className = 'users-created';
    createdTd.textContent = new Date(u.created_at).toLocaleDateString();

    const actionsTd = document.createElement('td');
    actionsTd.className = 'users-actions';
    if (!isSelf) {
      const resetBtn = document.createElement('button');
      resetBtn.className = 'btn btn-secondary btn-xs';
      resetBtn.textContent = 'Reset password';
      resetBtn.addEventListener('click', () => {
        const pw = window.prompt(`New password for @${u.username} (min 8 characters):`);
        if (pw) updateUser(u.username, { password: pw }, 'Password reset. The user has been signed out.');
      });

      const delBtn = document.createElement('button');
      delBtn.className = 'btn btn-secondary btn-xs danger';
      delBtn.textContent = 'Remove';
      delBtn.addEventListener('click', () => deleteUser(u.username));
      actionsTd.append(resetBtn, delBtn);
    }

    tr.append(nameTd, roleTd, createdTd, actionsTd);
    tbody.appendChild(tr);
  });
}

async function submitAddUser(e) {
  e.preventDefault();
  hideInlineError('users-error');
  const res = await apiFetch('/api/users', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      username: document.getElementById('new-user-username').value.trim(),
      password: document.getElementById('new-user-password').value,
      role: document.getElementById('new-user-role').value,
    }),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    showInlineError('users-error', formatApiDetail(data.detail));
    return;
  }
  document.getElementById('form-add-user').reset();
  showToast(`User @${data.username} added as ${data.role}.`);
  refreshUsersTable();
}

async function updateUser(username, changes, successMsg = 'User updated.') {
  hideInlineError('users-error');
  const res = await apiFetch(`/api/users/${encodeURIComponent(username)}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(changes),
  });
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    showInlineError('users-error', formatApiDetail(data.detail));
  } else {
    showToast(successMsg);
  }
  refreshUsersTable();
}

async function deleteUser(username) {
  if (!window.confirm(`Remove @${username}? They will be signed out immediately.`)) return;
  hideInlineError('users-error');
  const res = await apiFetch(`/api/users/${encodeURIComponent(username)}`, { method: 'DELETE' });
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    showInlineError('users-error', formatApiDetail(data.detail));
  } else {
    showToast(`User @${username} removed.`);
  }
  refreshUsersTable();
}

// -----------------------------------------------------------------------------
// Helpers
// -----------------------------------------------------------------------------

function formatApiDetail(detail) {
  if (Array.isArray(detail)) return detail.map(d => d.msg).join('; ');
  return detail || 'Request failed.';
}

function showInlineError(id, msg) {
  const el = document.getElementById(id);
  el.textContent = msg;
  el.hidden = false;
}

function hideInlineError(id) {
  document.getElementById(id).hidden = true;
}
