# Placement policy evaluation

- Scenario: 3 days, seeds [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19], supply ratio 1 (inbound tonnes / furnace charge tonnes), ~118.8 trucks per run, furnaces charge ~675.2 t/day.
- Values are mean ± std over seeds. **Bold** = best policy for that metric.
- Every policy chooses only among bays that pass the Stage 1 hard constraints; furnace pulls and recipes are identical for all policies.
- Synthetic scenario (assumed supply mix and truck sizes, see `evaluation/scenario.py`).

## Policies

- `engine`: Current engine: fill-first tiers + 5-factor score
- `engine_no_fill_first`: 5-factor score only (strict fill-first off)
- `nearest_gate`: Closest valid bay to the inbound gate
- `first_fit`: First valid bay in layout order
- `best_fit`: Valid bay left fullest after the load
- `nearest_demand`: Closest valid bay to the highest-demand furnace
- `random`: Random valid bay

| Metric | `engine` | `engine_no_fill_first` | `nearest_gate` | `first_fit` | `best_fit` | `nearest_demand` | `random` |
|---|---|---|---|---|---|---|---|
| Hard-constraint violations | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Trucks turned away | 10.6 ± 1.7 | 11.1 ± 2.8 | 11.2 ± 4.4 | **10.1 ± 2.9** | 12.8 ± 6.9 | 10.7 ± 1.9 | 12.0 ± 6.4 |
| Avg gate wait (h) | **1.6 ± 0.3** | 1.7 ± 0.3 | 2.0 ± 0.4 | 2.1 ± 0.4 | 2.5 ± 0.7 | 1.8 ± 0.3 | 1.9 ± 0.7 |
| Heats short of stock | **4.0 ± 1.4** | 4.7 ± 3.5 | 6.5 ± 3.7 | 5.6 ± 3.1 | 8.0 ± 5.5 | 5.0 ± 1.3 | 5.3 ± 4.5 |
| Bays per grade | 1.5 ± 0.1 | 1.5 ± 0.1 | 1.4 ± 0.1 | 1.4 | **1.4** | 1.5 ± 0.1 | 1.6 ± 0.1 |
| Mixed-grade bays (%) | **43.0 ± 5.7** | 43.2 ± 5.1 | 52.4 ± 4.6 | 52.7 ± 4.5 | 50.7 ± 5.0 | 51.2 ± 4.6 | 49.1 ± 5.5 |
| Fill of occupied bays (%) | 76.3 ± 2.7 | 76.6 ± 3.1 | 80.6 ± 2.6 | **81.6 ± 2.7** | 81.5 ± 2.7 | 78.9 ± 2.5 | 77.7 ± 4.3 |
| Rehandles / 100 lifts | **39.4 ± 8.0** | 39.9 ± 6.8 | 53.6 ± 10.8 | 52.6 ± 7.9 | 57.9 ± 7.4 | 47.0 ± 6.2 | 48.0 ± 6.3 |
| FIFO-violating lifts (%) | 16.2 ± 4.5 | 17.0 ± 2.5 | 15.4 ± 2.3 | **14.9 ± 2.6** | 15.4 ± 2.9 | 16.6 ± 2.6 | 19.5 ± 2.9 |
| Avg age when charged (h) | 10.9 ± 0.9 | 10.9 ± 1.0 | 11.8 ± 1.0 | 11.9 ± 1.0 | 12.0 ± 1.2 | 11.4 ± 0.9 | 11.1 ± 1.2 |
| Stock older than 72 h at end (t) | 8.3 ± 0.9 | 9.3 ± 3.0 | **6.7 ± 3.6** | 12.9 ± 2.2 | 14.1 ± 3.2 | 7.0 ± 3.0 | 10.2 ± 5.2 |
| Gate→bay m per t | 50.2 ± 1.2 | 51.0 ± 1.3 | 48.2 ± 1.3 | **48.1 ± 1.4** | 49.3 ± 1.2 | 50.6 ± 1.3 | 50.8 ± 1.2 |
| Bay→furnace m per t | 50.3 ± 0.8 | 50.1 ± 1.2 | 50.0 ± 0.8 | 50.6 ± 0.9 | 50.1 ± 0.7 | 50.1 ± 1.0 | **49.9 ± 1.2** |
| Decision time (ms) | 0.24 | 0.23 | 0.22 | 0.22 | 0.22 | 0.23 | 0.23 |

## Why trucks are turned away

Totals over all seeds. *Blocked by* counts, at each failed placement attempt, the hard constraint that rejected each bay of an otherwise allowed zone.

| Policy | Turned away by grade | Blocked by |
|---|---|---|
| `engine` | CAST_IRON 92, PIG_IRON 56, TURNINGS_OILY 40, CU_BERRY 16, SS-304 2, SPONGE_IRON 2, MELTING 2, HMS-2 1, HMS-1 1 | Stack depth full 15285, Incompatible metal 9242, Volume capacity exceeded 4327, Storage mismatch 3017, Bay physically inaccessible 2770, Weight capacity exceeded 911 |
| `engine_no_fill_first` | CAST_IRON 85, PIG_IRON 54, TURNINGS_OILY 44, CU_BERRY 16, SPONGE_IRON 8, HMS-1 5, PUNCHING 3, SS-304 2, HMS-2 2, MELTING 1, STRUCTURE 1 | Stack depth full 15791, Incompatible metal 8994, Volume capacity exceeded 4772, Storage mismatch 3136, Bay physically inaccessible 2903, Weight capacity exceeded 1020 |
| `nearest_gate` | CAST_IRON 55, TURNINGS_OILY 50, PIG_IRON 38, SPONGE_IRON 18, CU_BERRY 16, HMS-1 12, PUNCHING 9, HMS-2 8, END_CUT 5, STRUCTURE 4, MELTING 4, LIGHT_MIXED 3, SS-304 2 | Stack depth full 25098, Incompatible metal 10583, Volume capacity exceeded 6931, Bay physically inaccessible 5839, Storage mismatch 2796, Weight capacity exceeded 1715 |
| `first_fit` | CAST_IRON 57, TURNINGS_OILY 47, PIG_IRON 40, CU_BERRY 16, SPONGE_IRON 11, HMS-1 8, HMS-2 6, END_CUT 4, PUNCHING 4, STRUCTURE 3, SS-304 2, MELTING 2, LIGHT_MIXED 2 | Stack depth full 29347, Incompatible metal 10937, Bay physically inaccessible 6532, Volume capacity exceeded 6023, Storage mismatch 2227, Weight capacity exceeded 1566 |
| `best_fit` | CAST_IRON 57, TURNINGS_OILY 45, PIG_IRON 40, SPONGE_IRON 26, HMS-1 19, PUNCHING 17, CU_BERRY 16, STRUCTURE 10, HMS-2 9, END_CUT 6, MELTING 5, LIGHT_MIXED 4, SS-304 2 | Stack depth full 32177, Incompatible metal 12451, Volume capacity exceeded 8933, Bay physically inaccessible 7827, Storage mismatch 2732, Weight capacity exceeded 2248 |
| `nearest_demand` | TURNINGS_OILY 95, CAST_IRON 53, PIG_IRON 36, CU_BERRY 16, SPONGE_IRON 6, SS-304 2, PUNCHING 2, MELTING 1, END_CUT 1, STRUCTURE 1, HMS-1 1 | Stack depth full 24082, Incompatible metal 9483, Storage mismatch 4922, Bay physically inaccessible 3849, Volume capacity exceeded 1851, Weight capacity exceeded 1353 |
| `random` | CAST_IRON 82, PIG_IRON 51, TURNINGS_OILY 45, CU_BERRY 16, SPONGE_IRON 13, PUNCHING 7, HMS-2 6, HMS-1 5, END_CUT 4, LIGHT_MIXED 4, STRUCTURE 3, SS-304 2, MELTING 2 | Stack depth full 20380, Incompatible metal 10013, Volume capacity exceeded 5671, Bay physically inaccessible 4206, Storage mismatch 3315, Weight capacity exceeded 1633 |

## Paired differences vs `engine`

Same scenarios for every policy, so differences are paired per seed: mean difference (policy − engine) with a 95% interval (normal approximation). Weight variants (`no_*`, `equal`) are compared with the same scoring at default weights instead. An interval that excludes 0 is a real difference at this sample size; ✓ / ✗ = better / worse.

| Policy | Trucks turned away | Heats short of stock | Mixed-grade bays (%) | Rehandles / 100 lifts | FIFO-violating lifts (%) | Avg age when charged (h) |
|---|---|---|---|---|---|---|
| `engine_no_fill_first` | +0.5 ± 1.3 | +0.6 ± 1.4 | +0.2 ± 2.1 | +0.5 ± 4.4 | +0.7 ± 1.9 | -0.0 ± 0.2 |
| `nearest_gate` | +0.6 ± 1.6 | +2.4 ± 1.6 ✗ | +9.4 ± 1.8 ✗ | +14.1 ± 5.8 ✗ | -0.8 ± 2.2 | +0.9 ± 0.3 |
| `first_fit` | -0.5 ± 1.4 | +1.6 ± 1.4 ✗ | +9.7 ± 2.7 ✗ | +13.2 ± 5.5 ✗ | -1.3 ± 2.3 | +1.0 ± 0.3 |
| `best_fit` | +2.2 ± 3.0 | +4.0 ± 2.5 ✗ | +7.7 ± 2.5 ✗ | +18.4 ± 5.2 ✗ | -0.8 ± 2.4 | +1.1 ± 0.5 |
| `nearest_demand` | +0.1 ± 0.5 | +1.0 ± 0.6 ✗ | +8.2 ± 2.1 ✗ | +7.5 ± 4.4 ✗ | +0.4 ± 1.8 | +0.5 ± 0.2 |
| `random` | +1.4 ± 3.0 | +1.2 ± 2.2 | +6.1 ± 2.4 ✗ | +8.6 ± 4.8 ✗ | +3.3 ± 1.7 ✗ | +0.2 ± 0.4 |
| `no_furnace_demand` (vs default weights) | -0.1 ± 1.3 | -0.3 ± 1.5 | +0.5 ± 2.7 | +4.9 ± 4.1 ✗ | +0.8 ± 0.9 | +0.1 ± 0.2 |
| `no_retrieval_access` (vs default weights) | -0.5 ± 1.3 | -0.3 ± 1.4 | +1.6 ± 2.9 | +6.5 ± 4.8 ✗ | +1.3 ± 1.4 | +0.3 ± 0.3 |
| `no_fifo_priority` (vs default weights) | -0.3 ± 1.2 | -0.9 ± 1.3 | +0.4 ± 1.7 | -1.9 ± 2.6 | -0.7 ± 1.2 | -0.0 ± 0.2 |
| `no_grade_consolidation` (vs default weights) | -0.6 ± 1.3 | -0.7 ± 1.4 | +6.8 ± 2.2 ✗ | +5.3 ± 4.2 ✗ | +0.7 ± 1.5 | +0.2 ± 0.3 |
| `no_space_utilization` (vs default weights) | +0.3 ± 0.4 | -0.1 ± 0.4 | +0.3 ± 1.6 | -0.5 ± 3.8 | +1.1 ± 1.4 | +0.0 ± 0.1 |
| `equal` (vs default weights) | +0.2 ± 0.4 | +0.0 ± 0.6 | +1.2 ± 2.3 | +0.1 ± 3.1 | +0.5 ± 1.2 | +0.0 ± 0.2 |

## Before / after the layout and pull-rule changes

`original` = layout, furnace-pull order and FIFO threshold before the changes; each `+change` row adds one change to it; `current` = all changes. Paired difference vs `original` (95% interval; ✓ / ✗ = better / worse).

- `original`: Layout, pull order and FIFO threshold before the changes
- `+bulk_dri`: Sponge iron stored as bulk piles (10 lots, no blocking, oldest lot first) instead of 3 slots
- `+split_quarantine`: Copper and stainless in separate quarantine bays (new BAY-C3)
- `+dedicated_d_zone`: D-1 only cast/pig iron, D-2 only turnings (steel scrap no longer uses Zone D)
- `+fifo_pulls`: Furnace pulls take the oldest pile first
- `+fifo_24h`: FIFO placement factor triggers at 24 h instead of 72 h
- `current`: All changes (current defaults)

| Config | Trucks turned away | Heats short of stock | Mixed-grade bays (%) | Rehandles / 100 lifts | FIFO-violating lifts (%) | Avg age when charged (h) | Avg gate wait (h) | Stock older than 72 h at end (t) |
|---|---|---|---|---|---|---|---|---|
| `original` (absolute) | 13.8 ± 2.9 | 3.8 ± 1.3 | 44.9 ± 5.4 | 39.7 ± 8.6 | 43.2 ± 4.6 | 9.3 ± 0.6 | 2.6 ± 0.5 | 19.6 ± 19.0 |
| `+bulk_dri` | -1.6 ± 0.7 ✓ | +0.0 ± 0.0 | +0.6 ± 0.2 ✗ | +0.1 ± 0.2 | -9.4 ± 2.2 ✓ | +0.3 ± 0.4 | -0.8 ± 0.2 ✓ | -6.0 ± 6.5 |
| `+split_quarantine` | -1.1 ± 0.4 ✓ | +0.0 ± 0.0 | -1.4 ± 0.6 ✓ | +0.0 ± 0.0 | +0.0 ± 0.0 | +0.0 ± 0.0 | -0.1 ± 0.0 ✓ | +0.0 ± 0.0 |
| `+dedicated_d_zone` | +3.9 ± 4.0 | +4.5 ± 3.0 ✗ | -0.5 ± 2.5 | +8.1 ± 5.8 ✗ | -1.9 ± 2.2 | +1.0 ± 0.5 | +1.6 ± 0.3 ✗ | +14.3 ± 13.5 ✗ |
| `+fifo_pulls` | +0.2 ± 0.7 | +0.3 ± 0.5 | -1.1 ± 1.7 | -0.7 ± 2.9 | -7.6 ± 1.6 ✓ | +0.1 ± 0.2 | -0.0 ± 0.1 | +0.9 ± 5.8 |
| `+fifo_24h` | -0.1 ± 0.3 | +0.1 ± 0.3 | -1.7 ± 1.5 ✓ | -1.5 ± 2.7 | +0.9 ± 0.8 ✗ | -0.0 ± 0.2 | +0.0 ± 0.1 | +3.0 ± 5.1 |
| `current` | -3.2 ± 0.8 ✓ | +0.2 ± 0.5 | -1.9 ± 1.6 ✓ | -0.3 ± 3.3 | -27.0 ± 1.9 ✓ | +1.6 ± 0.4 | -0.9 ± 0.2 ✓ | -11.2 ± 8.6 ✓ |

| `current` (absolute) | 10.6 ± 1.7 | 4.0 ± 1.4 | 43.0 ± 5.7 | 39.4 ± 8.0 | 16.2 ± 4.5 | 10.9 ± 0.9 | 1.6 ± 0.3 | 8.3 ± 0.9 |
|---|---|---|---|---|---|---|---|---|

## FIFO placement threshold

Current engine with the FIFO factor's aged-stock threshold varied.

| Metric | `fifo_12h` | `fifo_24h` | `fifo_48h` | `fifo_72h` |
|---|---|---|---|---|
| Hard-constraint violations | 0 | 0 | 0 | 0 |
| Trucks turned away | 10.8 ± 1.6 | **10.6 ± 1.7** | 11.0 ± 1.6 | 11.2 ± 1.5 |
| Avg gate wait (h) | **1.6 ± 0.3** | 1.6 ± 0.3 | 1.6 ± 0.3 | 1.6 ± 0.3 |
| Heats short of stock | **3.9 ± 1.1** | 4.0 ± 1.4 | 4.0 ± 1.2 | 4.2 ± 1.3 |
| Bays per grade | **1.5 ± 0.1** | 1.5 ± 0.1 | 1.5 ± 0.1 | 1.5 ± 0.1 |
| Mixed-grade bays (%) | **42.2 ± 5.8** | 43.0 ± 5.7 | 42.8 ± 5.0 | 42.6 ± 5.2 |
| Fill of occupied bays (%) | 76.2 ± 2.7 | **76.3 ± 2.7** | 76.2 ± 2.7 | 76.2 ± 2.7 |
| Rehandles / 100 lifts | 40.5 ± 7.3 | 39.4 ± 8.0 | **38.9 ± 7.6** | 39.1 ± 7.5 |
| FIFO-violating lifts (%) | 16.2 ± 3.9 | 16.2 ± 4.5 | **15.6 ± 3.6** | 15.8 ± 3.6 |
| Avg age when charged (h) | 10.8 ± 0.9 | 10.9 ± 0.9 | 10.9 ± 1.0 | 10.9 ± 1.1 |
| Stock older than 72 h at end (t) | 9.6 ± 2.7 | **8.3 ± 0.9** | 8.5 ± 1.2 | 8.6 ± 1.3 |
| Gate→bay m per t | 50.2 ± 1.6 | 50.2 ± 1.2 | 50.2 ± 1.4 | **50.0 ± 1.5** |
| Bay→furnace m per t | 50.5 ± 0.8 | **50.3 ± 0.8** | 50.3 ± 0.8 | 50.3 ± 0.7 |
| Decision time (ms) | 0.23 | 0.23 | 0.23 | 0.24 |

## What-if: deeper bays

Same scenarios with the current engine, but every slotted bay holds more batches (bulk piles, tonnage and volume limits unchanged). Shows whether trucks are turned away because of slot depth or because of tonnage.

| Metric | `engine` | `engine_4_slots` | `engine_5_slots` |
|---|---|---|---|
| Hard-constraint violations | 0 | 0 | 0 |
| Trucks turned away | 10.6 ± 1.7 | 9.9 ± 1.2 | **9.7 ± 1.1** |
| Avg gate wait (h) | 1.6 ± 0.3 | 1.1 ± 0.2 | **1.1 ± 0.1** |
| Heats short of stock | **4.0 ± 1.4** | 4.2 ± 1.2 | 4.1 ± 1.1 |
| Bays per grade | 1.5 ± 0.1 | 1.4 ± 0.1 | **1.4 ± 0.1** |
| Mixed-grade bays (%) | 43.0 ± 5.7 | 39.1 ± 4.9 | **38.5 ± 4.8** |
| Fill of occupied bays (%) | **76.3 ± 2.7** | 64.9 ± 3.4 | 58.2 ± 3.5 |
| Rehandles / 100 lifts | **39.4 ± 8.0** | 55.9 ± 13.0 | 57.1 ± 12.4 |
| FIFO-violating lifts (%) | 16.2 ± 4.5 | 14.6 ± 3.7 | **13.9 ± 4.1** |
| Avg age when charged (h) | 10.9 ± 0.9 | 10.5 ± 1.1 | 10.5 ± 1.1 |
| Stock older than 72 h at end (t) | **8.3 ± 0.9** | 10.0 ± 3.2 | 10.4 ± 3.5 |
| Gate→bay m per t | **50.2 ± 1.2** | 50.5 ± 1.6 | 50.6 ± 1.5 |
| Bay→furnace m per t | **50.3 ± 0.8** | 50.6 ± 0.8 | 50.9 ± 0.9 |
| Decision time (ms) | 0.24 | 0.27 | 0.28 |

## Weight sensitivity

Scoring without the strict fill-first tiers, removing one factor at a time (remaining weights renormalized). A factor whose removal changes nothing is not influencing decisions in this scenario.

| Metric | `default` | `no_furnace_demand` | `no_retrieval_access` | `no_fifo_priority` | `no_grade_consolidation` | `no_space_utilization` | `equal` |
|---|---|---|---|---|---|---|---|
| Hard-constraint violations | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Trucks turned away | 11.1 ± 2.8 | 10.9 ± 1.5 | 10.6 ± 2.2 | 10.7 ± 2.2 | **10.4 ± 2.1** | 11.3 ± 2.7 | 11.3 ± 2.7 |
| Avg gate wait (h) | 1.7 ± 0.3 | 1.7 ± 0.3 | 1.8 ± 0.3 | **1.6 ± 0.3** | 1.7 ± 0.2 | 1.7 ± 0.3 | 1.7 ± 0.4 |
| Heats short of stock | 4.7 ± 3.5 | 4.3 ± 1.7 | 4.3 ± 1.6 | **3.7 ± 1.6** | 4.0 ± 1.5 | 4.5 ± 3.6 | 4.7 ± 3.7 |
| Bays per grade | 1.5 ± 0.1 | 1.5 ± 0.1 | **1.4 ± 0.1** | 1.5 ± 0.1 | 1.6 ± 0.1 | 1.5 ± 0.1 | 1.5 ± 0.1 |
| Mixed-grade bays (%) | **43.2 ± 5.1** | 43.7 ± 7.2 | 44.8 ± 6.3 | 43.5 ± 6.0 | 49.9 ± 4.5 | 43.5 ± 5.5 | 44.4 ± 6.2 |
| Fill of occupied bays (%) | 76.6 ± 3.1 | 77.1 ± 2.9 | **78.0 ± 2.8** | 76.7 ± 3.2 | 77.2 ± 3.5 | 76.6 ± 2.9 | 76.4 ± 3.6 |
| Rehandles / 100 lifts | 39.9 ± 6.8 | 44.8 ± 8.3 | 46.4 ± 9.2 | **38.0 ± 6.3** | 45.2 ± 8.0 | 39.4 ± 8.3 | 40.0 ± 7.5 |
| FIFO-violating lifts (%) | 17.0 ± 2.5 | 17.8 ± 3.0 | 18.2 ± 2.6 | **16.3 ± 2.8** | 17.6 ± 3.1 | 18.0 ± 3.4 | 17.4 ± 4.0 |
| Avg age when charged (h) | 10.9 ± 1.0 | 11.0 ± 1.2 | 11.1 ± 0.9 | 10.8 ± 1.1 | 11.0 ± 0.9 | 10.9 ± 1.0 | 10.9 ± 1.1 |
| Stock older than 72 h at end (t) | 9.3 ± 3.0 | **8.5 ± 1.7** | 11.5 ± 3.9 | 9.4 ± 3.4 | 10.0 ± 3.1 | 9.7 ± 3.3 | 9.0 ± 3.9 |
| Gate→bay m per t | 51.0 ± 1.3 | **49.2 ± 1.7** | 51.7 ± 1.3 | 51.2 ± 1.4 | 51.6 ± 1.3 | 50.4 ± 1.3 | 51.1 ± 1.3 |
| Bay→furnace m per t | 50.1 ± 1.2 | 50.5 ± 0.8 | 50.3 ± 0.7 | 50.2 ± 1.0 | 49.9 ± 1.1 | 50.0 ± 1.1 | **49.9 ± 0.8** |
| Decision time (ms) | 0.23 | 0.23 | 0.23 | 0.24 | 0.23 | 0.23 | 0.23 |

