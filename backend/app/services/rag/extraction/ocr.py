"""OCR for scanned PDF pages with Tesseract (SPEC C6). Free and local: no data leaves the server.

Used for pages with no selectable text, and for pictures on pages with text (D81). One page at
a time: the page is rendered to a grayscale image (at most OCR_DPI, 300, and fewer for huge
pages), given to the `tesseract` program through stdin, and released before the next page.
Tesseract runs with one thread (OMP_THREAD_LIMIT=1) to keep CPU and memory use low on the 8 GB
laptop.
"""

import io
import math
import os
import re
import shutil
import statistics
import subprocess

from PIL import Image, ImageChops, ImageFilter, ImageOps

from app.core.config import Settings
from app.core.logging import get_logger
from app.services.rag.extraction.grid import read_by_cells
from app.services.rag.extraction.quality import common_share

log = get_logger("app.services.rag.extraction.ocr")

MAX_PIXELS = 40_000_000  # about A3 at 300 DPI; bigger pages get a lower DPI
MIN_DPI = 72
MIN_WORD_CONFIDENCE = 40  # of 100: below it, a picture's shapes read as letters
SURE_NUMBER_CONFIDENCE = 80  # for a number only the second look at a picture finds
_ROTATE = re.compile(r"Rotate: (\d+)")
READABLE_SHARE = 0.1  # of very common words; a page that lies on its side has almost none
_NUMBER = re.compile(r"[-+]?\d[\d.,]*%?")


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

    def image_text(self, png: bytes, dpi: int, *extra: str, language: str | None = None) -> str:
        if self.binary is None:
            raise OcrError("Tesseract is not installed")
        try:
            result = subprocess.run(  # noqa: S603  # fixed program and arguments, no shell
                [
                    self.binary,
                    "stdin",
                    "stdout",
                    "-l",
                    language or self.language,
                    "--dpi",
                    str(dpi),
                    *extra,
                ],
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
        """OCR one pdfplumber page; the cells of a drawn table one by one (D97)."""
        image, dpi = self._image(page)
        text = self._read(image, dpi)
        if common_share(text) >= READABLE_SHARE:
            return text
        turn = self._turn(image, dpi)  # D106: few real words: does the page lie on its side?
        if not turn:
            return text
        turned = self._read(image.rotate(-turn, expand=True, fillcolor=255), dpi)
        return turned if common_share(turned) > common_share(text) else text

    def _turn(self, image: Image.Image, dpi: int) -> int:
        """Tesseract's own guess of how many degrees (clockwise) make the page upright."""
        try:
            found = self.image_text(_as_png(image), dpi, "--psm", "0", language="osd")
        except OcrError:  # "Too few characters"
            return 0
        turn = _ROTATE.search(found)
        return int(turn[1]) if turn else 0

    def _read(self, image: Image.Image, dpi: int) -> str:
        by_cells = read_by_cells(
            image,
            dpi,
            lambda part, mode: self._cell_text(part, dpi, mode),
        )
        return self.image_text(_as_png(image), dpi) if by_cells is None else by_cells

    def _cell_text(self, part: Image.Image, dpi: int, mode: str) -> str:
        """A grey stamp over a cell hides "+ INR 10,000/- fine". When a line is unsure, the cell
        is read again with only its darkest ink; the reading with more sure words is kept."""

        def read(image: Image.Image) -> str:
            return self.image_text(_as_png(image), dpi, "--psm", mode, "tsv")

        first = read(part)
        if not has_unsure_line(first):
            return sure_text(first)
        again = read(part.point(lambda v: 0 if v < DARK_INK else 255))
        return sure_text(max(first, again, key=sure_words))

    def words(self, page) -> list[dict]:
        """D81: the words of a picture with their places (points), like pdfplumber gives them.
        A chart is loose labels and numbers: only their places say which belong together."""
        png, dpi = self._png(page, only_strokes)
        words = tsv_words(self.image_text(png, dpi, "--psm", "12", "tsv"), 72 / dpi)
        if not words:
            return words
        # Mode 12 finds loose text but skips a digit standing alone ("9" beside a bar);
        # mode 6 finds it. Only clear numbers on an empty place are added.
        again = tsv_words(
            self.image_text(png, dpi, "--psm", "6", "tsv"), 72 / dpi, SURE_NUMBER_CONFIDENCE
        )
        return words + [
            w
            for w in again
            if _NUMBER.fullmatch(w["text"]) and not any(_touch(w, o) for o in words)
        ]

    def _image(self, page) -> tuple[Image.Image, int]:
        dpi = self.dpi_for(float(page.width), float(page.height))
        return page.to_image(resolution=dpi).original.convert("L"), dpi

    def _png(self, page, clean=None) -> tuple[bytes, int]:
        image, dpi = self._image(page)
        return _as_png(clean(image) if clean is not None else image), dpi


def _as_png(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def only_strokes(image: Image.Image) -> Image.Image:
    """Black strokes on white, without the solid bars and coloured boxes of a chart: beside a
    bar Tesseract reads "39" as noise, and white text on a dark box is often missed. The
    background is the picture with everything thinner than a bar removed."""
    background = image.reduce(2)
    dilate, erode = ImageFilter.MaxFilter(7), ImageFilter.MinFilter(7)
    for step in (dilate, erode, erode, dilate):
        for _ in range(3):
            background = background.filter(step)
    background = background.resize(image.size, Image.Resampling.NEAREST)
    return ImageOps.invert(ImageOps.autocontrast(ImageChops.difference(image, background)))


def _touch(a: dict, b: dict) -> bool:
    return (
        a["x0"] < b["x1"]
        and b["x0"] < a["x1"]
        and a["top"] < b["bottom"]
        and b["top"] < a["bottom"]
    )


def tsv_words(tsv: str, scale: float, sure: float = MIN_WORD_CONFIDENCE) -> list[dict]:
    """Tesseract's table output -> words. Top and bottom are those of the whole line, so a
    "g" that hangs lower does not put a word on another line."""
    words, line = [], (0.0, 0.0)
    for raw in tsv.splitlines()[1:]:
        cells = raw.split("\t")
        if len(cells) < 12:
            continue
        left, top, width, height = (float(x) * scale for x in cells[6:10])
        if cells[0] == "4":
            line = (top, top + height)
        if cells[0] != "5" or not cells[11].strip() or float(cells[10]) < sure:
            continue
        words.append(
            {
                "text": cells[11].strip(),
                "x0": left,
                "x1": left + width,
                "top": line[0],
                "bottom": line[1],
                "size": round(line[1] - line[0], 1),
                "fontname": "",
            }
        )
    return words


SURE_LINE_CONFIDENCE = 55  # of 100, the middle of a line: stamps and signatures read lower


DARK_INK = 90  # of 255: printed letters are darker, a stamp and its shadow are not


def _tsv_lines(tsv: str) -> list[tuple[tuple[str, ...], list[tuple[str, float]]]]:
    """(block, paragraph, line) and its words with how sure Tesseract is of each."""
    lines: list[tuple[tuple[str, ...], list[tuple[str, float]]]] = []
    for raw in tsv.splitlines()[1:]:
        cells = raw.split("\t")
        if len(cells) < 12 or cells[0] != "5" or not cells[11].strip():
            continue
        here = tuple(cells[2:5])
        if not lines or lines[-1][0] != here:
            lines.append((here, []))
        lines[-1][1].append((cells[11].strip(), float(cells[10])))
    return lines


def has_unsure_line(tsv: str) -> bool:
    """A line with a third of its words unsure: "SIRO fine"."""
    return any(
        3 * sum(c < SURE_LINE_CONFIDENCE for _, c in words) >= len(words)
        for _, words in _tsv_lines(tsv)
    )


def sure_words(tsv: str) -> int:
    return sum(c >= SURE_LINE_CONFIDENCE for _, words in _tsv_lines(tsv) for _, c in words)


def sure_text(tsv: str) -> str:
    """Tesseract's table output -> lines of text, a blank line between paragraphs, without the
    lines it is not sure of: a stamp over a table reads as "RA PREZ" and would be a heading."""
    out: list[str] = []
    paragraph: tuple[str, ...] = ()
    for here, words in _tsv_lines(tsv):
        if paragraph and here[:2] != paragraph and out and out[-1]:
            out.append("")
        paragraph = here[:2]
        if statistics.median(c for _, c in words) >= SURE_LINE_CONFIDENCE:
            out.append(" ".join(w for w, _ in words))
    return "\n".join(out).strip()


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
