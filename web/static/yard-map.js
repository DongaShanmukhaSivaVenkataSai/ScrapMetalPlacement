// Live yard schematic: bays, furnaces, inbound gate and the two overhead cranes.
// Coordinates are the real yard metres (0-100 x 0-100) from the placement engine.
// Each crane is drawn as a bridge spanning the yard between the runway rails,
// with a trolley (hook) that moves along it; CSS transitions animate the motion
// between simulation steps.

const SVG_NS = 'http://www.w3.org/2000/svg';
const RAIL_TOP = -4;
const RAIL_BOTTOM = 104;
const BAY_W = 9;
const BAY_H = 6.5;

let yardMapBuiltFor = null;

function svgEl(tag, attrs = {}, parent = null) {
  const el = document.createElementNS(SVG_NS, tag);
  Object.entries(attrs).forEach(([k, v]) => el.setAttribute(k, v));
  if (parent) parent.appendChild(el);
  return el;
}

function bayShortId(bayId) {
  return bayId.replace('BAY-', '');
}

function bayFillRatio(bay) {
  const batches = bay.slots.filter(s => s.batch).map(s => s.batch);
  const wt = batches.reduce((a, b) => a + b.weight_tons, 0) / bay.max_weight_tons;
  const vol = batches.reduce((a, b) => a + b.volume_m3, 0) / bay.max_volume_m3;
  const slots = batches.length / bay.max_slots;
  return Math.min(1, Math.max(wt, vol, slots));
}

function buildYardMap(svg) {
  svg.replaceChildren();

  // Yard floor and runway rails
  svgEl('rect', { x: 0, y: 0, width: 100, height: 100, rx: 1.5, class: 'ym-floor' }, svg);
  [RAIL_TOP, RAIL_BOTTOM].forEach(y => {
    svgEl('line', { x1: -2, y1: y, x2: 102, y2: y, class: 'ym-rail' }, svg);
  });
  const railLabel = svgEl('text', { x: 101, y: RAIL_TOP - 1.2, class: 'ym-label ym-label-muted', 'text-anchor': 'end' }, svg);
  railLabel.textContent = 'crane runway rails';
  svgEl('line', { x1: 0, y1: 50, x2: 100, y2: 50, class: 'ym-divider' }, svg);

  // Inbound gate
  const gate = svgEl('g', { class: 'ym-gate' }, svg);
  svgEl('rect', { x: -4, y: 46, width: 5, height: 8, rx: 0.8 }, gate);
  const gateText = svgEl('text', { x: -1.5, y: 58, class: 'ym-label', 'text-anchor': 'middle' }, gate);
  gateText.textContent = 'GATE';

  // Bays
  const bayLayer = svgEl('g', { id: 'ym-bays' }, svg);
  yardData.bays.forEach(bay => {
    const [cx, cy] = bay.coordinates;
    const g = svgEl('g', { class: 'ym-bay', 'data-bay': bay.bay_id }, bayLayer);
    svgEl('title', {}, g).textContent = bay.name;
    svgEl('rect', { x: cx - BAY_W / 2, y: cy - BAY_H / 2, width: BAY_W, height: BAY_H, rx: 0.8, class: 'ym-bay-box' }, g);
    svgEl('rect', { x: cx - BAY_W / 2, y: cy + BAY_H / 2 - 1.4, width: 0, height: 1.4, class: 'ym-bay-fill' }, g);
    const t = svgEl('text', { x: cx, y: cy + 0.9, class: 'ym-bay-label', 'text-anchor': 'middle' }, g);
    t.textContent = bayShortId(bay.bay_id);
  });

  // Furnaces
  const furnaceLayer = svgEl('g', { id: 'ym-furnaces' }, svg);
  yardData.furnaces.forEach(f => {
    const [cx, cy] = f.coordinates;
    const g = svgEl('g', { class: 'ym-furnace', 'data-furnace': f.furnace_id }, furnaceLayer);
    svgEl('title', {}, g).textContent = f.name;
    svgEl('circle', { cx, cy, r: 4.6, class: 'ym-furnace-ring' }, g);
    svgEl('circle', { cx, cy, r: 3.3, class: 'ym-furnace-core' }, g);
    const t = svgEl('text', { x: cx, y: cy + 1.1, class: 'ym-furnace-label', 'text-anchor': 'middle' }, g);
    t.textContent = f.furnace_id;
    // State label on the outside edge of the yard so it never covers a bay.
    const labelY = cy < 50 ? cy - 6.2 : cy + 8.4;
    const st = svgEl('text', { x: cx, y: labelY, class: 'ym-label ym-furnace-state', 'text-anchor': 'middle' }, g);
    st.textContent = 'IDLE';
  });

  // Lift paths (drawn under the cranes)
  svgEl('g', { id: 'ym-paths' }, svg);

  // Cranes
  const craneLayer = svgEl('g', { id: 'ym-cranes' }, svg);
  [['CRANE-1', 40, 25], ['CRANE-2', 40, 75]].forEach(([id, x, y], i) => {
    const cls = `ym-crane ym-crane-${i + 1}`;
    const bridge = svgEl('g', { class: `${cls} ym-bridge`, 'data-crane': id }, craneLayer);
    bridge.style.transform = `translate(${x}px, 0px)`;
    svgEl('line', { x1: 0, y1: RAIL_TOP, x2: 0, y2: RAIL_BOTTOM, class: 'ym-bridge-beam' }, bridge);
    svgEl('rect', { x: -2, y: RAIL_TOP - 1.2, width: 4, height: 2.4, rx: 0.5, class: 'ym-end-truck' }, bridge);
    svgEl('rect', { x: -2, y: RAIL_BOTTOM - 1.2, width: 4, height: 2.4, rx: 0.5, class: 'ym-end-truck' }, bridge);

    const trolley = svgEl('g', { class: `${cls} ym-trolley`, 'data-crane': id }, craneLayer);
    trolley.style.transform = `translate(${x}px, ${y}px)`;
    svgEl('rect', { x: -2.2, y: -2.2, width: 4.4, height: 4.4, rx: 0.8, class: 'ym-trolley-box' }, trolley);
    const lbl = svgEl('text', { x: 3.4, y: -2.6, class: 'ym-crane-label' }, trolley);
    lbl.textContent = id.replace('CRANE-', 'C');
  });

  yardMapBuiltFor = yardData.bays.map(b => b.bay_id).join(',');
}

function renderYardMap(status = null) {
  const svg = document.getElementById('yard-map');
  if (!svg || !yardData) return;
  if (yardMapBuiltFor !== yardData.bays.map(b => b.bay_id).join(',')) buildYardMap(svg);

  // Bay fill levels and draining state
  yardData.bays.forEach(bay => {
    const g = svg.querySelector(`[data-bay="${bay.bay_id}"]`);
    if (!g) return;
    const ratio = bayFillRatio(bay);
    g.querySelector('.ym-bay-fill').setAttribute('width', (BAY_W * ratio).toFixed(2));
    g.classList.toggle('draining', !!bay.is_draining);
    g.classList.toggle('blocked', !bay.is_aisle_accessible);
    g.querySelector('title').textContent =
      `${bay.name}: ${Math.round(ratio * 100)}% full${bay.is_draining ? ' (draining)' : ''}`;
  });

  if (!status) return;

  const clock = document.getElementById('yard-map-clock');
  if (clock) clock.textContent = `t = ${status.formatted_time || '00:00:00'}`;

  // Furnace phases
  const states = status.furnace_states || {};
  svg.querySelectorAll('.ym-furnace').forEach(g => {
    const st = states[g.dataset.furnace] || { status: 'IDLE' };
    g.dataset.phase = st.status;
    g.querySelector('.ym-furnace-state').textContent = st.heat_id ? `${st.status} ${st.heat_id.split('-')[1]}` : st.status;
  });

  // Cranes and their current lift
  const paths = svg.querySelector('#ym-paths');
  paths.replaceChildren();
  (status.cranes || []).forEach((c, i) => {
    const [x, y] = c.live_position || c.position;
    const bridge = svg.querySelector(`.ym-bridge[data-crane="${c.crane_id}"]`);
    const trolley = svg.querySelector(`.ym-trolley[data-crane="${c.crane_id}"]`);
    if (bridge) bridge.style.transform = `translate(${x}px, 0px)`;
    if (trolley) {
      trolley.style.transform = `translate(${x}px, ${y}px)`;
      trolley.dataset.phase = c.phase || c.status;
    }
    if (c.task && c.phase && c.phase !== 'IDLE') {
      const [px, py] = c.task.pickup;
      const [dx, dy] = c.task.deposit;
      svgEl('line', { x1: px, y1: py, x2: dx, y2: dy, class: `ym-path ym-path-${i + 1}` }, paths);
      svgEl('circle', { cx: dx, cy: dy, r: 1.3, class: `ym-path-end ym-path-${i + 1}` }, paths);
      const t = svgEl('title', {}, paths);
      t.textContent = `${c.crane_id}: ${c.task.label}`;
    }
  });
}

// -----------------------------------------------------------------------------
// Furnace heat board
// -----------------------------------------------------------------------------

const HEAT_ORDER = { CHARGING: 0, MELTING: 0, REFINING: 0, WAITING_FURNACE: 1, WAITING_FOR_SCRAP: 1, SCHEDULED: 2 };

function renderHeatBoard(status) {
  const board = document.getElementById('heat-board');
  const badge = document.getElementById('heat-board-badge');
  if (!board) return;
  const heats = status.heats || [];
  if (badge) {
    const tapped = heats.filter(h => (h.status || '').startsWith('TAPPED')).length;
    badge.textContent = `${heats.length} heats • ${tapped} tapped`;
  }
  if (!heats.length) {
    board.innerHTML = '<div class="empty-queue-msg">No heats scheduled in this run.</div>';
    return;
  }

  const sorted = [...heats].sort((a, b) =>
    (HEAT_ORDER[a.status] ?? 3) - (HEAT_ORDER[b.status] ?? 3) || (a.planned_start || 0) - (b.planned_start || 0));

  board.replaceChildren();
  sorted.slice(0, 14).forEach(h => {
    const row = document.createElement('div');
    row.className = 'heat-row';

    const id = document.createElement('span');
    id.className = 'heat-id';
    id.textContent = h.heat_id;

    const pill = document.createElement('span');
    pill.className = `heat-pill hs-${(h.status || '').toLowerCase()}`;
    pill.textContent = (h.status || '').replace(/_/g, ' ');

    const info = document.createElement('span');
    info.className = 'heat-info';
    const charged = Object.values(h.charged || {}).reduce((a, b) => a + b, 0);
    if (h.status === 'CHARGING') {
      info.textContent = `lift ${h.lifts_done}/${h.lifts_total} • ${charged.toFixed(0)}t in bucket`;
    } else if ((h.status || '').startsWith('TAPPED')) {
      const cu = h.chemistry && h.chemistry['S+P'] != null ? `S+P ${h.chemistry['S+P'].toFixed(3)}%` : '';
      info.textContent = `${(h.liquid_tons || 0).toFixed(1)}t liquid • ${h.spec_ok ? 'in spec' : 'OFF SPEC'} ${cu ? '• ' + cu : ''}`;
    } else if (h.message) {
      info.textContent = h.message;
    } else if (h.status === 'SCHEDULED') {
      info.textContent = `planned ${h.planned_start_str}`;
    } else {
      info.textContent = `${charged.toFixed(0)}t charged`;
    }
    info.title = info.textContent;

    row.append(id, pill, info);
    board.appendChild(row);
  });
}
