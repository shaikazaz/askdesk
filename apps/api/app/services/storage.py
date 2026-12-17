"""File storage behind a small interface (SPEC B1, J3: files live on the server disk).

Files are saved under a random key, never under the uploaded name: a name like
"../../etc/passwd" or "report.pdf.exe" can never reach the disk. Keys are checked before
every use, so a bad key can't point outside the storage folder either.
"""

import os
import re
import secrets
import tempfile
from pathlib import Path
from typing import Protocol

from fastapi import Request

_KEY = re.compile(r"^[0-9a-f]{32}$")
_FOLDER = re.compile(r"^[0-9a-f]{2}$")


class StorageError(Exception):
    pass


class Storage(Protocol):
    def new_key(self) -> str: ...

    def save(self, key: str, data: bytes) -> None: ...

    def read(self, key: str) -> bytes: ...

    def delete(self, key: str) -> None: ...

    def exists(self, key: str) -> bool: ...


def check_key(key: str) -> str:
    if not _KEY.fullmatch(key):
        raise StorageError("invalid storage key")
    return key


class DiskStorage:
    """root/ab/abcdef...: two-letter folders keep any one folder small."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)

    def new_key(self) -> str:
        return secrets.token_hex(16)  # 128 random bits: not guessable, no collisions

    def _path(self, key: str) -> Path:
        check_key(key)
        return self.root / key[:2] / key

    def save(self, key: str, data: bytes) -> None:
        path = self._path(key)
        if path.exists():
            raise StorageError("storage key already used")
        path.parent.mkdir(parents=True, exist_ok=True)
        # Write to a temp file, then rename: a crash never leaves half a file under the key.
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".upload-")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def read(self, key: str) -> bytes:
        try:
            return self._path(key).read_bytes()
        except FileNotFoundError:
            raise StorageError("file not found") from None

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def stored_files(self) -> list[tuple[str, str, float]]:
        """(folder, file name, modified time) of every file under root, including temp
        files of interrupted uploads (".upload-..."). Used by the orphan cleanup (9C P10)."""
        if not self.root.is_dir():
            return []
        out = []
        for folder in self.root.iterdir():
            if folder.is_dir() and _FOLDER.fullmatch(folder.name):
                out += [
                    (folder.name, p.name, p.stat().st_mtime)
                    for p in folder.iterdir()
                    if p.is_file()
                ]
        return out

    def delete_stored(self, folder: str, name: str) -> None:
        """Delete one file listed by stored_files()."""
        if not _FOLDER.fullmatch(folder) or not (
            _KEY.fullmatch(name) or name.startswith(".upload-")
        ):
            raise StorageError("invalid stored file")
        if "/" in name or "\\" in name or ".." in name.removeprefix(".upload-"):
            raise StorageError("invalid stored file")
        (self.root / folder / name).unlink(missing_ok=True)


def get_storage(request: Request) -> Storage:
    """FastAPI dependency: the app's storage (tests point it at a temp folder)."""
    return request.app.state.storage
