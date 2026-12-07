// Problem 3: furnace heat schedule, recipes & chemistry (Gantt timeline + heat detail).

const FURNACE_IDS = ['F1', 'F2', 'F3', 'F4'];
let currentSchedule = null;
let selectedHeatId = null;

document.addEventListener('DOMContentLoaded', () => {
  const form = document.getElementById('schedule-form');
  if (!form) return;
  form.addEventListener('submit', (e) => {
    e.preventDefault();
    generateSchedule();
  });
  document.getElementById('btn-sched-run').addEventListener('click', runScheduleInSimulation);
  loadPlannerDefaults();
});

async function loadPlannerDefaults() {
  // Start the margin field at the plant's configured planning margin (furnace_specs.PLAN_SAFETY_MARGIN).
  try {
    const res = await apiFetch('/api/furnace-specs');
    if (!res.ok) return;
    const specs = await res.json();
    const input = document.getElementById('sched-margin');
    if (input && typeof specs.plan_safety_margin === 'number') {
      input.value = +(specs.plan_safety_margin * 100).toFixed(2);
    }
  } catch (e) {
    console.error('Could not load planner defaults:', e);
  }
}

function getPlannerSettings() {
  // Planner mode and safety margin (entered in %, sent as a fraction; blank = server default).
  const mode = document.getElementById('sched-mode')?.value || 'greedy';
  const pct = parseFloat(document.getElementById('sched-margin')?.value);
  const margin = Number.isFinite(pct) ? Math.min(20, Math.max(0, pct)) / 100 : null;
  return { recipe_mode: mode, safety_margin: margin };
}

function getScheduleHeatsPerDay() {
  const out = {};
  FURNACE_IDS.forEach(fid => {
    const v = parseInt(document.getElementById(`sched-${fid}`)?.value, 10);
    if (v >= 1 && v <= 16) out[fid] = v;
  });
  return out;
}

async function generateSchedule() {
  const horizon = parseFloat(document.getElementById('sched-horizon').value);
  const res = await apiFetch('/api/schedule', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ horizon_hours: horizon, heats_per_day: getScheduleHeatsPerDay(), ...getPlannerSettings() }),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    showToast(`Schedule error: ${formatApiDetail(data.detail)}`);
    return;
  }
  currentSchedule = data;
  const first = data.heats.find(h => h.status !== 'NO_VALID_RECIPE');
  selectedHeatId = first ? first.heat_id : null;
  renderSchedule();
}

function runScheduleInSimulation() {
  const toggle = document.getElementById('sim-use-heats');
  const hours = document.getElementById('sim-heat-hours');
  const horizon = document.getElementById('sched-horizon').value;
  if (toggle) toggle.checked = true;
  if (hours) {
    if (![...hours.options].some(o => o.value === horizon)) {
      hours.add(new Option(`${horizon} h`, horizon));
    }
    hours.value = horizon;
  }
  document.getElementById('simulation-panel')?.scrollIntoView({ behavior: 'smooth' });
  startSimulation(true);
}

function fmtClock(startIso, minutes) {
  const d = new Date(new Date(startIso).getTime() + minutes * 60000);
  return d.toISOString().slice(11, 16);
}

function renderSchedule() {
  const plan = currentSchedule;
  if (!plan) return;
  renderScheduleKpis(plan);
  renderGantt(plan);
  renderShortfalls(plan);
  renderHeatDetail();

  const notes = document.getElementById('schedule-notes');
  notes.replaceChildren();
  const planner = `Planner: ${plan.recipe_mode === 'day_optimal' ? 'whole day (one optimisation for all furnaces)' : 'heat by heat'}` +
    ` • aiming ${(plan.safety_margin * 100).toFixed(1).replace(/\.0$/, '')}% inside every chemistry limit.`;
  [['info', planner], ...plan.warnings.map(w => ['warn', w]), ...plan.assumptions.map(a => ['info', a])].forEach(([kind, text]) => {
    const li = document.createElement('li');
    li.className = `note-${kind}`;
    li.textContent = text;
    notes.appendChild(li);
  });
}

function kpi(label, value, sub = '', tone = '') {
  const el = document.createElement('div');
  el.className = `schedule-kpi ${tone}`;
  const l = document.createElement('span');
  l.className = 'chip-label';
  l.textContent = label;
  const v = document.createElement('span');
  v.className = 'kpi-val';
  v.textContent = value;
  el.append(l, v);
  if (sub) {
    const s = document.createElement('span');
    s.className = 'kpi-sub';
    s.textContent = sub;
    el.appendChild(s);
  }
  return el;
}

function renderScheduleKpis(plan) {
  const box = document.getElementById('schedule-kpis');
  const heats = plan.heats;
  const ready = heats.filter(h => h.status === 'READY').length;
  const liquid = plan.furnaces.reduce((a, f) => a + f.liquid_tons, 0);
  const scrap = plan.furnaces.reduce((a, f) => a + f.scrap_tons, 0);
  const cost = plan.furnaces.reduce((a, f) => a + f.scrap_cost, 0);
  const shortTons = plan.shortfalls.reduce((a, s) => a + s.tons, 0);
  const util = Object.entries(plan.crane_utilization).map(([c, u]) => `${c.replace('CRANE-', 'C')} ${u}%`).join(' • ');
  box.replaceChildren(
    kpi('Heats planned', `${heats.length}`, `${ready} ready from yard stock`),
    kpi('Liquid steel', `${liquid.toFixed(0)} t`, `from ${scrap.toFixed(0)} t charged`),
    kpi('Charge cost', `₹${Math.round(cost).toLocaleString('en-IN')}`, liquid ? `₹${(cost / liquid).toFixed(0)} per liquid t` : ''),
    kpi('Scrap to source', `${shortTons.toFixed(0)} t`, plan.shortfalls.length ? `first needed ${plan.shortfalls[0].needed_by}` : 'yard covers the plan',
      shortTons > 0 ? 'tone-warn' : 'tone-ok'),
    kpi('Crane utilization', util || '—', 'charging lifts only'),
  );
}

function renderGantt(plan) {
  const gantt = document.getElementById('schedule-gantt');
  gantt.replaceChildren();
  const spanMin = Math.max(plan.horizon_hours * 60, ...plan.heats.map(h => h.tap_end_min));
  const pct = (m) => `${(100 * m / spanMin).toFixed(3)}%`;

  // Time axis
  const axis = document.createElement('div');
  axis.className = 'gantt-row gantt-axis';
  const axisLabel = document.createElement('div');
  axisLabel.className = 'gantt-label';
  axis.appendChild(axisLabel);
  const axisTrack = document.createElement('div');
  axisTrack.className = 'gantt-track';
  const step = plan.horizon_hours <= 12 ? 60 : 120;
  for (let m = 0; m <= spanMin; m += step) {
    const tick = document.createElement('span');
    tick.className = 'gantt-tick';
    tick.style.left = pct(m);
    tick.textContent = fmtClock(plan.start_iso, m);
    axisTrack.appendChild(tick);
  }
  const horizonMark = document.createElement('span');
  horizonMark.className = 'gantt-horizon';
  horizonMark.style.left = pct(plan.horizon_hours * 60);
  axisTrack.appendChild(horizonMark);
  axis.appendChild(axisTrack);
  gantt.appendChild(axis);

  const summaries = Object.fromEntries(plan.furnaces.map(f => [f.furnace_id, f]));
  FURNACE_IDS.filter(fid => summaries[fid]).forEach(fid => {
    const row = document.createElement('div');
    row.className = 'gantt-row';
    const label = document.createElement('div');
    label.className = 'gantt-label';
    const name = document.createElement('strong');
    name.textContent = fid;
    const sub = document.createElement('span');
    sub.textContent = `${summaries[fid].planned_heats}/${summaries[fid].target_heats} heats • ${summaries[fid].steel_grade}`;
    sub.title = sub.textContent;
    label.append(name, sub);
    row.appendChild(label);

    const track = document.createElement('div');
    track.className = 'gantt-track';
    plan.heats.filter(h => h.furnace_id === fid && h.phases.length).forEach(h => {
      const block = document.createElement('button');
      block.type = 'button';
      block.className = `gantt-heat${h.status === 'SHORTFALL' ? ' short' : ''}${h.heat_id === selectedHeatId ? ' selected' : ''}`;
      block.style.left = pct(h.charge_start_min);
      block.style.width = pct(h.tap_end_min - h.charge_start_min);
      block.title = `${h.heat_id} • ${h.charge_start_time}–${h.tap_time} • ${h.status}`;
      const total = h.tap_end_min - h.charge_start_min;
      h.phases.forEach(p => {
        const seg = document.createElement('span');
        seg.className = `gantt-seg ph-${p.name}`;
        seg.style.width = `${(100 * (p.end_min - p.start_min) / total).toFixed(2)}%`;
        block.appendChild(seg);
      });
      const tag = document.createElement('span');
      tag.className = 'gantt-tag';
      tag.textContent = `H${h.sequence}`;
      block.appendChild(tag);
      block.addEventListener('click', () => {
        selectedHeatId = h.heat_id;
        gantt.querySelectorAll('.gantt-heat.selected').forEach(b => b.classList.remove('selected'));
        block.classList.add('selected');
        renderHeatDetail();
      });
      track.appendChild(block);
    });
    row.appendChild(track);
    gantt.appendChild(row);
  });
}

function renderShortfalls(plan) {
  const box = document.getElementById('schedule-shortfalls');
  if (!plan.shortfalls.length) {
    box.innerHTML = '<span class="muted-note ok">Yard stock covers every planned heat.</span>';
    return;
  }
  const table = document.createElement('table');
  table.className = 'mini-table';
  table.innerHTML = '<thead><tr><th>Grade</th><th>Tonnes</th><th>Needed by</th><th>Heats</th></tr></thead>';
  table.classList.add('nowrap-table');
  const tbody = document.createElement('tbody');
  plan.shortfalls.forEach(s => {
    const tr = document.createElement('tr');
    tr.title = `Heats: ${s.heats.join(', ')}`;
    [s.grade, `${s.tons.toFixed(0)} t`, s.needed_by, `${s.heats.length}`]
      .forEach(v => {
        const td = document.createElement('td');
        td.textContent = v;
        tr.appendChild(td);
      });
    tbody.appendChild(tr);
  });
  table.appendChild(tbody);
  box.replaceChildren(table);
}

function specBar(check) {
  const row = document.createElement('div');
  row.className = `spec-row ${check.ok ? 'ok' : 'bad'}`;
  const el = document.createElement('span');
  el.className = 'spec-el';
  el.textContent = check.element;

  const track = document.createElement('span');
  track.className = 'spec-track';
  const scale = Math.max(check.max ?? 0, (check.min ?? 0) * 1.25, check.value * 1.15, 0.0001);
  if (check.min != null || check.max != null) {
    const zone = document.createElement('span');
    zone.className = 'spec-zone';
    const lo = check.min ?? 0;
    const hi = check.max ?? scale;
    zone.style.left = `${(100 * lo / scale).toFixed(1)}%`;
    zone.style.width = `${(100 * (hi - lo) / scale).toFixed(1)}%`;
    track.appendChild(zone);
  }
  const marker = document.createElement('span');
  marker.className = 'spec-marker';
  marker.style.left = `${Math.min(100, 100 * check.value / scale).toFixed(1)}%`;
  track.appendChild(marker);

  const val = document.createElement('span');
  val.className = 'spec-val';
  const range = [check.min != null ? `≥${check.min}` : '', check.max != null ? `≤${check.max}` : ''].filter(Boolean).join(' ');
  val.textContent = `${check.value.toFixed(check.value < 1 ? 3 : 2)}%  (${range})`;
  row.append(el, track, val);
  return row;
}

function renderHeatDetail() {
  const box = document.getElementById('heat-detail');
  const heat = currentSchedule?.heats.find(h => h.heat_id === selectedHeatId);
  if (!heat) {
    box.innerHTML = '<div class="empty-queue-msg">Click a heat on the timeline to see its recipe, chemistry and crane lifts.</div>';
    return;
  }
  const r = heat.recipe;
  box.replaceChildren();

  const header = document.createElement('div');
  header.className = 'queue-card-header';
  header.innerHTML = `
    <div class="queue-title-group">
      <span class="queue-title"></span>
      <span class="heat-pill hs-${heat.status.toLowerCase()}"></span>
    </div>
    <span class="queue-sub"></span>`;
  header.querySelector('.queue-title').textContent = `${heat.heat_id} • ${heat.furnace_name}`;
  header.querySelector('.heat-pill').textContent = heat.status;
  header.querySelector('.queue-sub').textContent =
    `${heat.steel_grade} • charge ${heat.charge_start_time} → tap ${heat.tap_time}` +
    (heat.delay_min > 1 ? ` • ${heat.delay_min.toFixed(0)} min after nominal slot` : '');
  box.appendChild(header);

  const grid = document.createElement('div');
  grid.className = 'heat-detail-grid';

  // Recipe
  const recipeCol = document.createElement('div');
  recipeCol.innerHTML = '<div class="pending-subcard-title">Charge recipe</div>';
  const rt = document.createElement('table');
  rt.className = 'mini-table';
  rt.innerHTML = '<thead><tr><th>Grade</th><th>Tonnes</th><th>Share</th><th>Cost</th></tr></thead>';
  const rb = document.createElement('tbody');
  r.components.forEach(c => {
    const tr = document.createElement('tr');
    [c.grade, `${c.tons.toFixed(1)} t`, `${(c.fraction * 100).toFixed(0)}%`, `₹${Math.round(c.cost).toLocaleString('en-IN')}`]
      .forEach(v => { const td = document.createElement('td'); td.textContent = v; tr.appendChild(td); });
    rb.appendChild(tr);
  });
  rt.appendChild(rb);
  recipeCol.appendChild(rt);
  const recipeNote = document.createElement('p');
  recipeNote.className = 'muted-note';
  recipeNote.textContent = `${r.charge_tons} t charged → ${r.liquid_tons} t liquid • ₹${Math.round(r.cost_per_liquid_ton).toLocaleString('en-IN')} per liquid t` +
    (Object.keys(r.shortfall).length ? ` • short: ${Object.entries(r.shortfall).map(([g, t]) => `${t}t ${g}`).join(', ')}` : '');
  recipeCol.appendChild(recipeNote);

  // Chemistry
  const chemCol = document.createElement('div');
  chemCol.innerHTML = '<div class="pending-subcard-title">Liquid chemistry vs spec</div>';
  r.spec_checks.forEach(c => chemCol.appendChild(specBar(c)));

  grid.append(recipeCol, chemCol);
  box.appendChild(grid);

  // Lifts
  const liftsTitle = document.createElement('div');
  liftsTitle.className = 'pending-subcard-title';
  liftsTitle.textContent = `Crane lifts (${heat.lifts.length}) — when each scrap batch moves to the furnace`;
  box.appendChild(liftsTitle);
  const lt = document.createElement('table');
  lt.className = 'mini-table lifts-table';
  lt.innerHTML = '<thead><tr><th>Time</th><th>Crane</th><th>From</th><th>Batch</th><th>Grade</th><th>Tonnes</th></tr></thead>';
  const lb = document.createElement('tbody');
  heat.lifts.forEach(l => {
    const tr = document.createElement('tr');
    if (l.source_bay_id === 'INBOUND') tr.className = 'row-short';
    const from = l.source_bay_id === 'INBOUND' ? 'Inbound (to receive)' : `${l.source_bay_id.replace('BAY-', '')} slot ${l.slot_index}`;
    [`${l.start_time}–${l.end_time}`, l.crane_id.replace('CRANE-', 'C'), from, l.batch_id || '—', l.grade, l.tons.toFixed(1)]
      .forEach(v => { const td = document.createElement('td'); td.textContent = v; tr.appendChild(td); });
    lb.appendChild(tr);
  });
  lt.appendChild(lb);
  const wrap = document.createElement('div');
  wrap.className = 'lifts-wrap';
  wrap.appendChild(lt);
  box.appendChild(wrap);
}
