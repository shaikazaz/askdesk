"""Disk storage (SPEC B1): random keys, atomic writes, no path tricks."""

import pytest

from app.services.documents.storage import DiskStorage, StorageError


@pytest.fixture
def storage(tmp_path):
    return DiskStorage(tmp_path / "uploads")


def test_save_read_delete_round_trip(storage):
    key = storage.new_key()
    storage.save(key, b"%PDF-1.7 hello")
    assert storage.exists(key)
    assert storage.read(key) == b"%PDF-1.7 hello"
    storage.delete(key)
    assert not storage.exists(key)


def test_keys_are_random_hex_and_never_repeat(storage):
    keys = {storage.new_key() for _ in range(1000)}
    assert len(keys) == 1000
    assert all(len(k) == 32 and int(k, 16) >= 0 for k in keys)


def test_file_lands_under_the_root_in_a_two_letter_folder(storage, tmp_path):
    key = storage.new_key()
    storage.save(key, b"x")
    assert (tmp_path / "uploads" / key[:2] / key).read_bytes() == b"x"


@pytest.mark.parametrize(
    "bad_key",
    ["../../etc/passwd", "report.pdf", "", "A" * 32, "0" * 31, "0" * 33, "0" * 30 + "/x"],
)
def test_bad_keys_are_refused(storage, bad_key):
    for op in (storage.read, storage.delete, storage.exists):
        with pytest.raises(StorageError):
            op(bad_key)
    with pytest.raises(StorageError):
        storage.save(bad_key, b"x")


def test_a_key_is_never_overwritten(storage):
    key = storage.new_key()
    storage.save(key, b"first")
    with pytest.raises(StorageError):
        storage.save(key, b"second")
    assert storage.read(key) == b"first"


def test_missing_file_is_a_storage_error(storage):
    with pytest.raises(StorageError):
        storage.read(storage.new_key())


def test_delete_of_a_missing_file_is_fine(storage):
    storage.delete(storage.new_key())


def test_no_temp_files_are_left_behind(storage, tmp_path):
    key = storage.new_key()
    storage.save(key, b"data")
    leftovers = [p.name for p in (tmp_path / "uploads" / key[:2]).iterdir() if p.name != key]
    assert leftovers == []


def test_creating_storage_does_not_touch_the_disk(tmp_path):
    DiskStorage(tmp_path / "not-yet")
    assert not (tmp_path / "not-yet").exists()
