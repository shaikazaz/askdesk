"""Document status machine (SPEC B2). Every status change goes through `change_status`.

    processing -> draft | failed
    draft      -> published | processing (re-run after a title/date change or "Reprocess")
    failed     -> processing ("Reprocess")
    published  -> replaced | unpublished
    replaced, unpublished: final (delete is still allowed)

Anything else is refused; the API turns that into 409.
"""

from app.core.errors import AppError
from app.models import Document

TRANSITIONS: dict[str, frozenset[str]] = {
    "processing": frozenset({"draft", "failed"}),
    "draft": frozenset({"published", "processing"}),
    "failed": frozenset({"processing"}),
    "published": frozenset({"replaced", "unpublished"}),
    "replaced": frozenset(),
    "unpublished": frozenset(),
}


class InvalidStatusChange(AppError):
    def __init__(self, current: str, new: str) -> None:
        super().__init__(409, "invalid_status_change", f"A {current} document can't become {new}.")
        self.current = current
        self.new = new


def can_change(current: str, new: str) -> bool:
    return new in TRANSITIONS.get(current, frozenset())


def change_status(doc: Document, new: str) -> None:
    if not can_change(doc.status, new):
        raise InvalidStatusChange(doc.status, new)
    doc.status = new
