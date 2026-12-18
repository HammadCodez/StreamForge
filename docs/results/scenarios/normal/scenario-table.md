# Scenario: normal

| Metric                         | run1    | run2    | run3    | Mean (min to max)            |
| ------------------------------ | ------- | ------- | ------- | ---------------------------- |
| jobs                           | 10      | 10      | 10      | 10 (10 to 10)                |
| completed                      | 10      | 10      | 10      | 10 (10 to 10)                |
| failed                         | 0       | 0       | 0       | 0 (0 to 0)                   |
| redeliveries                   | 2       | 0       | 0       | 0.66667 (0 to 2)             |
| peak_containers                | 3.0     | 3.0     | 3.0     | 3 (3 to 3)                   |
| throughput_jobs_per_min        | 0.41    | 1.9     | 0.57    | 0.96 (0.41 to 1.9)           |
| job_s_p50                      | 135.3   | 53.1    | 211.4   | 133.267 (53.1 to 211.4)      |
| job_s_p95                      | 595.3   | 69.1    | 602.0   | 422.133 (69.1 to 602)        |
| queue_wait_s_p50               | 1030.4  | 0.2     | 127.6   | 386.067 (0.2 to 1030.4)      |
| queue_wait_s_p95               | 1096.6  | 18.8    | 689.6   | 601.667 (18.8 to 1096.6)     |
| worker_cpu_busy_pct            | 175.8   | 197.2   | 169.6   | 180.867 (169.6 to 197.2)     |
| worker_mem_peak_mib            | 1097    | 1057    | 1133    | 1095.67 (1057 to 1133)       |
| stack_cpu_cores_mean           | 3.98    | 2.86    | 3.73    | 3.52333 (2.86 to 3.98)       |
| stack_cpu_cores_peak           | 6.06    | 4.97    | 5.68    | 5.57 (4.97 to 6.06)          |
| stack_mem_peak_mib             | 3609    | 2949    | 3510    | 3356 (2949 to 3609)          |
| busy_worker_s                  | 2860.5  | 545.4   | 2879.2  | 2095.03 (545.4 to 2879.2)    |
| provisioned_worker_s           | 4452.8  | 848.3   | 3167.3  | 2822.8 (848.3 to 4452.8)     |
| cost_usd_busy_per_video        | 0.00784 | 0.0015  | 0.00789 | 0.00574 (0.0015 to 0.00789)  |
| cost_usd_provisioned_per_video | 0.01221 | 0.00233 | 0.00868 | 0.00774 (0.00233 to 0.01221) |
| host_clock_ghz_mean            | 2.04    | 2.03    | 2.03    | 2.03333 (2.03 to 2.04)       |
| viewers                        | 50      | 50      | 50      | 50 (50 to 50)                |
| viewer_requests_per_s          | 16.3    | 16.71   | 16.31   | 16.44 (16.3 to 16.71)        |
| viewer_segments                | 21606   | 5705    | 15442   | 14251 (5705 to 21606)        |
| viewer_segment_fetch_s_p95     | 1.107   | 0.061   | 1.332   | 0.83333 (0.061 to 1.332)     |
| viewer_late_segments           | 198     | 0       | 166     | 121.333 (0 to 198)           |
| viewer_failures                | 0       | 0       | 0       | 0 (0 to 0)                   |
| viewer_cache_hit_pct           | 99.8    | 100.0   | 100.0   | 99.9333 (99.8 to 100)        |
| viewer_mbit_per_s              | 121.5   | 123.4   | 121.7   | 122.2 (121.5 to 123.4)       |
| viewers_cpu_mean_pct           | 15.8    | 9.8     | 16.1    | 13.9 (9.8 to 16.1)           |
