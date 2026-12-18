# Economic validation: generated summary

Written by `loadtest/economics.py` from `economics.json`. Do not edit by hand.

## Reference (A1, A2)

- Worker price (A2 §5.1, Fargate 2 vCPU / 4 GB): $0.0987 per hour.
- A2 effort: 9.0 worker-minutes per 15-minute video. Fed back into this script it gives compute $0.0148 per video, month $2282.23, profit $909.77 (A2 Table 3: compute $118.49, profit $909.72).
- A2 infrastructure cost per video $0.229, total $0.285, price to the customer $0.399. A1 cost per video $0.085.

## Measured effort (single jobs, idle queue)

- Fixed cost per job: 6.9 s. Cost per source second: 5.142 worker-seconds (A2 assumed 0.6).
- Per run pair: [3.809, 3.781, 7.835] worker-seconds per source second.

## A2's normal month with the measured effort

- **Fastest pair:** 56.83 worker-minutes per 15-minute video (6.31 x A2); compute $0.0935 per video; total cost $0.364 per video; A2 normal month cost $2911.63, profit $280.37 (8.8 % margin).
- **Fitted over all runs:** 77.24 worker-minutes per 15-minute video (8.58 x A2); compute $0.1271 per video; total cost $0.3975 per video; A2 normal month cost $3180.25, profit $11.75 (0.4 % margin).
- **Slowest pair:** 117.63 worker-minutes per 15-minute video (13.07 x A2); compute $0.1935 per video; total cost $0.464 per video; A2 normal month cost $3711.86, profit $-519.86 (-16.3 % margin).

## Scenario runs, 10 s clips under load (literal, not used for the month)

- **low:** 16.272 busy worker-seconds per source second (runs [7.085, 17.645, 24.086]).
- **normal:** 20.744 busy worker-seconds per source second (runs [28.324, 5.4, 28.509]).
- **peak:** 26.903 busy worker-seconds per source second (runs [19.871, 38.762, 22.077]).
