# Scenario: peak

| Metric                         | run1    | run2    | run3    | Mean (min to max)            |
| ------------------------------ | ------- | ------- | ------- | ---------------------------- |
| jobs                           | 40      | 40      | 40      | 40 (40 to 40)                |
| completed                      | 40      | 40      | 40      | 40 (40 to 40)                |
| failed                         | 0       | 0       | 0       | 0 (0 to 0)                   |
| redeliveries                   | 0       | 0       | 0       | 0 (0 to 0)                   |
| peak_containers                | 3.0     | 3.0     | 3.0     | 3 (3 to 3)                   |
| throughput_jobs_per_min        | 0.87    | 0.45    | 0.8     | 0.70667 (0.45 to 0.87)       |
| job_s_p50                      | 182.4   | 397.1   | 191.1   | 256.867 (182.4 to 397.1)     |
| job_s_p95                      | 341.8   | 435.6   | 406.0   | 394.467 (341.8 to 435.6)     |
| queue_wait_s_p50               | 1106.1  | 2343.3  | 2154.5  | 1867.97 (1106.1 to 2343.3)   |
| queue_wait_s_p95               | 2293.7  | 4738.4  | 2732.8  | 3254.97 (2293.7 to 4738.4)   |
| worker_cpu_busy_pct            | 167.8   | 168.1   | 170.0   | 168.633 (167.8 to 170)       |
| worker_mem_peak_mib            | 1153    | 1097    | 1086    | 1112 (1086 to 1153)          |
| stack_cpu_cores_mean           | 4.35    | 4.28    | 4.35    | 4.32667 (4.28 to 4.35)       |
| stack_cpu_cores_peak           | 5.87    | 5.91    | 5.93    | 5.90333 (5.87 to 5.93)       |
| stack_mem_peak_mib             | 3648    | 3622    | 3643    | 3637.67 (3622 to 3648)       |
| busy_worker_s                  | 8027.4  | 15658.8 | 8918.4  | 10868.2 (8027.4 to 15658.8)  |
| provisioned_worker_s           | 8344.9  | 15937.1 | 9199.1  | 11160.4 (8344.9 to 15937.1)  |
| cost_usd_busy_per_video        | 0.0055  | 0.01073 | 0.00611 | 0.00745 (0.0055 to 0.01073)  |
| cost_usd_provisioned_per_video | 0.00572 | 0.01092 | 0.00631 | 0.00765 (0.00572 to 0.01092) |
| host_clock_ghz_mean            | 2.01    | 2.03    | 2.02    | 2.02 (2.01 to 2.03)          |
| viewers                        | 200     | 200     | 200     | 200 (200 to 200)             |
| viewer_requests_per_s          | 63.99   | 60.04   | 60.95   | 61.66 (60.04 to 63.99)       |
| viewer_segments                | 146939  | 261002  | 152757  | 186899 (146939 to 261002)    |
| viewer_segment_fetch_s_p95     | 1.716   | 3.245   | 2.919   | 2.62667 (1.716 to 3.245)     |
| viewer_late_segments           | 1743    | 10808   | 5052    | 5867.67 (1743 to 10808)      |
| viewer_failures                | 0       | 0       | 0       | 0 (0 to 0)                   |
| viewer_cache_hit_pct           | 100.0   | 100.0   | 100.0   | 100 (100 to 100)             |
| viewer_mbit_per_s              | 467.9   | 439.3   | 445.7   | 450.967 (439.3 to 467.9)     |
| viewers_cpu_mean_pct           | 39.0    | 49.6    | 41.1    | 43.2333 (39 to 49.6)         |
