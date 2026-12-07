# Evaluation

Offline experiments on the decision logic. Everything runs on throwaway engines
(`state_file=None`); production `data/yard_state.json` is never read or written.

## Placement evaluation (Problem 2)

```bash
python3 -m problem2.evaluation.placement_eval --days 3 --seeds 20   # ~2.5 min, full report
python3 -m problem2.evaluation.placement_eval --days 1 --seeds 3 --no-sensitivity   # quick look
```

Writes `reports/placement_eval.md` (tables) and `reports/placement_eval.json` (all numbers).

- `scenario.py`: seeded generator. Each day's inbound tonnage equals what the 4 furnaces charge per day
  (ideal recipes, ~675 t) split by an assumed supply mix (46% sponge iron, the rest local scrap grades,
  cast/pig iron), plus small copper/stainless/aluminium pick-out lots. Opening stock is half a day of supply.
- `placement_eval.py`: replays the same scenarios through each policy. Each policy only ranks bays that
  pass the Stage 1 hard constraints. Heats use the real recipe optimizer and the real furnace-pull logic
  (`plan_withdrawals`), so differences come from placement alone. A truck that finds no valid bay
  waits at the gate and is retried after every event; after 12 h it is turned away.
- Policies: `engine` (current: fill-first tiers + 5-factor score), `engine_no_fill_first`,
  `nearest_gate`, `first_fit`, `best_fit`, `nearest_demand`, `random`.
- Report sections: policy table; why trucks are turned away; paired differences vs `engine` with 95%
  intervals; what-if with deeper bays; weight sensitivity (each factor removed in turn).

### Findings (20 seeds x 3 days, 2026-10-11, synthetic scenario)

First round (original layout):
1. **Safety holds:** 0 hard-constraint violations for every policy.
2. **The engine beats simple baselines** where placement matters: 13–18 fewer rehandles per 100 lifts and
   8–10 points fewer mixed-grade bays than nearest-gate / first-fit / best-fit, and fewer heats short of stock.
3. **Strict fill-first, the FIFO factor and space utilization had no measurable effect.** Grade consolidation
   and retrieval access are the factors that matter.
4. **Capacity limited throughput:** about 14 trucks per run were turned away under every policy (slot depth).
5. **About 43% of lifts left an older pile waiting**, caused by the furnace-pull rule (fullest bay first).

Changes evaluated (paired vs the original setup, 95% intervals, see the "Before / after" table):

| Change | Result | Decision |
|---|---|---|
| Sponge iron as bulk piles (10 lots, no blocking) | −1.6 trucks turned away, −9 pts FIFO violations, −0.8 h gate wait | **adopted** |
| Separate copper / stainless quarantine bays (`BAY-C3`) | −1.1 trucks turned away, −1.4 pts mixed bays | **adopted** |
| Furnace pulls oldest-first (`DEFAULT_PULL_ORDER="fifo"`) | −7.6 pts FIFO violations alone; about −27 pts combined with bulk piles | **adopted** |
| FIFO placement threshold 72 h → 24 h | neutral (sweep 6–72 h is flat once pulls are FIFO) | adopted (72 h never triggered) |
| Dedicated Zone D (D-1 cast/pig iron only, D-2 turnings only) | +4.5 heats short, +8 rehandles, +1.6 h gate wait | **rejected** |

All adopted changes together: trucks turned away 13.8 → 10.6, gate wait 2.6 h → 1.6 h, FIFO-violating lifts
43% → 16%, stock older than 72 h at the end 19.6 t → 8.3 t, mixed bays 44.9% → 43.0%. Heats short and
rehandles are unchanged. Material is now charged ~1.6 h older on average, which is the intended effect.

## Scheduling evaluation (Problem 3)

```bash
python3 -m problem2.evaluation.schedule_eval --seeds 10   # ~3 min; --no-sim skips the DES run
```

For each seed: the opening stock (`lean` = 0.5 day, `normal` = 1 day) is placed in the yard and the plan is
built at 06:00. The plan is then run in the DES while the day's other trucks arrive. Each heat's off-spec risk
is estimated by Monte Carlo, with pile chemistry lognormal around the grade averages (CVs in the module are
ASSUMED).

### Findings (10 seeds, 2026-10-11)

1. **Off-spec risk is the main issue.** Plans at zero margin sit on the phosphorus limit (P binds in every
   heat, S+P in about half), so ~54% of heats would tap off spec: about 12 of 22 per day.
2. **Safety margins buy risk down at ~Rs 110 per liquid t per 1% of margin.** 2.5% → 10 off-spec heats/day
   (+Rs 280/t), 5% → 8 (+Rs 570/t), 10% → 5 (+Rs 1,050/t). Margins also need more clean scrap: at 10%, 3–5
   heats/day are cancelled in the simulation. `PLAN_SAFETY_MARGIN` = 5% is the chosen default. This is a cost-vs-risk
   policy the plant should set from its cost of an off-spec heat. The better lever is lower variance
   (measured pile chemistry from gate grading or a spectrometer).
3. **The day-level LP (`day_optimal`) is only Rs 50–120/t (0.1–0.3%) cheaper** and needs outside material from
   06:00 instead of ~16:00. Greedy is within 1.4% of the unlimited-stock ideal, so it stays the default.
4. **Staggered furnace starts are justified:** without them, heats wait +4 min on average and more are
   cancelled on lean stock.
5. **Plans hold in execution:** with normal stock all 22 heats tap in the DES with no start slip; with lean
   stock, ~0.3 heats/day are cancelled waiting for scrap.

## Grading evaluation (Problem 1)

```bash
python3 -m problem2.evaluation.grading_eval --per-kind 30            # synthetic, ~1 min
python3 -m problem2.evaluation.grading_eval --data path/to/photos    # real photos: DIR/<GRADE>/*.jpg
```

### Findings (synthetic loads with random exposure / white balance / blur / noise / zoom)

These measure the heuristic's robustness to imaging conditions, **not** accuracy on real photos.

1. **Single photo: 76% category accuracy; three photos fused: 90%** (94% when confident). Using several photos
   is the cheapest accuracy gain.
2. **Copper contamination in a steel load was held only 53% of the time from one photo.** With contamination
   max-fused over three photos it is held 100% of the time. This is the safety-critical case, so max-fusion is
   kept. The cost is more inspections: false holds rise for clean HMS (20% → 33%) and sponge iron.
3. **Exposure normalisation was tried and rejected:** it made clean loads look coppery (clean-HMS accept rate
   75% → 0–17%). The colour thresholds need a calibrated camera or a trained model (`set_classifier`).
4. **Grading sanity checks pass:** rust deductions grow with rust; net value ≤ gross; a spectrometer reading
   overrides chemistry; low DRI metallization lowers both value and yield.
