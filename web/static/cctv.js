// CCTV panel: one tile per camera slot. The server decodes each RTSP/HTTP camera with ffmpeg and
// re-serves it as MJPEG, so a plain <img> plays the feed. Admins set each camera's URL.

const CCTV_POLL_MS = 5000;
const CCTV_RESTART_AFTER_MS = 25000;  // a feed that isn't live this long after (re)connecting is retried

const CCTV_STATE_TEXT = {
  live: 'LIVE',
  connecting: 'CONNECTING',
  idle: 'CONNECTING',
  error: 'NO SIGNAL',
  not_configured: 'NOT SET',
};

const cctvTiles = {};  // camera_id -> { el, img, overlay, overlayText, pill, name, url, streamStartedAt }

function initCctv() {
  refreshCctv();
  setInterval(refreshCctv, CCTV_POLL_MS);
}

async function refreshCctv() {
  let cameras;
  try {
    const res = await apiFetch('/api/cctv/cameras');
    if (!res.ok) return;
    cameras = await res.json();
  } catch (err) {
    return;
  }
  const grid = document.getElementById('cctv-grid');
  if (!grid) return;
  if (!Object.keys(cctvTiles).length) grid.textContent = '';
  cameras.forEach(cam => updateCctvTile(grid, cam));
}

function buildCctvTile(grid, cam) {
  const el = document.createElement('div');
  el.className = 'cctv-tile';

  const screen = document.createElement('div');
  screen.className = 'cctv-screen';
  const img = document.createElement('img');
  img.className = 'cctv-feed';
  img.alt = `${cam.camera_id} live feed`;
  img.hidden = true;
  img.title = 'Click for full screen';
  img.addEventListener('click', () => screen.requestFullscreen?.());
  img.addEventListener('error', () => stopCctvStream(cam.camera_id));

  const overlay = document.createElement('div');
  overlay.className = 'cctv-overlay';
  overlay.innerHTML = '<svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M23 7l-7 5 7 5V7z"></path><rect x="1" y="5" width="15" height="14" rx="2"></rect></svg>';
  const overlayText = document.createElement('span');
  overlayText.className = 'cctv-nofeed';
  overlay.appendChild(overlayText);
  screen.append(img, overlay);

  const meta = document.createElement('div');
  meta.className = 'cctv-meta';
  const id = document.createElement('span');
  id.className = 'cctv-id';
  id.textContent = cam.camera_id;
  const name = document.createElement('span');
  name.className = 'cctv-name';
  name.textContent = cam.name;
  const pill = document.createElement('span');
  pill.className = 'cctv-status';
  meta.append(id, name, pill);

  if (hasRole('admin')) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'cctv-config-btn';
    btn.textContent = 'Set URL';
    btn.title = 'Set this camera\'s stream URL (rtsp://, http://)';
    btn.addEventListener('click', () => configureCctvCamera(cam.camera_id));
    meta.appendChild(btn);
  }

  el.append(screen, meta);
  grid.appendChild(el);
  return { el, img, overlay, overlayText, pill, name, url: '', streamStartedAt: 0 };
}

function updateCctvTile(grid, cam) {
  const tile = cctvTiles[cam.camera_id] || (cctvTiles[cam.camera_id] = buildCctvTile(grid, cam));
  tile.name.textContent = cam.name;
  tile.url = cam.url;

  const live = cam.state === 'live';
  tile.pill.textContent = CCTV_STATE_TEXT[cam.state] || cam.state.toUpperCase();
  tile.pill.className = `cctv-status state-${cam.state}`;
  tile.el.title = cam.configured ? `${cam.url}${cam.error ? `\n${cam.error}` : ''}` : '';

  if (!cam.configured) {
    stopCctvStream(cam.camera_id);
    tile.overlayText.textContent = hasRole('admin') ? 'No feed connected · Set URL' : 'No feed connected';
  } else if (!live) {
    tile.overlayText.textContent = cam.state === 'error' ? `No signal · retrying` : 'Connecting…';
  }
  tile.overlay.hidden = cam.configured && live;
  // A stream that hasn't produced a frame would show the browser's broken-image alt text over the overlay.
  tile.img.style.visibility = live ? 'visible' : 'hidden';

  if (cam.configured) {
    const stale = !live && Date.now() - tile.streamStartedAt > CCTV_RESTART_AFTER_MS;
    if (!tile.img.src || stale) startCctvStream(cam.camera_id);
  }
}

function startCctvStream(cameraId) {
  const tile = cctvTiles[cameraId];
  tile.streamStartedAt = Date.now();
  tile.img.hidden = false;
  tile.img.src = `/api/cctv/${encodeURIComponent(cameraId)}/stream?t=${Date.now()}`;
}

function stopCctvStream(cameraId) {
  const tile = cctvTiles[cameraId];
  if (!tile || !tile.img.getAttribute('src')) return;
  tile.img.removeAttribute('src');  // closes the HTTP stream
  tile.img.hidden = true;
}

async function configureCctvCamera(cameraId) {
  const tile = cctvTiles[cameraId];
  const url = window.prompt(
    `Stream URL for ${cameraId} (leave empty to disconnect).\n` +
    'Laptop via MediaMTX: rtsp://<laptop-ip>:8554/cam\n' +
    'IP camera: rtsp://user:pass@<camera-ip>:554/Streams/101',
    tile && tile.url && !tile.url.includes('***') ? tile.url : '');
  if (url === null) return;
  const res = await apiFetch(`/api/cctv/cameras/${encodeURIComponent(cameraId)}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ url: url.trim() }),
  });
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    if (res.status !== 403) showToast(data.detail || 'Could not save the camera URL.');
    return;
  }
  stopCctvStream(cameraId);
  refreshCctv();
}
