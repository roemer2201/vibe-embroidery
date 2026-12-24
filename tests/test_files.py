"""Safe writing of files."""

import os

import pytest

from vibe_embroidery.core import files
from vibe_embroidery.core.files import safe_name, write_atomically


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Anna & Ben", "Anna & Ben"),
        ("a/b\\c:d", "a_b_c_d"),
        ("what?*", "what__"),
        ("Gr\u00fc\u00dfe", "Gr\u00fc\u00dfe"),
        (" .. ", "design"),
        ("", "design"),
    ],
)
def test_safe_names(name, expected):
    assert safe_name(name) == expected
    assert len(safe_name(name * 100)) <= 100


def test_existing_files_are_replaced_completely(tmp_path):
    path = tmp_path / "file"
    path.write_bytes(b"something longer")
    write_atomically(path, b"new")
    assert path.read_bytes() == b"new"
    assert os.listdir(tmp_path) == ["file"]


def test_a_failure_leaves_the_old_file_alone(tmp_path, monkeypatch):
    path = tmp_path / "file"
    path.write_bytes(b"old")

    def full(_):
        raise OSError("no space left on device")

    monkeypatch.setattr(files.os, "fsync", full)
    with pytest.raises(OSError, match="no space"):
        write_atomically(path, b"new")
    assert path.read_bytes() == b"old"
    assert os.listdir(tmp_path) == ["file"]


def test_errors_name_the_file_instead_of_the_temporary_one(tmp_path):
    path = tmp_path / "missing" / "design.jef"
    with pytest.raises(FileNotFoundError) as caught:
        write_atomically(path, b"data")
    assert caught.value.filename == str(path)
    assert ".tmp" not in str(caught.value)


@pytest.mark.skipif(os.name != "posix", reason="permissions exist only on Unix")
def test_file_systems_without_permissions(tmp_path, monkeypatch):
    """FAT may refuse to change permissions, which must not prevent saving."""

    def refuse(*_):
        raise PermissionError("operation not permitted")

    monkeypatch.setattr(files.os, "chmod", refuse)
    write_atomically(tmp_path / "file", b"data")
    assert (tmp_path / "file").read_bytes() == b"data"


@pytest.mark.skipif(os.name != "posix", reason="permissions exist only on Unix")
def test_saving_does_not_make_a_private_project_public(tmp_path):
    path = tmp_path / "private.vemb"
    path.write_bytes(b"old")
    path.chmod(0o600)
    write_atomically(path, b"new")
    assert path.stat().st_mode & 0o777 == 0o600


@pytest.mark.skipif(os.name != "posix", reason="permissions exist only on Unix")
def test_files_have_ordinary_permissions(tmp_path):
    before = os.umask(0o022)
    try:
        write_atomically(tmp_path / "file", b"data")
    finally:
        os.umask(before)
    assert (tmp_path / "file").stat().st_mode & 0o777 == 0o644
