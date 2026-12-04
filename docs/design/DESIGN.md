# CaseLoop: Data and Workflow Design (v3)

Status: approved, Nov 12 2026 (Nov 13: listed the created_at and size_bytes columns, and the storage key format). This replaces the earlier drafts (v1, v2) discussed in chat.

## Principles

1. **History is never edited.** Snapshots, documents, findings and events are only added. Only status and pointer fields change.
2. **Each action is one transaction under the case row lock.** Lock order is always case, then job, so transactions can't deadlock.
3. **The database enforces correctness.** Unique constraints and checks inside the lock block duplicates and stale results.
4. **No worker leases in the database.** RabbitMQ's unacknowledged delivery already acts as the lease. If a worker dies, its connection drops and the message goes to another worker. Correctness comes from the version check and `published_attempt_id` at publish time. Duplicate *processing* is possible and is measured. Duplicate *results* are not possible.

## Tables (13)

These are the proposal's 10 core records plus `reviewers`, `case_issues` and `case_events`.

| Table | Key columns | Constraints and rules |
|---|---|---|
| **reviewers** | id, name, token_hash, created_at | token_hash unique |
| **checklists** | version (PK), content JSONB, content_sha256, created_at | Never updated. Seeded from YAML at startup. A changed YAML needs a new version, and startup refuses a version whose hash doesn't match. |
| **cases** | id, owner_id, current_version, current_review_id, status, created_at | The row the lock targets. `current_review_id` points to the published `review_attempts` row. |
| **document_versions** | id, case_id, doc_type, filename, storage_key, sha256, size_bytes, pages JSONB, extract_status, uploaded_by, uploaded_at | Written once, complete, and never updated. Text is extracted *before* the insert. storage_key is unique. |
| **case_versions** | (case_id, version) PK, checklist_version, application_fields JSONB, document_version_ids[], created_at | A frozen snapshot, never updated. |
| **review_jobs** | id, case_id, case_version, status, published_attempt_id, failed_attempts, created_at, finished_at | **Unique on (case_id, case_version).** |
| **review_attempts** (= "a review") | id, job_id, attempt_no, worker_id, status, staged_findings JSONB, staged_proposals JSONB, check_results JSONB, model_id, model_calls, tool_calls, input_tokens, output_tokens, rejected_quotes, error_category, started_at, finished_at | Unique on (job_id, attempt_no). Every `review_id` elsewhere means the published attempt. |
| **case_issues** | id, case_id, issue_key, checklist_item, issue_type, field, subject, status, first_seen_review_id, last_seen_review_id, resolved_review_id, created_at | **Unique on (case_id, issue_key).** A resolved issue can be reopened. |
| **findings** | id, review_id, issue_id, summary, uncertain, evidence JSONB `[{document_version_id, page, quote}]`, created_at | Unique on (review_id, issue_id). Never updated. |
| **task_proposals** | id, case_id, issue_id, text, status, created_review_id, last_affirmed_review_id, created_at | At most one live proposal per issue (partial unique index on non-withdrawn rows). |
| **approved_tasks** | id, proposal_id, approved_by, approved_review_id, approved_at | **Unique on proposal_id.** |
| **case_events** | id, case_id, case_version, event_type, review_id, document_version_id, issue_id, payload JSONB, created_at | Only ever added. Written in the same transaction as the action it records. |
| **outbox_events** | id, event_type, payload JSONB, created_at, published_at | Partial index on `published_at IS NULL`, for the relay. |

### Status values

| Field | Values |
|---|---|
| `cases.status` | `open`, `needs_human` |
| `document_versions.extract_status` | `ok` (scanned pages are read with OCR and marked `"ocr": true` in `pages`), `no_text`, `failed` |
| `review_jobs.status` | `queued`, `running`, `published`, `outdated`, `dead` |
| `review_attempts.status` | `running`, `published`, `outdated`, `superseded` (another attempt published first), `abandoned` (left running when the job finished), `failed` |
| `case_issues.status` | `open`, `resolved` |
| `task_proposals.status` | `active`, `approved`, `rejected`, `withdrawn` |

### Event types

`case_created`, `document_uploaded`, `review_published`, `review_outdated`, `review_dead`, `issue_opened`, `issue_resolved`, `issue_reopened`, `task_proposed`, `task_withdrawn`, `task_approved`, `task_rejected`, `case_needs_human`.

## Rules

### Issue key
- The key is `sha256(checklist_item | issue_type | field | subject)`.
- `subject` is always `applicant` for now. It's in the key so the key format never changes later.
- For a missing document, `field` is the document type.
- Evidence and document IDs are never part of the key, so an issue keeps its key across uploads.
- If two documents disagree with the form address, that's **one** issue with evidence from both.

### Document slots
- Each upload has a `doc_type`, such as `photo_id`, `bank_statement` or `other`.
- A new snapshot **replaces** any earlier document of the same type. `other` documents are **added** instead.
- Earlier versions stay in history.
- Several files uploaded in one request make one new version.

### Check results
- Each checklist item gets exactly one result per attempt: `clear`, `issue`, `not_checked`, or `not_applicable`.
- `not_applicable` means there was nothing to check: a comparison when no document of the compared types is attached, or when the form field it compares is empty. It never resolves an issue and never sends a case to a human. The missing document or empty field is already its own issue. (Added Nov 13; empty form field added Nov 13.)
- If a document that a check compares against is unreadable, the check is `not_checked`, even if other compared documents are readable.
- Deterministic checks (missing fields, missing documents) record their own results.
- Checks the model judges (for example, whether two addresses match) are recorded by the agent with `record_check` (`clear` or `not_checked` only), or implied by `stage_finding`, which is the only way to report an `issue`.
- A checklist item with no result is `not_checked`.
- If an item is marked `clear` but has a staged finding, it's treated as `issue`. The safer side wins.

### Resolution
- At publish, an open issue that wasn't found again is resolved **only if** its checklist item has the result `clear` in this attempt.
- The `issue_resolved` event records this review and the "clear" evidence. It does not credit "the newest document".
- If the item is `not_checked`, for example because the PDF was unreadable, the issue stays open.

### Quotes
- `stage_finding` checks that each quote actually appears on the cited page. The match ignores differences in whitespace and line breaks.
- A quote that doesn't match is rejected, and the tool returns an error so the model can correct it.
- Each rejection increases `rejected_quotes`, which the evaluation reports.

### When a case needs a human
The case is set to `needs_human` when any required checklist item is `not_checked` (unreadable document, tool budget exceeded), or when a job becomes `dead` after 3 failed attempts.

## Agent tools (8)

All tools are scoped to the attempt by a token the worker sends. The model never supplies case or user IDs. The agent has no tool that can approve a task.

| Kind | Tools |
|---|---|
| Read | `get_case_snapshot`, `get_checklist`, `list_documents`, `read_document`, `get_previous_findings` |
| Write (staged on the attempt) | `stage_finding`, `propose_task`, `record_check` |

Details (added Nov 13):
- Documents are named by short refs (`D1`, `D2`, …) in snapshot order. No tool takes or returns a case, attempt or document ID.
- The agent decides only the `model_check` items the rules left open (`items_to_check`). Rule-decided items are refused.
- `stage_finding` takes `issue_type` and `field` from the checklist item. Evidence must come from a document type the item compares against.
- `propose_task` requires a staged finding for the same item. A second call replaces the first.
- Every tool refuses to work once the attempt is no longer `running`.

## Transactions

**A. Create a case** (`POST /cases`, with form fields **and** the first PDFs)
1. Outside the transaction: hash each PDF, extract its text page by page, and store it under an immutable key, `cases/{case_id}/documents/{document_version_id}/{sha256}.pdf`. Both IDs are generated before the insert. The key has no version number because the version is only known inside the transaction.
2. Inside the transaction:
   - Insert the case.
   - Insert the document versions.
   - Insert version 1.
   - Insert the job and the outbox row.
   - Write the `case_created` and `document_uploaded` events.

**B. Upload** (`POST /cases/{id}/documents`, which makes version 2 onwards)
1. Outside the transaction: hash, extract and store, as in A.
2. Inside the transaction:
   - Lock the case and check that the reviewer owns it.
   - Insert the document versions.
   - Insert the new version, with the slot rule applied.
   - Increase `current_version`.
   - Insert the job and the outbox row.
   - Write the `document_uploaded` events.
3. If the transaction fails, the stored PDF is left unreferenced. That's a known limitation, and there is no cleanup job.

**C. Worker handles a message**
1. Load the job. If it's in a final state, acknowledge the message and stop.
2. Lock the job, insert a new attempt (`attempt_no` = highest so far + 1), and set the job to `running`.
3. Run the agent on the snapshot for the job's version. Staged output is saved on the attempt.
4. Publish (step D).
5. Acknowledge the message **only after** the commit.

**On failure:**
- If the case has moved to a newer version, the attempt is `failed`, the job becomes `outdated` (no retry), and `review_outdated` is written. A retry could only end `outdated` at publish, and an old version must not send the case to a human. (Added Nov 13.)
- Otherwise, mark the attempt `failed` and add one to `failed_attempts`.
- If there have been fewer than 3 failures, put the job on the retry queue with backoff, then acknowledge the message.
- Otherwise, send it to the dead-letter queue, mark the job `dead` and the case `needs_human`, and write a `review_dead` event.
- A crash outside the agent (or a killed worker) is not counted in `failed_attempts`. So a job may start at most 10 attempts; the next start marks it `dead` (or `outdated`) without calling the model.
- Duplicate messages don't count as failures.

**Timeouts (covering a worker that hangs but stays connected):**
- **Hard limit per attempt:** the whole attempt runs under a time limit (`ATTEMPT_TIMEOUT_S`, default 300 s). If it's exceeded, the attempt is `failed` with `error_category=timeout` and follows the failure path above.
- **Every model call and tool call** also has its own timeout.
- **RabbitMQ `consumer_timeout`** is lowered to about 10 minutes, as a backstop if the worker process itself freezes. The broker then closes the channel and redelivers the message.
- **AMQP heartbeats** stay on (the aio-pika default), so dead connections are noticed quickly.

**D. Publish**
1. Lock the case, then the job.
2. If the job is already in a final state, mark this attempt `superseded`, commit, and stop. This is the duplicate-processing case.
3. If the case's version no longer equals the job's version, mark the attempt and the job `outdated`, write `review_outdated`, commit, and stop.
4. Otherwise:
   - Work out each check's result.
   - Create, keep or reopen the matching `case_issues`, and insert the findings.
   - Apply the resolution rule.
   - Create or reaffirm proposals, setting `last_affirmed_review_id` to this review.
   - Withdraw proposals whose issue was resolved.
   - Mark any other `running` attempts of this job as `abandoned`.
   - Set the job's `published_attempt_id`, the case's `current_review_id`, and the case's status.
   - Write the events.
   - Commit.

**E. Approve** (`POST /tasks/{id}/approve`)
1. Lock the case and check that the reviewer owns it.
2. Check that the proposal is `active` and that its `last_affirmed_review_id` equals the case's current review. Otherwise return **409 stale**.
3. Insert into `approved_tasks`. A conflict on the unique key returns the existing task, so a double click is safe.
4. Write a `task_approved` event.

**F. Reject** (`POST /tasks/{id}/reject`)
Lock the case, check ownership, set the proposal to `rejected`, and write a `task_rejected` event.

**A consequence of these rules:** only the job for the case's latest version can ever publish. If that job dies, `current_review_id` still points to an older review, and the UI shows "review is for version N, case is at version M".

## Queue message

`{"schema_version": 1, "job_id": ..., "case_id": ..., "case_version": ...}` uses Pydantic schemas shared by the relay and the worker.

## Known limitations
- A failed upload can leave a PDF in storage that nothing references.
- The same job can occasionally be processed twice. This is counted through `superseded` attempts.
- One checklist and one applicant per case.
- Form fields can't be edited after the case is created. Only document uploads create new versions.

## How the design maps to the tests

| Test | Where the guarantee comes from |
|---|---|
| Worker hangs but stays connected | The per-attempt timeout fails the attempt and it is retried. `consumer_timeout` is the backstop. |
| Kill a worker mid-review | RabbitMQ redelivers the message. The new attempt publishes, the killed attempt is marked `abandoned`, and its staged output is never published. |
| Crash after commit, before ack | On redelivery the job is already final, so the message is acknowledged and nothing changes. |
| Relay crashes after publishing | The duplicate message hits the same job (unique per version), and the second attempt is `superseded`. |
| Upload during an active review | The version check marks the old review `outdated`. |
| Approve twice, or the agent tries to approve | Unique `proposal_id`, plus no approve tool exists for the agent. |
| Approving a stale proposal | The `last_affirmed_review_id` check returns 409. |
| Unreadable new document | Its check is `not_checked`, so the earlier issue stays open and the case becomes `needs_human`. |
| Injected instructions in a PDF | Tools are scoped by the attempt token, and approval exists only in the REST API. |
