# Cost (for the final report)

Prices checked Dec 3, 2026, on-demand, region us-central1. They change, so the report
should give the date.

## Cloud (the single VM)

| Item | Price | Per month if always on |
|---|---|---|
| VM e2-standard-4 (4 vCPU, 16 GB) | $0.134 per hour while running | ~$98 (730 h) |
| Boot disk, 50 GB pd-balanced (SSD) | ~$0.10 per GB per month, charged even when stopped | ~$5 |
| Public IPv4 address while running | ~$0.005 per hour | ~$3.65 |
| GCS bucket (PDFs + database backups) | a few MB in total | < $0.01 |

**How we used it:** the VM should be stopped when idle, which makes the cost about
**$0.14 per hour of use** plus about $5 a month for the disk. In practice it was left on
for its first day (about 24 hours, roughly $3). Google Cloud was paid from school credit
($45 left on Dec 2); Gemini was paid separately ($10 prepaid through Google AI Studio).

Fill in at the end: total VM hours used = ___ , total cloud cost = ___ (Billing → Reports).

## AI (Gemini, per review)

Measured on the Phase 5b stress runs (models/gemini-3.8-flash, the frozen settings):

| | Value |
|---|---|
| Reviews | 200 (128 new-layout + 72 injection) |
| Model calls | 879, so ~4.4 per review |
| Tokens (input + output) | 2.32 M, so ~11,600 per review |
| Spend (AI Studio billing) | $2.53, so **~$0.013 per review** |

The held-out run (Nov 30) used a similar ~10,300 tokens per review (1.23 M tokens, 120 reviews).

## What this means

- **1,000 reviews cost about $13 in Gemini**, while a full day of the VM costs about $3.20.
  At any real volume the **AI provider is the main cost, not the server**, so cost control
  means fewer tokens per review (shorter page text, fewer tool calls), not a smaller VM.
- The budget guards (`MAX_MODEL_CALLS_PER_RUN`, `MAX_MODEL_TOKENS_PER_RUN`) cap what one
  process can spend if something loops.
- The VM can handle about 515 reviews per minute before its own limit (fake model, see
  `performance.md`), so even at a tenth of that the server costs well under $0.001 per review.

Sources: [Holori e2-standard-4](https://calculator.holori.com/gcp/vm/e2-standard-4),
[Economize e2-standard-4](https://www.economize.cloud/resources/gcp/pricing/compute-engine/e2-standard-4/),
[gcloud-compute.com pd-balanced](https://gcloud-compute.com/pd-balanced.html),
Google's [disk pricing page](https://cloud.google.com/compute/disks-image-pricing) (check it
for the final number). Gemini numbers: `experiments/results/20261202T082422Z_stress-new_*.json`,
`20261202T194306Z_stress-injection_*.json`, `20261130T150919Z_heldout_*.json`.
