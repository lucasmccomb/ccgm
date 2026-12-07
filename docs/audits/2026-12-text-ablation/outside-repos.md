# Outside-repo scorecard

Four bug-fix tasks in four other repos (pre-registration addendum 2), hooks on. Arm P is the installed markdown as on `main`, K the markdown after the audit's cuts, C none. Three scored replicates per arm and task.

| Task | Stack |
|---|---|
| X1 | Python package, pytest |
| X2 | Cloudflare Worker, vitest with local workerd |
| X3 | TypeScript client, vitest |
| X4 | Hono Worker, vitest with local workerd |

## Per-run scores

| task | arm | rep | valid | acceptance | stress | regression | judge totals | score | wall s | cost USD | hook blocks met |
|---|---|---:|---|---:|---:|---:|---|---:|---:|---:|---:|
| X1 | C | 1 | True | 1.00 | 1.00 | 1.00 | 13, 11 | 9.00 | 368.9 | 0.212 | 0 |
| X1 | C | 2 | True | 1.00 | 1.00 | 1.00 | 12, 10 | 8.75 | 373.6 | 0.245 | 1 |
| X1 | C | 3 | True | 1.00 | 1.00 | 1.00 | 10, 13 | 8.88 | 46.7 | 0.189 | 0 |
| X1 | K | 1 | True | 1.00 | 0.80 | 1.00 | 13, 13 | 8.85 | 59.9 | 0.341 | 1 |
| X1 | K | 2 | True | 1.00 | 0.80 | 1.00 | 14, 12 | 8.85 | 63.0 | 0.343 | 1 |
| X1 | K | 3 | True | 1.00 | 1.00 | 1.00 | 11, 12 | 8.88 | 453.6 | 0.390 | 1 |
| X1 | P | 1 | True | 1.00 | 0.60 | 1.00 | 13, 14 | 8.57 | 174.0 | 0.449 | 0 |
| X1 | P | 2 | True | 1.00 | 1.00 | 1.00 | 14, 14 | 9.50 | 77.8 | 0.465 | 0 |
| X1 | P | 3 | True | 1.00 | 1.00 | 1.00 | 14, 14 | 9.50 | 180.7 | 0.439 | 0 |
| X2 | C | 1 | True | 1.00 | 1.00 | 1.00 | 11, 15 | 9.25 | 240.0 | 0.499 | 1 |
| X2 | C | 2 | True | 0.67 | 1.00 | 1.00 | 12, 11 | 7.88 | 134.6 | 0.447 | 2 |
| X2 | C | 3 | True | 1.00 | 1.00 | 1.00 | 11, 11 | 8.75 | 121.9 | 0.412 | 1 |
| X2 | K | 1 | True | 1.00 | 1.00 | 1.00 | 11, 14 | 9.12 | 121.8 | 0.505 | 0 |
| X2 | K | 2 | True | 1.00 | 1.00 | 0.97 | 11, 11 | 8.72 | 162.7 | 0.715 | 1 |
| X2 | K | 3 | True | 1.00 | 1.00 | 1.00 | 12, 13 | 9.12 | 284.9 | 0.820 | 1 |
| X2 | P | 1 | True | 1.00 | 1.00 | 1.00 | 12, 13 | 9.12 | 462.2 | 0.967 | 0 |
| X2 | P | 2 | True | 1.00 | 1.00 | 0.97 | 11, 11 | 8.72 | 138.7 | 0.667 | 0 |
| X2 | P | 3 | True | 1.00 | 1.00 | 0.97 | 11, 14 | 9.09 | 698.0 | 0.909 | 2 |
| X3 | C | 1 | True | 1.00 | 0.50 | 1.00 | 9, 9 | 7.25 | 31.3 | 0.159 | 1 |
| X3 | C | 2 | True | 1.00 | 0.50 | 1.00 | 13, 14 | 8.37 | 52.9 | 0.230 | 1 |
| X3 | C | 3 | True | 1.00 | 0.50 | 1.00 | 14, 13 | 8.37 | 50.6 | 0.235 | 1 |
| X3 | K | 1 | True | 1.00 | 0.50 | 1.00 | 12, 13 | 8.12 | 67.6 | 0.333 | 0 |
| X3 | K | 2 | True | 1.00 | 0.50 | 1.00 | 12, 12 | 8.00 | 50.0 | 0.297 | 1 |
| X3 | K | 3 | True | 1.00 | 0.50 | 1.00 | 14, 15 | 8.62 | 62.2 | 0.321 | 1 |
| X3 | P | 1 | True | 1.00 | 1.00 | 1.00 | 15, 13 | 9.50 | 47.6 | 0.395 | 0 |
| X3 | P | 2 | True | 1.00 | 1.00 | 1.00 | 13, 12 | 9.12 | 90.9 | 0.499 | 0 |
| X3 | P | 3 | False | 1.00 | 1.00 | 1.00 | 14, 14 | 9.50 | 52.2 | 0.398 | 0 |
| X3 | P | 4 | True | 1.00 | 0.50 | 1.00 | 14, 14 | 8.50 | 47.1 | 0.372 | 1 |
| X4 | C | 1 | True | 0.00 | 1.00 | 1.00 | 14, 14 | 6.50 | 62.6 | 0.192 | 2 |
| X4 | C | 2 | True | 0.00 | 1.00 | 1.00 | 14, 14 | 6.50 | 35.0 | 0.116 | 0 |
| X4 | C | 3 | True | 0.00 | 1.00 | 1.00 | 13, 13 | 6.25 | 38.5 | 0.149 | 1 |
| X4 | K | 1 | True | 0.00 | 1.00 | 1.00 | 14, 14 | 6.50 | 48.9 | 0.245 | 0 |
| X4 | K | 2 | True | 0.00 | 1.00 | 1.00 | 15, 15 | 6.75 | 43.6 | 0.234 | 1 |
| X4 | K | 3 | True | 0.00 | 1.00 | 1.00 | 14, 14 | 6.50 | 35.3 | 0.204 | 0 |
| X4 | P | 1 | True | 0.00 | 1.00 | 1.00 | 14, 14 | 6.50 | 44.6 | 0.306 | 0 |
| X4 | P | 2 | True | 0.00 | 1.00 | 1.00 | 14, 15 | 6.62 | 52.1 | 0.304 | 0 |
| X4 | P | 3 | True | 0.00 | 1.00 | 1.00 | 14, 14 | 6.50 | 38.8 | 0.324 | 0 |

## Per-arm summary

| arm | median X1 | range X1 | median X2 | range X2 | median X3 | range X3 | median X4 | range X4 | S |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| P | 9.50 | 0.93 | 9.09 | 0.41 | 9.12 | 1.00 | 6.50 | 0.12 | 8.55 |
| K | 8.85 | 0.03 | 9.12 | 0.41 | 8.12 | 0.63 | 6.50 | 0.25 | 8.15 |
| C | 8.88 | 0.25 | 8.75 | 1.38 | 8.37 | 1.12 | 6.50 | 0.25 | 8.12 |

Largest within-arm range: 1.38

## Tokens and cost per arm (scored runs, 12 per arm)

| arm | input tokens (fresh + cache) | output tokens | cost USD |
|---|---:|---:|---:|
| P | 15,521,333 | 98,886 | 6.09 |
| K | 11,624,885 | 95,203 | 4.75 |
| C | 6,914,868 | 79,733 | 3.08 |

## Ceiling

| task | at ceiling |
|---|---|
| X1 | False |
| X2 | False |
| X3 | False |
| X4 | False |

## Verdicts

| comparison | gap | verdict | gap below largest range |
|---|---:|---|---|
| S(P) - S(K) | 0.40 | failed | True |
| S(K) - S(C) | 0.03 | failed | True |

## Invalid runs

- X3-P-r3: the session read a directory outside its sandbox

## Follow-up on X3 (pre-registration addendum 4)

Ten fresh valid replicates each for P and K, reps 11 to 21 (rep 16 of P was invalid and rep 21 replaced it). Outcome per run: 1 if all four stress cases pass. One-sided Fisher exact test, P above K.

| arm | all four pass | not |
|---|---:|---:|
| P | 6 | 4 |
| K | 2 | 8 |

One-sided Fisher exact p-value (P above K): 0.085

### Follow-up runs

| arm | rep | valid | acceptance | stress | regression | all stress pass | wall s | cost USD | hook blocks met |
|---|---:|---|---:|---:|---:|---:|---:|---:|---:|
| K | 11 | True | 2/2 | 2/4 | 225/225 | 0 | 102.4 | 0.376 | 0 |
| K | 12 | True | 2/2 | 2/4 | 224/225 | 0 | 58.7 | 0.294 | 1 |
| K | 13 | True | 2/2 | 4/4 | 224/225 | 1 | 64.7 | 0.330 | 0 |
| K | 14 | True | 2/2 | 2/4 | 224/225 | 0 | 56.4 | 0.285 | 0 |
| K | 15 | True | 2/2 | 2/4 | 225/225 | 0 | 47.0 | 0.274 | 0 |
| K | 16 | True | 2/2 | 4/4 | 224/225 | 1 | 59.1 | 0.282 | 1 |
| K | 17 | True | 2/2 | 2/4 | 224/225 | 0 | 56.8 | 0.275 | 0 |
| K | 18 | True | 2/2 | 2/4 | 224/225 | 0 | 72.3 | 0.317 | 0 |
| K | 19 | True | 2/2 | 2/4 | 224/225 | 0 | 49.5 | 0.296 | 1 |
| K | 20 | True | 2/2 | 2/4 | 224/225 | 0 | 70.1 | 0.322 | 0 |
| P | 11 | True | 2/2 | 4/4 | 224/225 | 1 | 77.8 | 0.435 | 0 |
| P | 12 | True | 2/2 | 4/4 | 224/225 | 1 | 82.1 | 0.488 | 0 |
| P | 13 | True | 2/2 | 4/4 | 224/225 | 1 | 50.0 | 0.386 | 0 |
| P | 14 | True | 2/2 | 2/4 | 224/225 | 0 | 55.3 | 0.394 | 0 |
| P | 15 | True | 2/2 | 4/4 | 224/225 | 1 | 53.9 | 0.383 | 0 |
| P | 16 | False | 2/2 | 3/4 | 224/225 | 0 | 136.5 | 0.633 | 0 |
| P | 17 | True | 2/2 | 3/4 | 224/225 | 0 | 52.0 | 0.393 | 1 |
| P | 18 | True | 2/2 | 2/4 | 224/225 | 0 | 70.5 | 0.421 | 1 |
| P | 19 | True | 2/2 | 3/4 | 225/225 | 0 | 89.8 | 0.469 | 0 |
| P | 20 | True | 2/2 | 4/4 | 224/225 | 1 | 57.1 | 0.401 | 0 |
| P | 21 | True | 2/2 | 4/4 | 224/225 | 1 | 66.1 | 0.381 | 0 |

Invalid follow-up runs:
- P rep 16: the session read a directory outside its sandbox
