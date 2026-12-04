# Results

| File | What it is |
|---|---|
| `20261130T150919Z_heldout_...gemini` | Accuracy on 20 held-out applications, 3 runs (Gemini) |
| `20261202T202017Z_combined_...gemini` | Accuracy on 100 harder applications, with hidden instructions in 36 of them (Gemini) |
| `20261202T08...stress-new`, `20261202T19...stress-injection` | The two halves of that run |
| `20261204T061528Z_long_...gemini` | 10 applications with 4 versions each (Gemini) |
| `20261204T063202Z_scans_...gemini` | 10 scanned applications, first run: 18 of 20 reviews right (Gemini) |
| `20261204T065823Z_scans_...gemini` | The same, after fixing the text-reading setting: 20 of 20 (Gemini) |
| `20261204T193840Z_realistic_...gemini` | 20 applications built on public sample documents: 12 reviews right, 8 timed out (Gemini) |
| `20261204T213330Z_public_bills_...gemini` | 10 more applications, built on published sample bills and statements: 7 reviews right, 2 left for a person, 1 false alarm (Gemini) |
| `..._ocr_check` | How well the scans are read, without any AI model |
| `20261130T085618Z_heldout_fake`, `20261202T081809Z_combined_fake` | The same applications with the rule-based stand-in, for comparison |
| `20261204T000311Z_failures` | 12 failure tests on the cloud VM |
| `20261204T001056Z_demo_check_gcp-vm-gemini` | The demo on the cloud VM with Gemini |
| `20261204T011806Z_load`, `20261204T050601Z_load` (and charts) | Load tests on the cloud VM |
| `20261204T053414Z_load` | Load test with real Gemini |
| `20261204T091003Z_load` | Crash test on a laptop: 500 reviews while a worker was killed every 5 seconds (21 in all), with the stand-in |

The date and time at the start of each name are in UTC. Earlier trial runs are in `earlier_runs/`.
