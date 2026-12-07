"""PDF Print Jobs via Win32 DEVMODE or SumatraPDF silent print."""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from paperflick.core.batch.formats import DocKind
from paperflick.core.batch.types import Facing, resolve_facing
from paperflick.core.submit.image_win import (
    DeviceFactory,
    PrinterNotFound,
    paint_sheets,
    resolve_printer_name,
    win_spool_device,
    windows_default_printer,
)
from paperflick.core.submit.port import (
    REASON_UNSUPPORTED,
    SubmitFailed,
    SubmitOk,
    SubmitRequest,
    SubmitResult,
)
from paperflick.core.submit.preflight import preflight

REASON_SUMATRA_MISSING = "未找到 SumatraPDF"
REASON_SUMATRA_FAILED = "SumatraPDF 打印失败"
REASON_SUMATRA_TIMEOUT = "SumatraPDF 打印超时"
REASON_SUMATRA_LAUNCH = "无法启动 SumatraPDF"
REASON_PDF_OPEN = "无法打开 PDF"
REASON_PDF_FAILED = "PDF 打印失败"
REASON_NO_PRINTER = "未找到打印机"

SUMATRA_TIMEOUT_SECONDS = 120
_ENV_SUMATRA = "PAPERFLICK_SUMATRA"
_DETAIL_LIMIT = 120
# ~150 DPI on a 72-point PDF page. Keeps raster jobs sharp enough for A4.
_PDF_RENDER_SCALE = 150 / 72

SumatraRunner = Callable[[Sequence[str]], subprocess.CompletedProcess[str]]
Which = Callable[[str], str | None]
PdfPageRenderer = Callable[[Path], list[Image.Image]]


@dataclass(frozen=True, slots=True)
class SumatraJob:
    """One silent PDF print.

    ``facing`` None leaves the direction to the printer. ``printer`` None, or a
    blank name, prints to the Windows default printer.
    """

    executable: Path
    document: Path
    printer: str | None
    facing: Facing | None


def sumatra_argv(job: SumatraJob) -> list[str]:
    """Return the SumatraPDF argument vector for one silent print.

    ``portrait`` and ``landscape`` are Sumatra print-settings tokens. Omitting
    both leaves the printer's current default direction unchanged. PaperFlick
    only uses this path when Facing is left to the printer; forced directions
    go through Win32 DEVMODE instead.
    """
    argv = [str(job.executable)]
    printer = job.printer.strip() if job.printer else ""
    if printer:
        argv.extend(["-print-to", printer])
    else:
        argv.append("-print-to-default")
    setting = _facing_token(job.facing)
    if setting is not None:
        argv.extend(["-print-settings", setting])
    argv.append("-silent")
    argv.append(str(job.document))
    return argv


def _facing_token(facing: Facing | None) -> str | None:
    """Map a resolved direction to Sumatra's token. None means do not force one."""
    if facing is Facing.LANDSCAPE:
        return "landscape"
    if facing is Facing.PORTRAIT:
        return "portrait"
    return None


def find_sumatra(
    *,
    environ: Mapping[str, str] | None = None,
    candidates: Sequence[Path] | None = None,
    which: Which | None = None,
) -> Path | None:
    """Return a SumatraPDF executable, or None when none can be used.

    ``PAPERFLICK_SUMATRA`` wins. A set value that is not a file returns None
    and does not fall through to another install.
    """
    env = os.environ if environ is None else environ
    override = env.get(_ENV_SUMATRA)
    if override is not None:
        path = Path(override)
        return path if path.is_file() else None

    search = _install_candidates(env) if candidates is None else candidates
    for path in search:
        if path.is_file():
            return path

    lookup = shutil.which if which is None else which
    for name in ("SumatraPDF", "SumatraPDF.exe"):
        found = lookup(name)
        if found is None:
            continue
        path = Path(found)
        if path.is_file():
            return path
    return None


def _install_candidates(environ: Mapping[str, str]) -> tuple[Path, ...]:
    """Well-known per-user and Program Files locations."""
    roots = (
        environ.get("LOCALAPPDATA"),
        environ.get("PROGRAMFILES"),
        environ.get("PROGRAMFILES(X86)"),
    )
    return tuple(Path(root) / "SumatraPDF" / "SumatraPDF.exe" for root in roots if root)


def run_sumatra_process(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
    """Spawn one Sumatra command and wait until it exits.

    ``TimeoutExpired`` and ``OSError`` propagate. The submit port turns them
    into a Print Item failure.
    """
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.run(
        list(argv),
        capture_output=True,
        text=True,
        errors="replace",
        timeout=SUMATRA_TIMEOUT_SECONDS,
        check=False,
        creationflags=flags,
    )


def render_pdf_sheets(path: Path) -> list[Image.Image]:
    """Rasterize every PDF page to RGB. Raises when the file cannot be read."""
    import fitz

    document = fitz.open(path)
    try:
        if document.page_count < 1:
            raise ValueError("PDF has no pages")
        matrix = fitz.Matrix(_PDF_RENDER_SCALE, _PDF_RENDER_SCALE)
        sheets: list[Image.Image] = []
        for page in document:
            pixmap = page.get_pixmap(matrix=matrix, alpha=False)
            sheets.append(
                Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
            )
        return sheets
    finally:
        document.close()


class PdfSumatraSubmit:
    """Submit a PDF Print Item.

    A resolved Facing (Auto / 横向 / 纵向) prints through Win32 DEVMODE so the
    driver receives paper orientation. PrinterDefault still uses SumatraPDF
    silent print without a print-settings token.
    """

    def __init__(
        self,
        executable: Path | None,
        *,
        run: SumatraRunner | None = None,
        devices: DeviceFactory | None = None,
        default_printer: Callable[[], str] | None = None,
        render_pages: PdfPageRenderer | None = None,
    ) -> None:
        self._executable = executable
        self._run = run_sumatra_process if run is None else run
        self._devices = win_spool_device if devices is None else devices
        self._default_printer = (
            windows_default_printer if default_printer is None else default_printer
        )
        self._render_pages = render_pdf_sheets if render_pages is None else render_pages

    def submit(self, request: SubmitRequest) -> SubmitResult:
        """Preflight, then one print. A missing engine fails this item only."""
        failed = preflight(request)
        if failed is not None:
            return failed
        if request.item.kind is not DocKind.PDF:
            return SubmitFailed(REASON_UNSUPPORTED)
        facing = resolve_facing(request.item.orientation, request.item.shape)
        if facing is not None:
            return self._submit_spooler(request, facing)
        return self._submit_sumatra(request, facing)

    def _submit_spooler(self, request: SubmitRequest, facing: Facing) -> SubmitResult:
        """Rasterize the PDF and print with a DEVMODE orientation."""
        try:
            sheets = self._render_pages(request.item.path)
        except Exception as exc:
            return SubmitFailed(_with_detail(REASON_PDF_OPEN, str(exc)))
        try:
            printer = resolve_printer_name(request.printer, self._default_printer)
            paint_sheets(
                sheets,
                request.item.path.name,
                facing,
                self._devices(printer),
            )
        except Exception as exc:
            return _spooler_reason(exc)
        return SubmitOk()

    def _submit_sumatra(
        self,
        request: SubmitRequest,
        facing: Facing | None,
    ) -> SubmitResult:
        """Silent-print when Facing is left to the printer."""
        executable = self._executable
        if executable is None or not executable.is_file():
            return SubmitFailed(REASON_SUMATRA_MISSING)
        job = SumatraJob(
            executable=executable,
            document=request.item.path,
            printer=request.printer,
            facing=facing,
        )
        try:
            completed = self._run(sumatra_argv(job))
        except subprocess.TimeoutExpired:
            return SubmitFailed(REASON_SUMATRA_TIMEOUT)
        except OSError as exc:
            return _launch_failure(exc)
        return _from_run(completed)


def _spooler_reason(exc: BaseException) -> SubmitFailed:
    """Map a spooler or paint failure onto a row reason."""
    if isinstance(exc, PrinterNotFound):
        if exc.name:
            return SubmitFailed(_with_detail(REASON_NO_PRINTER, exc.name))
        return SubmitFailed(REASON_NO_PRINTER)
    return SubmitFailed(_with_detail(REASON_PDF_FAILED, str(exc)))


def _from_run(completed: subprocess.CompletedProcess[str]) -> SubmitResult:
    """Map a finished process onto SubmitOk or SubmitFailed."""
    if completed.returncode == 0:
        return SubmitOk()
    detail = _clip(completed.stderr) or _clip(completed.stdout)
    if detail:
        return SubmitFailed(f"{REASON_SUMATRA_FAILED}：{detail}")
    return SubmitFailed(REASON_SUMATRA_FAILED)


def _clip(text: str | bytes | None) -> str:
    """Collapse whitespace and cap the length shown on a list row."""
    if text is None:
        return ""
    if isinstance(text, bytes):
        text = text.decode("utf-8", errors="replace")
    return " ".join(text.split())[:_DETAIL_LIMIT]


def _with_detail(reason: str, detail: str) -> str:
    """Append a clipped detail when the detail is non-empty."""
    clipped = _clip(detail)
    if clipped:
        return f"{reason}：{clipped}"
    return reason


def _launch_failure(exc: OSError) -> SubmitFailed:
    """Turn a spawn error into a row reason."""
    detail = _clip(exc.strerror or str(exc))
    if detail:
        return SubmitFailed(f"{REASON_SUMATRA_LAUNCH}：{detail}")
    return SubmitFailed(REASON_SUMATRA_LAUNCH)
