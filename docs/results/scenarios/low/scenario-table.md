# Scenario: low

| Metric                         | run1    | run2    | run3    | Mean (min to max)            |
| ------------------------------ | ------- | ------- | ------- | ---------------------------- |
| jobs                           | 2       | 2       | 2       | 2 (2 to 2)                   |
| completed                      | 2       | 2       | 2       | 2 (2 to 2)                   |
| failed                         | 0       | 0       | 0       | 0 (0 to 0)                   |
| redeliveries                   | 0       | 0       | 0       | 0 (0 to 0)                   |
| peak_containers                | 2.0     | 2.0     | 2.0     | 2 (2 to 2)                   |
| throughput_jobs_per_min        | 1.35    | 0.59    | 0.44    | 0.79333 (0.44 to 1.35)       |
| job_s_p50                      | 71.4    | 178.1   | 239.6   | 163.033 (71.4 to 239.6)      |
| job_s_p95                      | 71.7    | 178.3   | 247.0   | 165.667 (71.7 to 247)        |
| queue_wait_s_p50               | 16.6    | 25.5    | 25.8    | 22.6333 (16.6 to 25.8)       |
| queue_wait_s_p95               | 16.7    | 25.9    | 25.9    | 22.8333 (16.7 to 25.9)       |
| worker_cpu_busy_pct            | 201.7   | 207.4   | 222.7   | 210.6 (201.7 to 222.7)       |
| worker_mem_peak_mib            | 1010    | 1034    | 1049    | 1031 (1010 to 1049)          |
| stack_cpu_cores_mean           | 1.99    | 2.6     | 3.12    | 2.57 (1.99 to 3.12)          |
| stack_cpu_cores_peak           | 4.92    | 5.16    | 5.39    | 5.15667 (4.92 to 5.39)       |
| stack_mem_peak_mib             | 2753    | 2822    | 2850    | 2808.33 (2753 to 2850)       |
| busy_worker_s                  | 143.1   | 356.4   | 486.5   | 328.667 (143.1 to 486.5)     |
| provisioned_worker_s           | 300.5   | 559.8   | 667.9   | 509.4 (300.5 to 667.9)       |
| cost_usd_busy_per_video        | 0.00196 | 0.00489 | 0.00667 | 0.00451 (0.00196 to 0.00667) |
| cost_usd_provisioned_per_video | 0.00412 | 0.00767 | 0.00916 | 0.00698 (0.00412 to 0.00916) |
| host_clock_ghz_mean            | 2.09    | 2.05    | 2.04    | 2.06 (2.04 to 2.09)          |
| viewers                        | 10      | 10      | 10      | 10 (10 to 10)                |
| viewer_requests_per_s          | 3.34    | 3.3     | 3.32    | 3.32 (3.3 to 3.34)           |
| viewer_segments                | 600     | 878     | 990     | 822.667 (600 to 990)         |
| viewer_segment_fetch_s_p95     | 0.551   | 0.717   | 0.807   | 0.69167 (0.551 to 0.807)     |
| viewer_late_segments           | 0       | 2       | 0       | 0.66667 (0 to 2)             |
| viewer_failures                | 0       | 0       | 0       | 0 (0 to 0)                   |
| viewer_cache_hit_pct           | 94.7    | 100.0   | 100.0   | 98.2333 (94.7 to 100)        |
| viewer_mbit_per_s              | 26.7    | 26.6    | 26.5    | 26.6 (26.5 to 26.7)          |
| viewers_cpu_mean_pct           | 4.6     | 5.7     | 9.7     | 6.66667 (4.6 to 9.7)         |
