# Grading pipeline evaluation

- Synthetic images are procedural colour/texture patterns with random photographic conditions (exposure, white balance, blur, noise, zoom). Results show robustness of the heuristic classifier to imaging conditions, **not** accuracy on real gate photos. Run with `--data DIR` on labelled real photos for that.

## Classifier accuracy

| Source | Samples | Category acc. | Grade acc. | Abstained (low confidence) | Acc. when confident | Empty frames abstained |
|---|---|---|---|---|---|---|
| synthetic x1 photo(s) | 300 | 75.9% | 63.7% | 9.6% | 76.6% | 60% |
| synthetic x3 photo(s) | 300 | 90.0% | 75.2% | 15.2% | 94.3% | 80% |

### synthetic x1 photo(s): per category

| Category | Support | Precision | Recall |
|---|---|---|---|
| CAST_IRON | 30 | 0.81 | 0.73 |
| DRI | 30 | 0.73 | 0.83 |
| FERROUS_CARBON | 120 | 0.88 | 0.76 |
| NON_FERROUS_ALU | 30 | 0.70 | 0.77 |
| NON_FERROUS_COPPER | 30 | 0.55 | 0.80 |
| STAINLESS_STEEL | 30 | 0.69 | 0.67 |

Confusion (rows = true, columns = predicted):

| true \ predicted | CAST_IRON | DRI | FERROUS_CARBON | NON_FERROUS_ALU | NON_FERROUS_COPPER | STAINLESS_STEEL |
|---|---|---|---|---|---|---|
| CAST_IRON | 22 | 4 | 4 | 0 | 0 | 0 |
| DRI | 1 | 25 | 2 | 0 | 0 | 2 |
| FERROUS_CARBON | 4 | 5 | 91 | 0 | 20 | 0 |
| NON_FERROUS_ALU | 0 | 0 | 0 | 23 | 0 | 7 |
| NON_FERROUS_COPPER | 0 | 0 | 6 | 0 | 24 | 0 |
| STAINLESS_STEEL | 0 | 0 | 0 | 10 | 0 | 20 |

### synthetic x3 photo(s): per category

| Category | Support | Precision | Recall |
|---|---|---|---|
| CAST_IRON | 30 | 0.94 | 0.97 |
| DRI | 30 | 0.93 | 0.83 |
| FERROUS_CARBON | 120 | 0.94 | 0.94 |
| NON_FERROUS_ALU | 30 | 0.79 | 0.90 |
| NON_FERROUS_COPPER | 30 | 0.81 | 0.87 |
| STAINLESS_STEEL | 30 | 0.89 | 0.77 |

Confusion (rows = true, columns = predicted):

| true \ predicted | CAST_IRON | DRI | FERROUS_CARBON | NON_FERROUS_ALU | NON_FERROUS_COPPER | STAINLESS_STEEL |
|---|---|---|---|---|---|---|
| CAST_IRON | 29 | 1 | 0 | 0 | 0 | 0 |
| DRI | 2 | 25 | 3 | 0 | 0 | 0 |
| FERROUS_CARBON | 0 | 1 | 113 | 0 | 6 | 0 |
| NON_FERROUS_ALU | 0 | 0 | 0 | 27 | 0 | 3 |
| NON_FERROUS_COPPER | 0 | 0 | 4 | 0 | 26 | 0 |
| STAINLESS_STEEL | 0 | 0 | 0 | 7 | 0 | 23 |

## Gate decisions

Full audit (manifest + image) on perturbed synthetic loads; 'Correct' = share of loads that got the expected decision.

| Load | Expected | Correct (1 photo) | Correct (3 photos) | Outcomes (1 photo) | Outcomes (3 photos) |
|---|---|---|---|---|---|
| clean_hms | ACCEPT | 80% | 67% | ACCEPT 12, HOLD_FOR_INSPECTION 3 | ACCEPT 10, HOLD_FOR_INSPECTION 5 |
| rusty_hms | ACCEPT_WITH_CORRECTIONS | 60% | 40% | ACCEPT 3, ACCEPT_WITH_CORRECTIONS 9, HOLD_FOR_INSPECTION 3 | ACCEPT 1, ACCEPT_WITH_CORRECTIONS 6, HOLD_FOR_INSPECTION 8 |
| copper_in_hms | HOLD_FOR_INSPECTION | 53% | 100% | ACCEPT_WITH_CORRECTIONS 7, HOLD_FOR_INSPECTION 8 | HOLD_FOR_INSPECTION 15 |
| copper_wire | HOLD_FOR_INSPECTION | 80% | 100% | ACCEPT_WITH_CORRECTIONS 3, HOLD_FOR_INSPECTION 12 | HOLD_FOR_INSPECTION 15 |
| sponge_iron | ACCEPT | 67% | 40% | ACCEPT 10, HOLD_FOR_INSPECTION 5 | ACCEPT 6, HOLD_FOR_INSPECTION 9 |
| cast_iron | ACCEPT | 87% | 87% | ACCEPT 13, HOLD_FOR_INSPECTION 2 | ACCEPT 13, HOLD_FOR_INSPECTION 2 |
| empty_ground | HOLD_FOR_INSPECTION | 73% | 67% | ACCEPT_WITH_CORRECTIONS 4, HOLD_FOR_INSPECTION 11 | ACCEPT_WITH_CORRECTIONS 5, HOLD_FOR_INSPECTION 10 |

## Grading sanity checks

| Check | Result | Detail |
|---|---|---|
| Rust deduction grows with rust | pass | clean 1.06% vs rusty 8.00% |
| Net value <= gross value | pass | clean and rusty HMS loads |
| Spectrometer overrides chemistry | pass | source=spectrometer, P=0.021 |
| Low metallization lowers value and yield | pass | 84%: Rs 777,600, yield 0.8027; 92%: Rs 810,000, yield 0.8791 |
