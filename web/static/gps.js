// GPS crane tracking: per-crane "Simulated / GPS" switch under the yard map, live GPS positions
// (accuracy ring + trail) drawn on the yard map, and the admin setup dialog (device URL, calibration).
// Loaded after yard-map.js; uses its svgEl() and RAIL_TOP/RAIL_BOTTOM.

const GPS_POLL_FAST_MS = 1000;   // while any crane is on GPS
const GPS_POLL_SLOW_MS = 4000;

const GPS_STATE_TEXT = {
  off: 'SIMULATED',
  waiting: 'WAITING FOR FIX',
  uncalibrated: 'NOT CALIBRATED',
  stale: 'SIGNAL LOST',
};

let gpsTimer = null;
let gpsLatest = [];
const gpsItems = {};  // crane_id -> { pill, simBtn, gpsBtn }

function initGps() {
  const setupBtn = document.getElementById('btn-gps-setup');
  if (setupBtn && hasRole('admin')) {
    setupBtn.hidden = false;
    setupBtn.addEventListener('click', openGpsSetup);
    document.getElementById('form-gps').addEventListener('submit', saveGpsCalibration);
    document.getElementById('btn-gps-token').addEventListener('click', newGpsToken);
    document.getElementById('btn-gps-copy').addEventListener('click', copyGpsUrl);
  }
  const modeToggle = document.getElementById('toggle-gps-mode');
  if (modeToggle) modeToggle.addEventListener('change', () => setGpsMode(modeToggle.checked));
  refreshGps();
}

// Header "GPS Mode": switches every crane between simulated motion (normal mode) and GPS.
async function setGpsMode(on) {
  const ids = gpsLatest.length ? gpsLatest.map(c => c.crane_id) : ['CRANE-1', 'CRANE-2'];
  await Promise.all(ids.map(id => apiFetch(`/api/gps/cranes/${encodeURIComponent(id)}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ enabled: on }),
  })));
  showToast(on ? 'GPS mode on: cranes follow their GPS devices.' : 'Normal mode: cranes move as simulated.');
  refreshGps();
}

function syncGpsModeToggle(cranes) {
  const toggle = document.getElementById('toggle-gps-mode');
  if (!toggle || !cranes.length) return;
  const on = cranes.filter(c => c.enabled).length;
  toggle.checked = on === cranes.length;
  toggle.indeterminate = on > 0 && on < cranes.length;  // some cranes on GPS, some simulated
}

async function refreshGps() {
  clearTimeout(gpsTimer);
  try {
    const res = await apiFetch('/api/gps/status');
    if (res.ok) {
      gpsLatest = (await res.json()).cranes;
      renderGpsBar(gpsLatest);
      syncGpsModeToggle(gpsLatest);
      drawGpsOnMap(gpsLatest);
    }
  } catch (err) {
    // keep polling; a restart of the server is common during demos
  }
  const fast = gpsLatest.some(c => c.enabled);
  gpsTimer = setTimeout(refreshGps, fast ? GPS_POLL_FAST_MS : GPS_POLL_SLOW_MS);
}

function gpsStateText(c) {
  if (c.state !== 'live') return GPS_STATE_TEXT[c.state] || c.state.toUpperCase();
  const acc = c.accuracy_m != null ? ` ±${Math.round(c.accuracy_m)} m` : '';
  return `GPS LIVE${acc}`;
}

function renderGpsBar(cranes) {
  const box = document.getElementById('gps-cranes');
  if (!box) return;
  cranes.forEach((c, i) => {
    let item = gpsItems[c.crane_id];
    if (!item) {
      const el = document.createElement('div');
      el.className = 'gps-crane';
      const name = document.createElement('span');
      name.className = `gps-crane-name gps-c${i + 1}`;
      name.textContent = c.crane_id;
      const seg = document.createElement('div');
      seg.className = 'gps-seg';
      const simBtn = document.createElement('button');
      simBtn.type = 'button';
      simBtn.textContent = 'Simulated';
      const gpsBtn = document.createElement('button');
      gpsBtn.type = 'button';
      gpsBtn.textContent = 'GPS';
      [simBtn, gpsBtn].forEach((b, on) => {
        b.addEventListener('click', () => setCraneGps(c.crane_id, !!on));
        if (!hasRole('operator')) {
          b.disabled = true;
          b.title = 'Requires the operator role';
        }
      });
      seg.append(simBtn, gpsBtn);
      const pill = document.createElement('span');
      pill.className = 'gps-pill';
      el.append(name, seg, pill);
      box.appendChild(el);
      item = gpsItems[c.crane_id] = { pill, simBtn, gpsBtn };
    }
    item.simBtn.classList.toggle('active', !c.enabled);
    item.gpsBtn.classList.toggle('active', c.enabled);
    item.pill.textContent = gpsStateText(c);
    item.pill.className = `gps-pill gps-${c.state}`;
    item.pill.title = c.position
      ? `Yard (${c.position[0].toFixed(1)} m, ${c.position[1].toFixed(1)} m)` +
        `${c.inside_yard ? '' : ' (outside the yard)'} • last fix ${c.age_s}s ago` +
        `${c.speed_mps != null ? ` • ${c.speed_mps.toFixed(1)} m/s` : ''}`
      : (c.age_s != null ? `Last fix ${c.age_s}s ago` : 'No fix received yet');
  });
}

async function setCraneGps(craneId, enabled) {
  const res = await apiFetch(`/api/gps/cranes/${encodeURIComponent(craneId)}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ enabled }),
  });
  if (res.ok) refreshGps();
}

const clampYard = v => Math.max(-5, Math.min(105, v));

function drawGpsOnMap(cranes) {
  const svg = document.getElementById('yard-map');
  if (!svg) return;
  if (!svg.querySelector('.ym-bridge') && typeof renderYardMap === 'function') renderYardMap();
  const craneLayer = svg.querySelector('#ym-cranes');
  if (!craneLayer) return;
  let layer = svg.querySelector('#ym-gps');
  if (!layer) {
    layer = svgEl('g', { id: 'ym-gps' });
    svg.insertBefore(layer, craneLayer);
  }
  layer.querySelectorAll('.ym-gps-trail').forEach(el => el.remove());

  cranes.forEach((c, i) => {
    const bridge = svg.querySelector(`.ym-bridge[data-crane="${c.crane_id}"]`);
    const trolley = svg.querySelector(`.ym-trolley[data-crane="${c.crane_id}"]`);
    if (!bridge || !trolley) return;
    bridge.classList.toggle('gps-lost', c.enabled && c.state !== 'live');
    trolley.classList.toggle('gps-lost', c.enabled && c.state !== 'live');
    // Accuracy ring: a persistent group that glides with the trolley's own transition.
    let ring = layer.querySelector(`.ym-gps-ring[data-crane="${c.crane_id}"]`);
    if (!ring) {
      ring = svgEl('g', { class: 'ym-gps-ring', 'data-crane': c.crane_id }, layer);
      svgEl('circle', { cx: 0, cy: 0, r: 1.5, class: `ym-gps-acc ym-gps-acc-${i + 1}` }, ring);
    }
    const live = c.enabled && c.state === 'live';
    ring.style.display = live && c.accuracy_m != null ? '' : 'none';
    if (!live) return;

    const [x, y] = [clampYard(c.position[0]), clampYard(c.position[1])];
    if (c.trail.length > 1) {
      svgEl('polyline', {
        points: c.trail.map(([px, py]) => `${clampYard(px)},${clampYard(py)}`).join(' '),
        class: `ym-gps-trail ym-path-${i + 1}`,
      }, layer);
    }
    if (c.accuracy_m != null) {
      ring.firstChild.setAttribute('r', Math.max(1.5, Math.min(30, c.accuracy_m)));
      ring.style.transform = `translate(${x}px, ${y}px)`;
    }
    bridge.style.transform = `translate(${x}px, 0px)`;
    trolley.style.transform = `translate(${x}px, ${y}px)`;
    trolley.dataset.phase = 'GPS';
  });
}

// -----------------------------------------------------------------------------
// Admin setup dialog
// -----------------------------------------------------------------------------

function deviceUrl(cfg) {
  const local = ['localhost', '127.0.0.1', '[::1]'].includes(window.location.hostname);
  const host = local && cfg.lan_ips.length
    ? `${cfg.lan_ips[0]}${window.location.port ? ':' + window.location.port : ''}`
    : window.location.host;
  return `http://${host}${cfg.ingest_path}`;
}

async function openGpsSetup() {
  const res = await apiFetch('/api/gps/config');
  if (!res.ok) return;
  const cfg = await res.json();
  document.getElementById('gps-url').textContent = deviceUrl(cfg);
  document.getElementById('gps-url-hint').textContent =
    'The phone must be on the same Wi-Fi or hotspot as this server. Keep this URL private: it lets a device move a crane.';
  document.getElementById('gps-rotation').value = cfg.calibration.rotation_deg;
  document.getElementById('gps-scale').value = cfg.calibration.scale;
  hideInlineError('gps-error');

  const box = document.getElementById('gps-calibrate-buttons');
  box.replaceChildren();
  cfg.crane_ids.forEach(id => {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'btn btn-secondary';
    b.textContent = `${id} is at the yard centre`;
    b.addEventListener('click', () => calibrateGps(id));
    box.appendChild(b);
  });
  document.getElementById('dialog-gps').showModal();
}

async function calibrateGps(craneId) {
  const res = await apiFetch('/api/gps/calibrate', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ crane_id: craneId, yard_x: 50, yard_y: 50 }),
  });
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    showInlineError('gps-error', data.detail || 'Calibration failed.');
    return;
  }
  hideInlineError('gps-error');
  showToast(`Calibrated: ${craneId}'s position is now the yard centre.`);
  refreshGps();
}

async function saveGpsCalibration(e) {
  e.preventDefault();
  const res = await apiFetch('/api/gps/calibration', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      rotation_deg: parseFloat(document.getElementById('gps-rotation').value),
      scale: parseFloat(document.getElementById('gps-scale').value),
    }),
  });
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    showInlineError('gps-error', typeof data.detail === 'string' ? data.detail : 'Check the bearing and scale values.');
    return;
  }
  document.getElementById('dialog-gps').close();
  refreshGps();
}

async function newGpsToken() {
  if (!window.confirm('Create a new device URL? Phones using the old URL will stop updating until you change it in the app.')) return;
  const res = await apiFetch('/api/gps/token', { method: 'POST' });
  if (res.ok) openGpsSetup();
}

function copyGpsUrl() {
  const code = document.getElementById('gps-url');
  const text = code.textContent;
  const done = () => showToast('Device URL copied.');
  if (navigator.clipboard && window.isSecureContext) {
    navigator.clipboard.writeText(text).then(done);
    return;
  }
  const range = document.createRange();  // plain-http fallback: select it for Ctrl+C
  range.selectNodeContents(code);
  const sel = window.getSelection();
  sel.removeAllRanges();
  sel.addRange(range);
  showToast('URL selected: press Ctrl+C to copy.');
}
