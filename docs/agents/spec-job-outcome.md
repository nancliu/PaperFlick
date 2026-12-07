## Problem Statement

When batch-printing mixed files (PDF, DOCX, images) with a short send interval (e.g. 2 seconds) and wait-for-empty-queue off, only the first Print Item may actually print. Later items trigger Windows/system print errors, but PaperFlick marks every row as success. The list and run report disagree with what the user sees from the printer and the OS.

## Solution

PaperFlick treats live Print Item success as **Job Outcome**: the tracked Print Job finishes normally in the Spooler (and the printer is not in a blocking fault), not as engine handoff alone. After a successful handoff, the Batch keeps the row **打印中** and observes the Spooler on the batch clock so **停止** stays responsive. New installs default **等待打印队列清空后再发下一份** on (existing settings files are not rewritten). Dry Run behavior stays handoff-as-success and never reads the live queue for outcome.

## User Stories

1. As a PaperFlick user, I want a Print Item to show success only when its Print Job finished without Spooler/printer error, so that the list matches what Windows reported.
2. As a PaperFlick user, I want a Print Item to show failure with a clear reason when the printer or Spooler reports an error, so that I know which files to reprint.
3. As a PaperFlick user, I want mixed PDF, DOCX, and image batches to share the same success/failure rule, so that I am not surprised by format-specific lying greens.
4. As a PaperFlick user, I want the row to stay 打印中 while Job Outcome is still unknown, so that I do not think the job is done early.
5. As a PaperFlick user, I want Dry Run batches to still finish quickly with handoff-style success, so that I can verify scheduling without a printer.
6. As a PaperFlick user, I want wait-for-empty-queue to default on for new settings, so that short intervals are less likely to pile jobs onto a busy Brother-class device.
7. As a PaperFlick user, I want my existing settings.json left alone if I already turned wait-for-empty-queue off, so that PaperFlick does not silently override me.
8. As a PaperFlick user, I want the send interval and wait-for-empty-queue gate to keep working as today, so that pacing stays predictable.
9. As a PaperFlick user, I want wait-for-empty-queue to remain independent from Job Outcome watching, so that I can pace without turning off truthful status.
10. As a PaperFlick user, I want Job Outcome watching always on for live print (no extra toggle), so that status cannot drift from the system again by accident.
11. As a PaperFlick user, I want a missing Print Job after handoff (never appears within the watch window) to count as failure, so that a silent driver drop is not green.
12. As a PaperFlick user, I want a watch that times out while the job is still printing or queued without error bits to count as failure with a timeout reason, so that the batch does not hang forever on one row.
13. As a PaperFlick user, I want a still-healthy timed-out job left in the Spooler (not auto-deleted), so that PaperFlick does not cancel work the printer is still doing.
14. As a PaperFlick user, I want a failed Job Outcome that leaves an error job in the queue to have that error job deleted when possible, so that wait-for-empty-queue does not deadlock the rest of the Batch.
15. As a PaperFlick user, I want a note in the failure reason when that delete fails, so that I know why the next item may wait.
16. As a PaperFlick user, I want only my tracked job’s error bits (not another app’s job) to fail my Print Item, so that shared printers do not falsely fail my file.
17. As a PaperFlick user, I want printer-wide faults (paper out, offline, user intervention, and similar) during watch to fail the Print Item under observation, so that Brother-style system errors surface on the row.
18. As a PaperFlick user, I want to press 停止 during Job Outcome watch and have the UI respond promptly, so that I am not stuck behind a long poll.
19. As a PaperFlick user, I want the Print Item that was under watch when I stopped to become failed with an “已停止” (or equivalent) reason, so that the list reflects that I aborted confirmation.
20. As a PaperFlick user, I want Stop during watch not to delete a still-normal printing/queued job, so that I do not yank a live job from the printer casually.
21. As a PaperFlick user, I want remaining waiting items to stay waiting after Stop, so that I can start again deliberately.
22. As a PaperFlick user, I want Stop to skip the 本批完成 run report, matching today’s Stop semantics.
23. As a PaperFlick user, I want a single item failure not to abort the whole Batch, so that later files still get a chance after pacing allows.
24. As a PaperFlick user, I want failed rows to remain reprintable via existing reprint-failed flows, so that recovery stays one click.
25. As a PaperFlick user, I want the bottom census and 本批完成 ledger to count Job Outcome success/failure for live runs, so that the finish line is trustworthy.
26. As a PaperFlick user, I want documentation and verify notes to stop saying live SubmitOk is only handoff, so that agents and humans share the new meaning.
27. As a PaperFlick user printing on a default printer with a blank selected name, I want Job Outcome to still resolve the same printer the gate uses, so that watch and wait-for-empty-queue agree.
28. As a maintainer, I want an ADR and glossary term for Job Outcome, so that future changes do not regress to handoff-as-success without noticing.

## Implementation Decisions

- Domain vocabulary: Print Item, Print Job, Batch, Dry Run, Job Outcome per GLOSSARY; live success is Job Outcome (ADR 0006).
- Engine submit ports (PDF / image / DOCX) remain handoff-only. They do not own Spooler watching.
- BatchSession is the writer that, after a live SubmitOk, keeps the row 打印中, records pending outcome metadata (deadline ~180s, pre-submit job id snapshot, document name, optional StartDoc job id), and polls on the session clock (~0.5s) until classify → apply handoff success/failure → then existing interval + wait-for-empty-queue gate.
- Dry Run: SubmitOk applies success immediately; no Job Outcome probe; wait-for-empty-queue still does not read the spooler while dry_run is true.
- Inject seams on BatchSession: schedule/cancel clock (existing ManualClock), spooler count probe (existing), plus list-jobs / printer-status / delete-error-job hooks for outcome (new).
- Outcome classification (pure, testable): tracked job gone or PRINTED/COMPLETE without error → success; tracked job or printer-wide blocking bits → failure (+ attempt delete error job); never matched a new job before deadline → failure; deadline with job still spooling/printing and no error → failure timeout, do not delete.
- Printer-wide faults apply to the item under watch; another application’s job ERROR does not.
- Stop while pending outcome: cancel outcome ticks and next-item scheduling; pending item → failed stopped reason; no RunReported; do not delete a non-error job.
- Settings: default wait_for_empty_queue true for new Settings(); load() keeps persisted false; no migration rewrite.
- Identify jobs via job-id diff after handoff; document name as assist; image path may expose StartDoc job id when available.
- Do not add a user-facing “confirm printer result” toggle.

## Testing Decisions

- Good tests assert external Batch behavior (snapshot statuses, failure reasons, phase, RunReported presence/absence, whether probes were called), not private field layouts.
- Primary seam: BatchSession with ManualClock, injected submit port, injected spooler count, injected job-list/printer-status/delete hooks. Prior art: tests/test_batch_report.py, tests/test_batch_dry_run.py, tests/test_batch_fail_reprint.py.
- Narrow seam: pure outcome classification / delete-trigger helpers with fake job rows. Prior art: tests/test_spooler_count.py.
- Cover: live success after job disappears; live failure on job error with delete attempted; printer-wide fault; timeout; never-seen job; Stop during pending; Dry Run never calls outcome probes; wait-for-empty-queue still gates on cJobs only; settings default true without rewriting fixtures that set false explicitly.
- Do not require real Sumatra/Word/Brother in unit tests. Live Brother mixed-batch check is manual / verify follow-up, not the AFK gate.

## Out of Scope

- Guaranteeing physical paper in the output tray or print quality.
- Changing concurrency away from one Print Job at a time.
- Rewriting existing users’ settings.json.
- Optional UI toggle to disable Job Outcome watch.
- Moving outcome watch into individual engine modules.
- Async redesign beyond session-clock polling (e.g. worker thread) in this cut.
- Auto-retry of failed Print Items.
- New installer/release packaging for this behavior (ship in a later release wave).

## Further Notes

- Grill decisions locked: success=A, watch always on, default wait on without migrate, delete error jobs on fail, unseen job fails at deadline, 180s timeout without deleting healthy jobs, session-clock watch (Stop responsive), track own job + printer-wide faults, Stop→fail 已停止.
- Docs already started: GLOSSARY Job Outcome, docs/adr/0006-job-outcome-not-handoff.md; implementer must align verify feature batch-end-report and settings defaults/doctor.
- Reporter context: interval 2s, wait_for_empty_queue false in AppData, Brother MFC-8530DN, mixed formats.
