"""OCR for scanned PDF pages with Tesseract (SPEC C6). Free and local: no data leaves the server.

Used only for pages with no selectable text. One page at a time: the page is rendered to a
grayscale image (at most OCR_DPI, 300, and fewer for huge pages), given to the `tesseract`
program through stdin, and released before the next page. Tesseract runs with one thread
(OMP_THREAD_LIMIT=1) to keep CPU and memory use low on the 8 GB laptop.
"""

import io
import math
import os
import shutil
import subprocess

from app.core.config import Settings
from app.core.logging import get_logger

log = get_logger("app.ingest.ocr")

MAX_PIXELS = 40_000_000  # about A3 at 300 DPI; bigger pages get a lower DPI
MIN_DPI = 72


class OcrError(Exception):
    """Tesseract failed on one page (the page is then treated as empty)."""


class TesseractOcr:
    def __init__(
        self,
        *,
        dpi: int = 300,
        language: str = "eng",
        timeout: float = 60,
        binary: str | None = None,
    ) -> None:
        self.dpi = dpi
        self.language = language
        self.timeout = timeout
        self.binary = binary or shutil.which("tesseract")

    @property
    def available(self) -> bool:
        return self.binary is not None

    def dpi_for(self, width_pt: float, height_pt: float) -> int:
        """The configured DPI, lowered so the image stays under MAX_PIXELS."""
        pixels = (width_pt / 72 * self.dpi) * (height_pt / 72 * self.dpi)
        if pixels <= MAX_PIXELS:
            return self.dpi
        return max(MIN_DPI, int(self.dpi * math.sqrt(MAX_PIXELS / pixels)))

    def image_text(self, png: bytes, dpi: int) -> str:
        if self.binary is None:
            raise OcrError("Tesseract is not installed")
        try:
            result = subprocess.run(  # noqa: S603  # fixed program and arguments, no shell
                [self.binary, "stdin", "stdout", "-l", self.language, "--dpi", str(dpi)],
                input=png,
                capture_output=True,
                timeout=self.timeout,
                env={**os.environ, "OMP_THREAD_LIMIT": "1"},
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise OcrError(f"Tesseract took longer than {self.timeout:.0f} s") from exc
        except OSError as exc:  # the program file is missing or not executable
            raise OcrError(f"Tesseract could not start ({type(exc).__name__})") from exc
        if result.returncode != 0:
            raise OcrError(f"Tesseract failed (exit {result.returncode})")
        return result.stdout.decode("utf-8", errors="replace")

    def __call__(self, page) -> str:
        """OCR one pdfplumber page."""
        dpi = self.dpi_for(float(page.width), float(page.height))
        image = page.to_image(resolution=dpi).original.convert("L")
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        del image
        return self.image_text(buffer.getvalue(), dpi)


def make_ocr(settings: Settings) -> TesseractOcr | None:
    """The OCR engine, or None if OCR is turned off or Tesseract is missing."""
    if not settings.OCR_ENABLED:
        return None
    ocr = TesseractOcr(
        dpi=settings.OCR_DPI,
        language=settings.OCR_LANGUAGE,
        timeout=settings.OCR_PAGE_TIMEOUT_SECONDS,
    )
    if not ocr.available:
        log.warning("ocr_unavailable", reason="tesseract not found on PATH")
        return None
    return ocr
