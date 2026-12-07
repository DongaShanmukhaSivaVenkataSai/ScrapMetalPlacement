# Scheduling decision evaluation

- Seeds [0, 1, 2, 3, 4, 5, 6, 7, 8, 9]; one 24 h day per seed. Opening yard stock = `lean` 0.5 day, `normal` 1 day of furnace consumption (placed by the engine); the rest of the day's trucks arrive during the simulation run.
- Plans are built at 06:00 from the opening stock only (trucks still to arrive show up as outside material needed). Values are mean ± std over seeds; **bold** = best for that stock level.
- Off-spec risk: 300 Monte Carlo draws per heat; each charged pile's element content is lognormal around its grade average with CV C 20%, Mn 15%, S 25%, P 25%, Cu 30%, Sn 30%, Cr 30%, Ni 30% (sponge/pig iron: C 15%, Mn 10%, S 20%, P 15%, Cu 20%, Sn 20%, Cr 20%, Ni 20%). These CVs are assumptions; replace them with spectrometer spread.
- Simulation: the plan's heat start times run in the DES with the day's trucks arriving; the DES re-solves each recipe greedily on live stock at heat start (with the plan's safety margin).

## Stock: `lean`

| Metric | `greedy` | `day_optimal` | `no_stagger` | `margin_2.5` | `margin_5` | `margin_10` |
|---|---|---|---|---|---|---|
| Heats planned | 22.0 | 22.0 | 22.0 | 22.0 | 22.0 | 22.0 |
| Heats ready from yard stock | **9.0** | 0.0 | **9.0** | 7.4 ± 0.5 | 6.9 ± 0.3 | 5.6 ± 0.5 |
| Outside material needed (t) | 354.3 ± 7.7 | 354.5 ± 7.7 | 354.3 ± 7.7 | 351.8 ± 7.6 | 349.7 ± 7.7 | **344.9 ± 7.7** |
| First outside material needed (h) | **8.8** | 0.0 | 8.1 | 7.4 ± 0.5 | 7.0 ± 0.2 | 5.7 ± 0.8 |
| Charge cost (Rs / liquid t) | 34682.0 ± 12.8 | **34635.4 ± 10.9** | 34682.0 ± 12.8 | 34917.0 ± 19.3 | 35122.9 ± 12.1 | 35585.3 ± 14.7 |
| Gap to unlimited-stock ideal (%) | 1.1 | **0.9** | 1.1 | 1.8 ± 0.1 | 2.4 | 3.7 |
| Avg delay vs nominal (min) | 0.5 ± 0.1 | 0.9 ± 0.2 | 4.5 ± 0.1 | **0.5** | **0.5** | **0.5** |
| Furnace busy (%) | 85.7 ± 0.1 | 86.1 ± 0.1 | 85.7 ± 0.1 | 85.6 ± 0.1 | 85.0 ± 0.1 | 85.0 ± 0.1 |
| Crane utilisation (%) | 12.4 ± 0.2 | 15.1 ± 0.5 | 13.1 ± 0.2 | 12.0 ± 0.1 | 11.0 ± 0.2 | 11.2 ± 0.1 |
| Min chemistry headroom (%) | 0.1 | 0.1 | 0.1 | 2.6 | 5.1 | **10.1** |
| Avg P(off spec) per heat (%) | 54.1 ± 0.5 | 53.6 ± 0.5 | 54.0 ± 0.6 | 44.5 ± 0.4 | 34.8 ± 0.7 | **18.9 ± 0.4** |
| Expected off-spec heats / day | 11.9 ± 0.1 | 11.8 ± 0.1 | 11.9 ± 0.1 | 9.8 ± 0.1 | 7.7 ± 0.1 | **4.2 ± 0.1** |
| Simulation: heats tapped | **21.7 ± 0.5** | **21.7 ± 0.5** | 21.3 ± 0.9 | 21.2 ± 1.1 | 19.2 ± 1.6 | 16.5 ± 0.8 |
| Simulation: heats cancelled | **0.3 ± 0.5** | **0.3 ± 0.5** | 0.7 ± 0.9 | 0.8 ± 1.1 | 2.8 ± 1.6 | 5.5 ± 0.8 |
| Simulation: start slip (min) | 3.0 ± 3.8 | **2.9 ± 3.7** | 4.2 ± 6.7 | 8.6 ± 6.8 | 12.1 ± 8.3 | 14.3 ± 7.9 |
| Limits within 2% (heats) | P 220, S+P 106 | P 220, S+P 100 | P 220, S+P 106 | - | - | - |

Paired difference vs `greedy` (lean stock, 95% interval; ✓ / ✗ = better / worse):

| Config | Outside material needed (t) | First outside material needed (h) | Charge cost (Rs / liquid t) | Expected off-spec heats / day | Avg delay vs nominal (min) | Simulation: heats cancelled |
|---|---|---|---|---|---|---|
| `day_optimal` | +0.2 ± 0.0 ✗ | -8.8 ± 0.0 ✗ | -46.5 ± 3.2 ✓ | -0.1 ± 0.1 ✓ | +0.3 ± 0.1 ✗ | +0.0 ± 0.0 |
| `no_stagger` | +0.0 ± 0.0 | -0.6 ± 0.0 ✗ | +0.0 ± 0.0 | -0.0 ± 0.0 | +4.0 ± 0.1 ✗ | +0.4 ± 0.3 ✗ |
| `margin_2.5` | -2.5 ± 0.0 ✓ | -1.3 ± 0.3 ✗ | +235.0 ± 6.2 ✗ | -2.1 ± 0.1 ✓ | -0.0 ± 0.0 | +0.5 ± 0.5 |
| `margin_5` | -4.6 ± 0.0 ✓ | -1.8 ± 0.1 ✗ | +440.9 ± 6.3 ✗ | -4.2 ± 0.1 ✓ | -0.0 ± 0.0 | +2.5 ± 0.9 ✗ |
| `margin_10` | -9.4 ± 0.0 ✓ | -3.1 ± 0.5 ✗ | +903.4 ± 4.9 ✗ | -7.8 ± 0.1 ✓ | -0.0 ± 0.0 | +5.2 ± 0.5 ✗ |

## Stock: `normal`

| Metric | `greedy` | `day_optimal` | `no_stagger` | `margin_2.5` | `margin_5` | `margin_10` |
|---|---|---|---|---|---|---|
| Heats planned | 22.0 | 22.0 | 22.0 | 22.0 | 22.0 | 22.0 |
| Heats ready from yard stock | **15.2 ± 1.1** | 5.8 ± 3.7 | 15.1 ± 1.2 | 13.6 ± 1.0 | 11.5 ± 0.8 | 9.3 ± 0.6 |
| Outside material needed (t) | 119.7 ± 15.8 | 119.9 ± 15.6 | 119.6 ± 15.8 | 117.7 ± 15.7 | **117.6 ± 13.5** | 137.8 ± 10.2 |
| First outside material needed (h) | **16.3 ± 0.4** | 0.4 ± 0.5 | 14.9 ± 0.8 | 14.3 ± 1.8 | 12.0 ± 0.4 | 9.6 ± 1.2 |
| Charge cost (Rs / liquid t) | 34806.5 ± 70.3 | **34687.9 ± 89.0** | 34801.3 ± 76.4 | 35086.8 ± 95.1 | 35372.8 ± 100.1 | 35857.7 ± 102.5 |
| Gap to unlimited-stock ideal (%) | 1.4 ± 0.2 | **1.1 ± 0.3** | 1.4 ± 0.2 | 2.3 ± 0.3 | 3.1 ± 0.3 | 4.5 ± 0.3 |
| Avg delay vs nominal (min) | 0.4 ± 0.1 | 0.8 ± 0.2 | 4.6 ± 0.3 | 0.6 ± 0.1 | 0.4 | **0.3 ± 0.1** |
| Furnace busy (%) | 85.5 ± 0.1 | 85.8 ± 0.1 | 85.7 ± 0.1 | 85.5 ± 0.1 | 85.2 ± 0.1 | 85.2 ± 0.1 |
| Crane utilisation (%) | 12.3 ± 0.3 | 13.6 ± 0.4 | 12.9 ± 0.2 | 12.5 ± 0.3 | 11.6 ± 0.2 | 11.4 ± 0.3 |
| Min chemistry headroom (%) | 0.1 | 0.1 | 0.1 | 2.6 | 5.1 | **10.1** |
| Avg P(off spec) per heat (%) | 53.4 ± 0.5 | 54.1 ± 0.4 | 53.4 ± 0.6 | 45.4 ± 0.6 | 36.2 ± 0.8 | **22.8 ± 0.8** |
| Expected off-spec heats / day | 11.8 ± 0.1 | 11.9 ± 0.1 | 11.7 ± 0.1 | 10.0 ± 0.1 | 8.0 ± 0.2 | **5.0 ± 0.2** |
| Simulation: heats tapped | **22.0** | **22.0** | **22.0** | **22.0** | 21.7 ± 0.5 | 18.7 ± 2.5 |
| Simulation: heats cancelled | **0.0** | **0.0** | **0.0** | **0.0** | 0.3 ± 0.5 | 3.3 ± 2.5 |
| Simulation: start slip (min) | **0.0** | **0.0** | **0.0** | 0.1 ± 0.4 | 1.4 ± 3.7 | 8.0 ± 6.5 |
| Limits within 2% (heats) | P 198, S+P 103 | P 220, S+P 100 | P 196, S+P 103 | - | - | - |

Paired difference vs `greedy` (normal stock, 95% interval; ✓ / ✗ = better / worse):

| Config | Outside material needed (t) | First outside material needed (h) | Charge cost (Rs / liquid t) | Expected off-spec heats / day | Avg delay vs nominal (min) | Simulation: heats cancelled |
|---|---|---|---|---|---|---|
| `day_optimal` | +0.2 ± 0.1 ✗ | -15.9 ± 0.3 ✗ | -118.6 ± 29.3 ✓ | +0.1 ± 0.1 ✗ | +0.3 ± 0.1 ✗ | +0.0 ± 0.0 |
| `no_stagger` | -0.1 ± 0.1 | -1.4 ± 0.3 ✗ | -5.2 ± 15.8 | -0.0 ± 0.0 | +4.2 ± 0.2 ✗ | +0.0 ± 0.0 |
| `margin_2.5` | -2.0 ± 0.1 ✓ | -2.0 ± 0.9 ✗ | +280.3 ± 31.8 ✗ | -1.8 ± 0.1 ✓ | +0.1 ± 0.1 ✗ | +0.0 ± 0.0 |
| `margin_5` | -2.1 ± 3.1 | -4.2 ± 0.2 ✗ | +566.2 ± 37.5 ✗ | -3.8 ± 0.1 ✓ | -0.1 ± 0.1 | +0.3 ± 0.3 ✗ |
| `margin_10` | +18.1 ± 6.0 ✗ | -6.7 ± 0.6 ✗ | +1051.1 ± 36.0 ✗ | -6.7 ± 0.1 ✓ | -0.1 ± 0.1 ✓ | +3.3 ± 1.6 ✗ |

## Configurations

- `greedy`: Current: each heat takes the cheapest in-spec charge left
- `day_optimal`: One LP shares the day's stock across furnaces; equal slices per heat
- `no_stagger`: Greedy, all furnaces start together
- `margin_2.5`: Greedy, aim 2.5% inside every limit
- `margin_5`: Greedy, aim 5% inside every limit
- `margin_10`: Greedy, aim 10% inside every limit

