"""Document status machine (SPEC B2)."""

import itertools

import pytest

from app.models import Document
from app.models.document import DOCUMENT_STATUSES
from app.services.documents.document_states import TRANSITIONS, InvalidStatusChange, change_status

ALLOWED = {
    ("processing", "draft"),
    ("processing", "failed"),
    ("draft", "published"),
    ("draft", "processing"),
    ("failed", "processing"),
    ("published", "replaced"),
    ("published", "unpublished"),
}


def test_the_table_covers_every_status():
    assert set(TRANSITIONS) == set(DOCUMENT_STATUSES)


@pytest.mark.parametrize(("current", "new"), sorted(ALLOWED))
def test_allowed_changes(current, new):
    doc = Document(status=current)
    change_status(doc, new)
    assert doc.status == new


@pytest.mark.parametrize(
    ("current", "new"),
    sorted(set(itertools.product(DOCUMENT_STATUSES, repeat=2)) - ALLOWED),
)
def test_every_other_change_is_refused_with_409(current, new):
    doc = Document(status=current)
    with pytest.raises(InvalidStatusChange) as info:
        change_status(doc, new)
    assert info.value.status_code == 409
    assert info.value.code == "invalid_status_change"
    assert doc.status == current  # unchanged
