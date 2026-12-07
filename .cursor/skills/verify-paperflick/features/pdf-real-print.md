# PDF print with Dry Run off

A PDF Print Item with a resolved Facing (Auto / 横向 / 纵向) is rasterized and handed to Win32 DEVMODE when Dry Run is off. PrinterDefault still uses SumatraPDF silent print without a print-settings token. The Batch still waits out the interval. A missing SumatraPDF fails only PrinterDefault PDFs with `未找到 SumatraPDF` and the Batch continues. A corrupt image in the same Batch fails with `图片无法打开` and does not stop later PDFs. DOCX printing is covered by the DOCX feature.

## What the user does

- Add PDFs. Leave **Dry Run** off. Press **开始**.
- A wide first page is sent as landscape via DEVMODE. A tall first page is sent as portrait via DEVMODE.
- The next item waits for **发送间隔（秒）**.

## How to drive it

Preconditions.

- Disposable `PAPERFLICK_APPDATA`.
- For PrinterDefault proofs, do not point this run at an installed SumatraPDF. Pass `sumatra_executable` to a stand-in file and `sumatra_run` to a function that records the argument vector and returns exit code 0.
- Facing-resolved PDFs do not need Sumatra; inject `devices` (or use the real spooler) and a PDF renderer when proving that path.

Steps.

1. Construct `MainWindow(sumatra_executable=exe, sumatra_run=run)` and `update_idletasks()`.
2. With Dry Run on, start one PDF. The runner is not called. The row succeeds.
3. Clear the list. Turn Dry Run off, set the interval, and persist. `load().dry_run` is false.
4. Add a wide PDF, an image, and a tall PDF. Press start through `_on_start()`.
5. Facing-resolved PDFs open a spooler page with landscape, then portrait. Sumatra is not called for those items. The image row shows `图片无法打开`. The Batch returns to idle.

Proof.

- From the worktree, with `src` ahead of any installed checkout: `$env:PYTHONPATH = "src"; mamba run -n paperflick python .cursor\skills\verify-paperflick\_run_pdf_print.py`
- `mamba run -n paperflick pytest -q tests/test_pdf_print.py`

## Gotchas

- `submit_script` still forces Dry Run for every Start. Omit it when the run must hit Sumatra or the spooler.
- No selected printer uses the Windows default; a selected printer names the queue. The headless proof accepts either.
- `等待打印队列清空后再发下一份` gates the next file when Dry Run is off. This run leaves it off. See [Batch end report and spooler gate](./batch-end-report.md).
- The stand-in executable is never spawned when `sumatra_run` is passed. The real `run_sumatra_process` path is covered by `test_run_sumatra_process_returns_the_exit_code`.
