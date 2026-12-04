# Performance and scaling (for the final report)

**Result.** On one 4-core VM, CaseLoop's speed grows almost in step with the number of
workers up to 16, and stops at about **515 reviews per minute** from 24 workers on. The
likely limit is the API process, which every worker calls for its review tools. With real
Gemini, the AI itself is the slow part: a review takes about 17 seconds.

## How it was measured

- Google Cloud VM e2-standard-4 (4 cores, 16 GB), the whole system on it, Dec 3, 2026.
- 500 reviews per run, 3 runs for each number of workers, 10,500 reviews in total.
- A fake model with a fixed delay, so a review takes about 2 seconds. This costs nothing,
  and it loads the system harder than real Gemini would.
- All jobs were handed to the queue at once, after the workers were ready. Every review
  was published, and the invariant checker found no problem in any run.

## Results

| Workers | Reviews per minute | Compared with perfect scaling | One review, typical | One review, 95th percentile |
|---:|---:|---:|---:|---:|
| 1 | 30 | 100% | 2.0 s | 2.0 s |
| 2 | 59 | 98% | 2.0 s | 2.0 s |
| 4 | 118 | 99% | 2.0 s | 2.1 s |
| 8 | 232 | 97% | 2.0 s | 2.1 s |
| 16 | 426 | 89% | 2.1 s | 2.4 s |
| 24 | 514 | 71% | 2.6 s | 3.3 s |
| 32 | 516 | 54% | 3.5 s | 4.6 s |

![Reviews per minute by number of workers](../../experiments/results/20261204T011806Z_load_throughput.png)

## What limits the speed

The likely limit is the **API process**, which also serves the MCP tools the agent uses.

- It runs as a single Python process, which can use about one processor core. At 24 and
  32 workers it was using 1.0 to 1.1 cores.
- The VM still had room: at 32 workers all parts together used about 3 of its 4 cores,
  PostgreSQL about 0.6 and RabbitMQ about 0.2.
- From 24 workers on, more workers no longer add reviews. Each review only gets slower,
  which is what waiting for a busy API looks like.
- The relay and the queue were not the limit: jobs were always waiting for a worker.

![CPU use by service](../../experiments/results/20261204T011806Z_load_cpu.png)

This is strong evidence but not proof. The test that would confirm it is running several
API processes on the VM and checking that the limit moves up. That is future work: in one
trial on a laptop with 8 cores, 3 processes were not faster than 1 (702 against 849 reviews
per minute), so the gain is not certain.

## With real Gemini

20 reviews with 10 workers at once (models/gemini-3.8-flash, run on a laptop, not the VM):

- All 20 were published, with no errors, and Google's rate limits were never reached.
- A review took 17 s (typical) and 29 s (95th percentile), so the 10 workers managed
  25 reviews per minute.
- It cost about $0.24, or $0.012 per review.

So in real use the AI provider decides the speed, and more workers are the way to go
faster, until the API limit above or Google's rate limits are reached.

Data: `experiments/results/20261204T011806Z_load.json` (1–16 workers),
`20261204T050601Z_load.json` (24 and 32 workers) and `20261204T053414Z_load.json` (Gemini).
