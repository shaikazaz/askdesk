"""Does this process run the code that is on the disk? (DECISIONS D102)

On 26 Dec 2026 the file watcher of the laptop's API died ("Cannot allocate memory"), the API
itself went on, and a whole evening of tests ran on old code. In development /health now
compares the newest file time at the start with the newest one now. In production the code is
inside the image and never changes, so nothing is compared.
"""

from pathlib import Path

APP = Path(__file__).resolve().parents[1]


def newest_change(folder: Path = APP) -> float:
    files = (p for p in folder.rglob("*") if p.suffix in (".py", ".txt"))
    return max((p.stat().st_mtime for p in files), default=0.0)


class CodeCheck:
    def __init__(self, folder: Path = APP) -> None:
        self.folder = folder
        self.at_start = newest_change(folder)

    def is_old(self) -> bool:
        return newest_change(self.folder) > self.at_start
