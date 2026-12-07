// Problem 2: Scrap Metal Placement Dashboard & Discrete Event Simulation (DES)

let yardData = null;
// True only after the operator changes a furnace-demand dropdown. Evaluating a form must not
// write the dropdowns' current values back to the yard (that silently overwrote the stored profile).
let demandEdited = false;
let currentPresets = {};
let latestRecommendationResult = null;
let isManualMode = false;
let autoPlayTimer = null;

// Initialize on DOM loaded
document.addEventListener('DOMContentLoaded', async () => {
  // Resolve the signed-in user first (redirects to /login if the session is gone).
  const user = await initAuth();
  if (!user) return;

  setupEventListeners();
  applyRolePermissions();
  if (typeof initCctv === 'function') initCctv();
  if (typeof initGps === 'function') initGps();
  loadPresets();
  fetchYardState().then(() => {
    // Run initial evaluation with default preset
    evaluateCurrentForm();
  });
});

function setupEventListeners() {
  // Clear yard button (empty all bays)
  const btnClear = document.getElementById('btn-clear-yard');
  if (btnClear) btnClear.addEventListener('click', clearYardState);

  // Reset/Benchmark yard button
  const btnReset = document.getElementById('btn-reset-yard');
  if (btnReset) btnReset.addEventListener('click', resetYardState);

  // Header "Run DES Simulation" button
  const btnRunSim = document.getElementById('btn-run-simulation');
  if (btnRunSim) {
    btnRunSim.addEventListener('click', () => {
      const panel = document.getElementById('simulation-panel');
      if (panel) {
        panel.scrollIntoView({ behavior: 'smooth' });
      }
      startSimulation(true);
    });
  }

  // Manual Mode toggle
  const toggleManual = document.getElementById('toggle-manual-mode');
  if (toggleManual) {
    toggleManual.addEventListener('change', (e) => {
      isManualMode = e.target.checked;
      const banner = document.getElementById('manual-mode-banner');
      const grid = document.getElementById('bays-grid-container');
      if (banner) banner.style.display = isManualMode ? 'flex' : 'none';
      if (grid) {
        if (isManualMode) grid.classList.add('manual-mode-active');
        else grid.classList.remove('manual-mode-active');
      }
      showToast(isManualMode ? 'Manual mode: click any eligible bay to place the load.' : 'Automatic mode: the system recommends the bay.');
    });
  }

  // DES Simulation Controls
  const btnSimStart = document.getElementById('btn-sim-start');
  if (btnSimStart) btnSimStart.addEventListener('click', () => startSimulation(false));

  const btnSimStep = document.getElementById('btn-sim-step');
  if (btnSimStep) btnSimStep.addEventListener('click', stepSimulation);

  const btnSimAuto = document.getElementById('btn-sim-autoplay');
  if (btnSimAuto) btnSimAuto.addEventListener('click', toggleAutoPlay);

  const btnSimReset = document.getElementById('btn-sim-reset');
  if (btnSimReset) btnSimReset.addEventListener('click', resetSimulation);
  const simScenario = document.getElementById('sim-scenario');
  if (simScenario) {
    simScenario.addEventListener('change', toggleSimPlantOptions);
    toggleSimPlantOptions();
  }

  // Priority selector pills
  document.querySelectorAll('#priority-selector .radio-pill').forEach(pill => {
    pill.addEventListener('click', () => {
      document.querySelectorAll('#priority-selector .radio-pill').forEach(p => p.classList.remove('active'));
      pill.classList.add('active');
      document.getElementById('input-priority').value = pill.getAttribute('data-priority');
    });
  });

  // Form submit
  document.getElementById('scrap-input-form').addEventListener('submit', (e) => {
    e.preventDefault();
    evaluateCurrentForm();
  });

  // Commit placement
  document.getElementById('btn-commit-placement').addEventListener('click', commitPlacement);

  // Category select change: update default grade
  document.getElementById('select-category').addEventListener('change', (e) => {
    const cat = e.target.value;
    const gradeInput = document.getElementById('input-grade');
    const storageSelect = document.getElementById('select-storage');

    if (cat === 'FERROUS_CARBON') gradeInput.value = 'HMS-1';
    else if (cat === 'DRI') { gradeInput.value = 'SPONGE_IRON'; storageSelect.value = 'COVERED_SHED'; }
    else if (cat === 'STAINLESS_STEEL') { gradeInput.value = 'SS-304'; storageSelect.value = 'COVERED_SHED'; }
    else if (cat === 'NON_FERROUS_COPPER') { gradeInput.value = 'CU_BERRY'; storageSelect.value = 'COVERED_SHED'; }
    else if (cat === 'NON_FERROUS_ALU') { gradeInput.value = 'AL_EXTRUSION'; storageSelect.value = 'OPEN_YARD'; }
    else if (cat === 'CAST_IRON') gradeInput.value = 'CAST_IRON';
  });

  // Furnace demand select changes (the only thing that saves a demand edit)
  ['demand-f1', 'demand-f2', 'demand-f3', 'demand-f4'].forEach(id => {
    document.getElementById(id).addEventListener('change', () => {
      demandEdited = true;
      evaluateCurrentForm();
    });
  });
}

async function loadPresets() {
  try {
    const res = await apiFetch('/api/presets');
    currentPresets = await res.json();

    // Attach click events to preset buttons
    document.querySelectorAll('.preset-btn').forEach(btn => {
      btn.addEventListener('click', () => {
        document.querySelectorAll('.preset-btn').forEach(b => b.classList.remove('active'));
        btn.classList.add('active');

        const key = btn.getAttribute('data-preset');
        if (currentPresets[key]) {
          applyPresetToForm(currentPresets[key]);
          evaluateCurrentForm();
        }
      });
    });
  } catch (err) {
    console.error('Failed to load presets:', err);
  }
}

function applyPresetToForm(p) {
  document.getElementById('input-batch-id').value = p.batch_id;
  document.getElementById('select-category').value = p.metal_category;
  document.getElementById('input-grade').value = p.grade;
  document.getElementById('input-weight').value = p.weight_tons;
  document.getElementById('input-volume').value = p.volume_m3;
  document.getElementById('select-storage').value = p.storage_required;

  // Set priority
  const prio = p.production_priority || 'MEDIUM';
  document.getElementById('input-priority').value = prio;
  document.querySelectorAll('#priority-selector .radio-pill').forEach(pill => {
    if (pill.getAttribute('data-priority') === prio) pill.classList.add('active');
    else pill.classList.remove('active');
  });

  if (p.required_by_hours) {
    document.getElementById('input-req-hours').value = p.required_by_hours;
  } else {
    document.getElementById('input-req-hours').value = '';
  }

  syncDemandSelects(p.grade);
}

function storedDemand(grade) {
  return yardData && yardData.demand_profile && yardData.demand_profile.demands
    ? yardData.demand_profile.demands[grade] : null;
}

function syncDemandSelects(grade) {
  // Show the yard's stored demand for this grade (derived from the furnaces' charge-mix limits).
  const demands = storedDemand(grade);
  if (!demands) return;
  ['F1', 'F2', 'F3', 'F4'].forEach(fid => {
    if (demands[fid]) document.getElementById(`demand-${fid.toLowerCase()}`).value = demands[fid];
  });
}

async function fetchYardState() {
  try {
    const res = await apiFetch('/api/yard-state');
    yardData = await res.json();
    renderYardMetrics();
    renderBaysGrid();
  } catch (err) {
    console.error('Failed to fetch yard state:', err);
  }
}

function renderYardMetrics() {
  if (!yardData || !yardData.bays) return;

  const totalMaxWeight = yardData.bays.reduce((acc, b) => acc + b.max_weight_tons, 0);
  const currentWeight = yardData.bays.reduce((acc, b) => {
    return acc + b.slots.reduce((sAcc, s) => s.batch ? sAcc + s.batch.weight_tons : sAcc, 0);
  }, 0);

  const totalBatches = yardData.bays.reduce((acc, b) => {
    return acc + b.slots.filter(s => s.batch !== null).length;
  }, 0);

  const agedBatches = yardData.bays.reduce((acc, b) => {
    return acc + b.slots.filter(s => s.batch && (s.batch.storage_duration_hours >= 48 || s.batch.is_reserved)).length;
  }, 0);

  const capPct = Math.round((currentWeight / totalMaxWeight) * 100);

  document.getElementById('metric-yard-capacity').textContent = `${capPct}%`;
  document.getElementById('metric-stored-tons').textContent = `${Math.round(currentWeight)} t of ${Math.round(totalMaxWeight)} t capacity`;
  document.getElementById('metric-stored-batches').textContent = totalBatches;
  const bayCount = document.getElementById('metric-bay-count');
  if (bayCount) bayCount.textContent = `across ${yardData.bays.length} bays`;
  document.getElementById('metric-aged-lots').textContent = agedBatches;

  // Keep the live yard map's bay fill levels in sync with inventory changes.
  if (typeof renderYardMap === 'function') renderYardMap();
}

function renderBaysGrid(topRecs = []) {
  const container = document.getElementById('bays-grid-container');
  if (!container || !yardData || !yardData.bays) return;

  container.innerHTML = '';
  if (isManualMode) container.classList.add('manual-mode-active');
  else container.classList.remove('manual-mode-active');

  const bestBayId = topRecs.length > 0 ? topRecs[0].bay_id : null;
  const runnerUpIds = topRecs.slice(1, 3).map(r => r.bay_id);

  yardData.bays.forEach(bay => {
    const currentWeight = bay.slots.reduce((sum, s) => s.batch ? sum + s.batch.weight_tons : sum, 0);
    const currentVolume = bay.slots.reduce((sum, s) => s.batch ? sum + s.batch.volume_m3 : sum, 0);

    const wtPct = Math.min(100, Math.round((currentWeight / bay.max_weight_tons) * 100));
    const volPct = Math.min(100, Math.round((currentVolume / bay.max_volume_m3) * 100));

    // Zone class
    let zoneClass = 'zone-a';
    if (bay.zone.includes('Zone B')) zoneClass = 'zone-b';
    else if (bay.zone.includes('Zone C')) zoneClass = 'zone-c';
    else if (bay.zone.includes('Zone D')) zoneClass = 'zone-d';

    const card = document.createElement('div');
    card.className = `bay-card ${zoneClass}`;
    card.id = `bay-card-${bay.bay_id}`;

    if (bay.bay_id === bestBayId) {
      card.classList.add('recommended-bay');
    } else if (runnerUpIds.includes(bay.bay_id)) {
      card.classList.add('runner-up-bay');
    }

    if (!bay.is_aisle_accessible) {
      card.classList.add('rejected-bay');
    }

    // Slots HTML (Slot 0 = Front, Slot 1 = Middle, Slot 2 = Rear)
    let slotsHtml = '';
    const recForThisBay = topRecs.find(r => r.bay_id === bay.bay_id);
    const targetSlotIdx = recForThisBay ? recForThisBay.breakdown.target_slot_index : -1;

    const pileLots = bay.bulk_pile ? bay.slots.filter(s => s.batch) : null;
    if (pileLots) {
      // Bulk pile: one heap, any lot can be grabbed; show a summary instead of slot positions.
      const tons = pileLots.reduce((a, s) => a + s.batch.weight_tons, 0);
      const oldest = pileLots.reduce((a, s) => Math.max(a, s.batch.storage_duration_hours), 0);
      const isTarget = bay.bay_id === bestBayId;
      slotsHtml = `
        <div class="slot-indicator slot-pile ${pileLots.length ? 'occupied' : ''} ${isTarget ? 'target-slot' : ''}">
          ${oldest >= 48 ? `<span class="aged-badge">${Math.round(oldest / 24)}d</span>` : ''}
          <div>${pileLots.length ? `Pile: ${pileLots.length}/${bay.max_slots} lots • ${Math.round(tons)}t` : (isTarget ? 'Pile • Target' : 'Pile empty')}</div>
        </div>
      `;
    }

    (pileLots ? [] : bay.slots).forEach(slot => {
      const isTarget = bay.bay_id === bestBayId && slot.slot_index === targetSlotIdx;
      let slotContent = `S${slot.slot_index} Empty`;
      let occupiedClass = '';
      let agedBadge = '';

      if (slot.batch) {
        occupiedClass = 'occupied';
        slotContent = `${slot.batch.grade} ${Math.round(slot.batch.weight_tons)}t`;
        if (slot.batch.storage_duration_hours >= 48) {
          const days = Math.round(slot.batch.storage_duration_hours / 24);
          agedBadge = `<span class="aged-badge">${days}d</span>`;
        }
      } else if (isTarget) {
        slotContent = `S${slot.slot_index} Target`;
      }

      slotsHtml += `
        <div class="slot-indicator ${occupiedClass} ${isTarget ? 'target-slot' : ''}">
          ${agedBadge}
          <div>${slotContent}</div>
        </div>
      `;
    });

    card.innerHTML = `
      <div class="bay-card-header">
        <div>
          <span class="bay-id-title">${bay.bay_id}</span>
          <div style="font-size: 11px; color: var(--text-tertiary);">${bay.name}</div>
        </div>
        <span class="bay-zone-badge">
          ${bay.storage_type === 'COVERED_SHED' ? 'Covered Shed' : 'Open Yard'}
        </span>
      </div>

      <div class="gauge-container">
        <div class="gauge-row">
          <span>Weight</span>
          <div class="gauge-bar-bg">
            <div class="gauge-bar-fill ${wtPct > 85 ? 'high' : ''}" style="width: ${wtPct}%;"></div>
          </div>
          <span>${Math.round(currentWeight)}/${bay.max_weight_tons}t</span>
        </div>
        <div class="gauge-row">
          <span>Volume</span>
          <div class="gauge-bar-bg">
            <div class="gauge-bar-fill ${volPct > 85 ? 'high' : ''}" style="width: ${volPct}%;"></div>
          </div>
          <span>${Math.round(currentVolume)}/${bay.max_volume_m3}m³</span>
        </div>
      </div>

      <div class="slots-container">
        ${slotsHtml}
      </div>

      ${!bay.is_aisle_accessible ? `
        <div class="bay-maintenance-badge">
          Inaccessible • Track Maintenance
        </div>
      ` : ''}
    `;

    // Click listener for Manual Mode Override
    card.addEventListener('click', () => {
      if (!isManualMode) return;
      if (!bay.is_aisle_accessible) {
        showToast(`Cannot place in ${bay.name}: Bay is physically inaccessible.`);
        return;
      }
      commitManualPlacement(bay.bay_id, bay.name);
    });

    container.appendChild(card);
  });
}

function getBatchFromForm() {
  const reqHoursVal = document.getElementById('input-req-hours').value;
  return {
    batch_id: document.getElementById('input-batch-id').value,
    metal_category: document.getElementById('select-category').value,
    grade: document.getElementById('input-grade').value,
    weight_tons: parseFloat(document.getElementById('input-weight').value),
    volume_m3: parseFloat(document.getElementById('input-volume').value),
    storage_required: document.getElementById('select-storage').value,
    production_priority: document.getElementById('input-priority').value,
    arrival_timestamp: new Date().toISOString(),
    storage_duration_hours: parseFloat(document.getElementById('input-age-hours').value || 0),
    required_by_hours: reqHoursVal ? parseFloat(reqHoursVal) : null,
  };
}

async function evaluateCurrentForm() {
  const batch = getBatchFromForm();
  if (!demandEdited) syncDemandSelects(batch.grade);

  // Update dynamic furnace demand profile
  const demands = {
    [batch.grade]: {
      F1: document.getElementById('demand-f1').value,
      F2: document.getElementById('demand-f2').value,
      F3: document.getElementById('demand-f3').value,
      F4: document.getElementById('demand-f4').value,
    }
  };

  // Sync furnace station demand badges in the UI
  document.getElementById('badge-demand-f1').textContent = `Demand: ${demands[batch.grade].F1}`;
  document.getElementById('badge-demand-f2').textContent = `Demand: ${demands[batch.grade].F2}`;
  document.getElementById('badge-demand-f3').textContent = `Demand: ${demands[batch.grade].F3}`;
  document.getElementById('badge-demand-f4').textContent = `Demand: ${demands[batch.grade].F4}`;

  try {
    // Demand profile edits persist to the yard, so they require the operator role, and are only
    // sent when the operator changed a dropdown and the value differs from what is stored.
    const stored = storedDemand(batch.grade) || {};
    const edits = demandEdited && hasRole('operator')
      ? ['F1', 'F2', 'F3', 'F4'].filter(fid => stored[fid] !== demands[batch.grade][fid]) : [];
    demandEdited = false;
    for (const fid of edits) {
      const r = await apiFetch('/api/update-demand', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          grade_or_cat: batch.grade,
          furnace_id: fid,
          level: demands[batch.grade][fid],
        }),
      });
      if (r.ok && yardData && yardData.demand_profile) {
        yardData.demand_profile.demands[batch.grade] = { ...stored, [fid]: demands[batch.grade][fid] };
        Object.assign(stored, yardData.demand_profile.demands[batch.grade]);
      }
    }

    const res = await apiFetch('/api/recommend', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ batch }),
    });

    if (!res.ok) {
      const errData = await res.json();
      showToast(`Evaluation error: ${errData.detail || 'Failed'}`);
      return;
    }

    const result = await res.json();
    latestRecommendationResult = result;
    displayResults(result);
  } catch (err) {
    console.error('Error during evaluation:', err);
  }
}

function displayResults(result) {
  renderBaysGrid(result.recommendations);

  const heroCard = document.getElementById('rec-hero-card');
  const btnCommit = document.getElementById('btn-commit-placement');

  if (result.recommendations && result.recommendations.length > 0) {
    const best = result.recommendations[0];
    const b = best.breakdown;

    document.getElementById('rec-rank-tag').textContent = `Recommended bay · ${best.zone}`;
    document.getElementById('rec-bay-name').textContent = best.bay_name;
    document.getElementById('rec-score-value').textContent = `${best.total_score}`;
    document.getElementById('rec-zone-label').textContent = `${best.zone} • Slot ${b.target_slot_index} (${b.blocking_batches_count} blocking batches)`;

    // Score bars
    setScoreBar('bar-consol', 'val-consol', b.grade_consolidation_score);
    setScoreBar('bar-demand', 'val-demand', b.furnace_demand_score);
    setScoreBar('bar-retrieval', 'val-retrieval', b.retrieval_access_score);
    setScoreBar('bar-util', 'val-util', b.space_utilization_score);
    setScoreBar('bar-fifo', 'val-fifo', b.fifo_priority_score);

    document.getElementById('rec-explanation-text').innerHTML = `
      <strong>Strategic Placement Rationale (Fill-First Optimized)</strong><br>
      ${b.explanation}
    `;

    btnCommit.style.display = 'block';
    btnCommit.textContent = `Commit Scrap Placement • ${best.bay_name} (Slot ${b.target_slot_index})`;
  } else {
    document.getElementById('rec-rank-tag').textContent = `No bay can take this load`;
    document.getElementById('rec-bay-name').textContent = 'All Bays Filtered by Hard Constraints';
    document.getElementById('rec-score-value').textContent = `0`;
    document.getElementById('rec-explanation-text').textContent = 'All yard locations failed one or more hard constraints (Metal Segregation, Weight/Volume Capacity, Storage Type, or Physical Accessibility).';
    btnCommit.style.display = 'none';

    setScoreBar('bar-consol', 'val-consol', 0);
    setScoreBar('bar-demand', 'val-demand', 0);
    setScoreBar('bar-retrieval', 'val-retrieval', 0);
    setScoreBar('bar-util', 'val-util', 0);
    setScoreBar('bar-fifo', 'val-fifo', 0);
  }
}

function setScoreBar(barId, valId, score) {
  const bar = document.getElementById(barId);
  const val = document.getElementById(valId);
  if (bar) bar.style.width = `${Math.min(100, Math.max(0, score))}%`;
  if (val) val.textContent = `${score}`;
}

async function commitPlacement() {
  if (!latestRecommendationResult || !latestRecommendationResult.recommendations.length) return;

  const best = latestRecommendationResult.recommendations[0];
  const batch = latestRecommendationResult.batch;

  try {
    const res = await apiFetch('/api/commit', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        batch,
        bay_id: best.bay_id,
      }),
    });

    const data = await res.json();
    if (res.ok) {
      showToast(data.message);
      yardData = data.yard_state;
      renderYardMetrics();
      evaluateCurrentForm();
    } else {
      showToast(`Commit error: ${data.detail}`);
    }
  } catch (err) {
    console.error('Failed to commit placement:', err);
  }
}

async function commitManualPlacement(bayId, bayName) {
  const batch = getBatchFromForm();

  try {
    const res = await apiFetch('/api/commit-manual', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        batch,
        bay_id: bayId,
      }),
    });

    const data = await res.json();
    if (res.ok) {
      showToast(`Manual Override: Allocated ${batch.grade} (${batch.weight_tons}t) to ${bayName}`);
      yardData = data.yard_state;
      renderYardMetrics();
      evaluateCurrentForm();
    } else {
      showToast(`Placement Rejected: ${data.detail}`);
    }
  } catch (err) {
    console.error('Failed to commit manual placement:', err);
    showToast('Failed to commit manual placement');
  }
}

async function clearYardState() {
  try {
    const res = await apiFetch('/api/clear', { method: 'POST' });
    const data = await res.json();
    yardData = data.yard_state;
    renderYardMetrics();
    evaluateCurrentForm();
    resetSimulation();
    showToast('All bays cleared. Inventory reset to empty.');
  } catch (err) {
    console.error('Failed to clear yard:', err);
  }
}

async function resetYardState() {
  try {
    const res = await apiFetch('/api/reset?prepopulate=true', { method: 'POST' });
    const data = await res.json();
    yardData = data.yard_state;
    renderYardMetrics();
    evaluateCurrentForm();
    resetSimulation();
    showToast('Benchmark reference inventory loaded.');
  } catch (err) {
    console.error('Failed to reset yard:', err);
  }
}

// =============================================================================
// DISCRETE EVENT SIMULATION (DES) ENGINE HANDLERS
// =============================================================================

function getSimScenarioSettings() {
  const val = (id, fallback) => document.getElementById(id)?.value ?? fallback;
  const seed = parseInt(val('sim-seed', '1'), 10);
  return {
    scenario: val('sim-scenario', 'plant_day'),
    start_yard: val('sim-start-yard', 'current'),
    opening_stock_days: parseFloat(val('sim-opening', '0.5')),
    supply: val('sim-supply', 'planned'),
    seed: Number.isFinite(seed) ? Math.max(0, seed) : 1,
  };
}

function toggleSimPlantOptions() {
  const plant = (document.getElementById('sim-scenario')?.value || 'plant_day') === 'plant_day';
  document.querySelectorAll('.sim-plant-opt').forEach(el => { el.style.display = plant ? '' : 'none'; });
}

async function startSimulation(autoPlay = false) {
  try {
    const useHeats = document.getElementById('sim-use-heats')?.checked;
    const res = await apiFetch('/api/simulation/start', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        truck_interval_minutes: 15.0,
        ...getSimScenarioSettings(),
        use_heat_schedule: !!useHeats,
        schedule_hours: parseFloat(document.getElementById('sim-heat-hours')?.value || '8'),
        heats_per_day: useHeats && typeof getScheduleHeatsPerDay === 'function' ? getScheduleHeatsPerDay() : null,
        ...(useHeats && typeof getPlannerSettings === 'function' ? getPlannerSettings() : {}),
      }),
    });
    const data = await res.json();
    if (res.ok) {
      showToast(data.message || 'DES Simulation initialized. Trucks queued.');
      renderSimulationStatus(data.status, null);
      clearTimelineStream();
      if (data.yard_state) {
        yardData = data.yard_state;
        renderYardMetrics();
        renderBaysGrid();
      }
      if (autoPlay) {
        startAutoPlay();
      }
    }
  } catch (err) {
    console.error('Error starting simulation:', err);
  }
}

async function stepSimulation() {
  try {
    const res = await apiFetch('/api/simulation/step', { method: 'POST' });
    const data = await res.json();
    if (res.ok) {
      if (data.event) {
        appendTimelineEvent(data.event);
        renderSimulationStatus(data.status, data.event);
      } else {
        showToast('Simulation complete — all events processed.');
        stopAutoPlay();
      }
      if (data.yard_state) {
        yardData = data.yard_state;
        renderYardMetrics();
        renderBaysGrid();
      }
    }
  } catch (err) {
    console.error('Error stepping simulation:', err);
    stopAutoPlay();
  }
}

function toggleAutoPlay() {
  if (autoPlayTimer) {
    stopAutoPlay();
  } else {
    startAutoPlay();
  }
}

function startAutoPlay() {
  const label = document.getElementById('btn-autoplay-label');
  if (label) label.textContent = 'Pause';
  if (!autoPlayTimer) {
    autoPlayTimer = setInterval(stepSimulation, 900);
  }
  showToast('Simulation auto-play started');
}

function stopAutoPlay() {
  if (autoPlayTimer) {
    clearInterval(autoPlayTimer);
    autoPlayTimer = null;
  }
  const label = document.getElementById('btn-autoplay-label');
  if (label) label.textContent = 'Auto-Play';
}

async function resetSimulation() {
  stopAutoPlay();
  try {
    const res = await apiFetch('/api/simulation/stop', { method: 'POST' });
    const data = await res.json();
    renderSimulationStatus(data.status, null);
    clearTimelineStream();
    resetActivePipeline();
    await fetchYardState();  // back to the real yard after viewing the simulated copy
    showToast('Simulation reset to idle.');
  } catch (err) {
    console.error('Failed to reset simulation:', err);
  }
}

function resetActivePipeline() {
  document.querySelectorAll('.step-node').forEach(node => {
    node.classList.remove('active', 'completed');
  });
  const truckText = document.getElementById('pipeline-active-truck');
  if (truckText) truckText.textContent = 'Truck Manifest: Ready';
  const statusDesc = document.getElementById('pipeline-status-text');
  if (statusDesc) statusDesc.textContent = 'Click "Start Simulation" to queue inbound shipments and run events.';
}

function renderSimulationStatus(status, latestEvent) {
  if (!status) return;

  // 1. Clock Display
  const clockDisp = document.getElementById('sim-clock-display');
  if (clockDisp) clockDisp.textContent = status.formatted_time || '00:00:00';

  const wallDisp = document.getElementById('sim-wall-time');
  if (wallDisp) wallDisp.textContent = `${status.wall_time || '06:00'} UTC`;

  // 2. Metrics Chips
  const queueCount = document.getElementById('sim-queue-count');
  if (queueCount) queueCount.textContent = status.pending_events ?? 0;

  const procCount = document.getElementById('sim-processed-count');
  if (procCount) procCount.textContent = status.processed_events ?? 0;

  const truckCount = document.getElementById('sim-trucks-count');
  if (truckCount) truckCount.textContent = status.trucks ? status.trucks.length : 0;

  const truckBadge = document.getElementById('truck-queue-badge');
  if (truckBadge && status.trucks) {
    truckBadge.textContent = `${status.trucks.length} Trucks Registered`;
  }

  // 3. Update 5-Stage Active Pipeline Stepper
  if (latestEvent) {
    updatePipelineStepper(latestEvent);
  }

  // 4. Update Queued Trucks List
  renderTrucksQueue(status.trucks || []);

  // 5. Update Pending Events Heap
  renderPendingEvents(status.pending_queue || []);

  // 5a. Gate audits run inside the simulation show up in the audit history
  if (latestEvent && latestEvent.event_type === 'METAL_DETECTED' && typeof refreshAuditHistory === 'function') {
    refreshAuditHistory();
  }

  // 5b. Live yard map (crane gantries) and furnace heat board
  if (typeof renderYardMap === 'function') renderYardMap(status);
  if (typeof renderHeatBoard === 'function') renderHeatBoard(status);

  // 6. Update Overhead Cranes Telemetry
  if (status.cranes && status.cranes.length >= 2) {
    const c1 = status.cranes[0];
    const c2 = status.cranes[1];

    const p1 = document.getElementById('crane-1-status');
    const d1 = document.getElementById('crane-1-detail');
    const s1 = c1.phase || c1.status;
    const pos1 = c1.live_position || c1.position;
    if (p1) {
      p1.textContent = s1;
      p1.className = `crane-status-pill ${s1.toLowerCase()}`;
    }
    if (d1) {
      d1.textContent = `Position: (${Math.round(pos1[0])}m, ${Math.round(pos1[1])}m) • ${c1.task && s1 !== 'IDLE' ? c1.task.label : 'North Track Ready'}`;
    }

    const p2 = document.getElementById('crane-2-status');
    const d2 = document.getElementById('crane-2-detail');
    const s2 = c2.phase || c2.status;
    const pos2 = c2.live_position || c2.position;
    if (p2) {
      p2.textContent = s2;
      p2.className = `crane-status-pill ${s2.toLowerCase()}`;
    }
    if (d2) {
      d2.textContent = `Position: (${Math.round(pos2[0])}m, ${Math.round(pos2[1])}m) • ${c2.task && s2 !== 'IDLE' ? c2.task.label : 'South Track Ready'}`;
    }
  }
}

function updatePipelineStepper(ev) {
  let activeStepNum = 0;
  if (ev.event_type === 'TRUCK_ARRIVAL') activeStepNum = 1;
  else if (ev.event_type === 'METAL_DETECTED') activeStepNum = 2;
  else if (ev.event_type === 'PLACEMENT_DECISION') activeStepNum = 3;
  else if (ev.event_type === 'CRANE_DISPATCH_PLACE') activeStepNum = 4;
  else if (ev.event_type === 'SCRAP_PLACED') activeStepNum = 5;

  for (let s = 1; s <= 5; s++) {
    const node = document.getElementById(`step-node-${s}`);
    if (!node) continue;
    node.classList.remove('active', 'completed');
    if (s < activeStepNum) {
      node.classList.add('completed');
    } else if (s === activeStepNum) {
      node.classList.add('active');
    }
  }

  const truckText = document.getElementById('pipeline-active-truck');
  if (truckText) {
    truckText.textContent = `${ev.entity_id} • ${ev.details.grade || 'Scrap Material'}`;
  }

  const statusDesc = document.getElementById('pipeline-status-text');
  if (statusDesc) {
    statusDesc.textContent = ev.description;
  }
}

function renderTrucksQueue(trucks) {
  const container = document.getElementById('trucks-queue-list');
  if (!container) return;

  if (trucks.length === 0) {
    container.innerHTML = '<div class="empty-queue-msg">No trucks in queue. Click "Start Simulation" to load inbound fleet.</div>';
    return;
  }

  container.innerHTML = '';
  trucks.forEach(t => {
    const item = document.createElement('div');
    const isWorking = t.stage > 0 && t.stage < 5;
    item.className = `truck-queue-item ${isWorking ? 'active' : ''}`;

    let stageBadgeClass = 'queued';
    if (t.status === 'ARRIVED') stageBadgeClass = 'arrived';
    else if (t.status === 'DETECTED') stageBadgeClass = 'detected';
    else if (t.status === 'OPTIMIZED') stageBadgeClass = 'optimized';
    else if (t.status === 'CRANE_INSTRUCTED') stageBadgeClass = 'crane_instructed';
    else if (t.status === 'MOVED_SCRAP') stageBadgeClass = 'moved_scrap';

    item.innerHTML = `
      <div class="truck-item-left">
        <span class="truck-id-badge">${t.truck_id}</span>
        <div>
          <div class="truck-material-pill">${t.grade} (${t.weight_tons}t)</div>
          <div class="truck-item-specs">${t.metal_category} • Sched: ${t.scheduled_time_str}</div>
        </div>
      </div>
      <span class="truck-stage-badge ${stageBadgeClass}">${t.stage_label}</span>
    `;

    container.appendChild(item);
  });
}

function renderPendingEvents(pendingEvents) {
  const container = document.getElementById('pending-events-list');
  if (!container) return;

  if (pendingEvents.length === 0) {
    container.innerHTML = '<div class="empty-pending-msg">Queue empty — all events executed.</div>';
    return;
  }

  container.innerHTML = '';
  pendingEvents.slice(0, 5).forEach(ev => {
    const row = document.createElement('div');
    row.className = 'pending-event-item';
    row.innerHTML = `
      <span class="pending-event-time">${ev.formatted_time}</span>
      <span class="pending-event-name">${ev.event_name} (${ev.entity_id})</span>
    `;
    container.appendChild(row);
  });
}

function clearTimelineStream() {
  const stream = document.getElementById('sim-timeline-stream');
  if (stream) {
    stream.innerHTML = '<div class="empty-timeline-msg">Click "Step Next Event" or "Auto-Play" to process the event queue.</div>';
  }
  const countLbl = document.getElementById('timeline-count-label');
  if (countLbl) countLbl.textContent = '0 events recorded';
}

function appendTimelineEvent(ev) {
  const stream = document.getElementById('sim-timeline-stream');
  if (!stream) return;

  const emptyMsg = stream.querySelector('.empty-timeline-msg');
  if (emptyMsg) emptyMsg.remove();

  let badgeClass = 'badge-truck';
  if (ev.event_type.includes('DETECT')) badgeClass = 'badge-detect';
  else if (ev.event_type.includes('DECISION') || ev.event_type.includes('PLACEMENT')) badgeClass = 'badge-decision';
  else if (ev.event_type.includes('CRANE')) badgeClass = 'badge-crane';
  else if (ev.event_type.includes('PLACED') || ev.event_type.includes('MOVED')) badgeClass = 'badge-placed';
  else if (ev.event_type.includes('FURNACE')) badgeClass = 'badge-furnace';

  const row = document.createElement('div');
  row.className = 'timeline-row';
  row.innerHTML = `
    <span class="timeline-time">${ev.formatted_time}</span>
    <span class="timeline-badge ${badgeClass}">${ev.details && ev.details.action ? ev.details.action : ev.event_type}</span>
    <span class="timeline-desc">${ev.description}</span>
  `;

  // Prepend newest at top
  stream.insertBefore(row, stream.firstChild);

  const countLbl = document.getElementById('timeline-count-label');
  if (countLbl) {
    const count = stream.querySelectorAll('.timeline-row').length;
    countLbl.textContent = `${count} event${count === 1 ? '' : 's'} recorded`;
  }
}

function showToast(msg) {
  const toast = document.getElementById('toast');
  if (!toast) return;
  toast.textContent = msg;
  toast.style.display = 'block';
  setTimeout(() => {
    toast.style.display = 'none';
  }, 3500);
}
