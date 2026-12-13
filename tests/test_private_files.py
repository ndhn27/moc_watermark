"""Files that hold secrets (the ledger: spread-spectrum seeds; the dev signing key) must be owner-only from the moment they
exist. They used to be created with the default mode (0644 under a usual umask) and chmod-ed afterwards, which left a short
window in which another user on the machine could open them.

The tests run with a permissive umask (0) and with os.chmod disabled, so the only way a file can come out 0600 is by being
CREATED that way, and they look at the file at the moments an attacker would: when SQLite first opens the ledger, and when
the key is moved into place.
"""

import os

import pytest

from wmapp import ledger as L

posix_only = pytest.mark.skipif(os.name != "posix", reason="unix file modes")


@pytest.fixture
def permissive_umask_and_no_chmod(monkeypatch):
    old = os.umask(0)
    chmods = []
    monkeypatch.setattr(os, "chmod", lambda *a, **k: chmods.append(a))
    yield chmods
    os.umask(old)


def _mode(path):
    return os.stat(path).st_mode & 0o777


@posix_only
def test_the_ledger_is_owner_only_from_the_moment_sqlite_first_opens_it(tmp_path, monkeypatch, permissive_umask_and_no_chmod):
    path = tmp_path / "sub" / "ledger.sqlite3"
    seen = []
    real_connect = L.sqlite3.connect

    def spy(target, *args, **kwargs):
        seen.append(_mode(target) if os.path.exists(target) else None)       # the file as SQLite finds it
        return real_connect(target, *args, **kwargs)

    monkeypatch.setattr(L.sqlite3, "connect", spy)
    L.Ledger(path)
    assert seen and seen[0] == 0o600            # it existed, owner-only, before anything was written to it
    assert _mode(path) == 0o600                 # and no chmod was needed afterwards (it is stubbed out here)
    assert not [f for f in os.listdir(path.parent) if f != path.name]     # (no journal left behind)


@posix_only
def test_a_ledger_that_already_exists_keeps_the_mode_its_owner_gave_it(tmp_path, permissive_umask_and_no_chmod):
    path = tmp_path / "ledger.sqlite3"
    path.write_bytes(b"")                       # an existing (empty) file, made by its owner with the mode they chose
    os.fchmod(os.open(path, os.O_RDONLY), 0o640)
    L.Ledger(path)                              # opening an existing ledger must not touch its permissions
    assert _mode(path) == 0o640


@posix_only
def test_the_dev_signing_key_is_never_readable_by_others_not_even_for_a_moment(tmp_path, monkeypatch, permissive_umask_and_no_chmod):
    pytest.importorskip("cryptography")
    import c2pa_provenance
    # (generating the cert needs only `cryptography`; the c2pa-python check is for signing, which is not under test here)
    monkeypatch.setattr(c2pa_provenance, "_require_available", lambda: None)
    cert, key = tmp_path / "certs" / "cert.pem", tmp_path / "certs" / "key.pem"
    moved = []
    real_replace = os.replace

    def spy(src, dst):
        moved.append((_mode(src), os.path.exists(dst)))     # the key as it is moved into place
        return real_replace(src, dst)

    monkeypatch.setattr(os, "replace", spy)
    c2pa_provenance._generate_dev_cert(cert, key)
    assert moved == [(0o600, False)]             # owner-only already, and nothing was at the final path before
    assert _mode(key) == 0o600 and b"PRIVATE KEY" in key.read_bytes()
    assert sorted(os.listdir(key.parent)) == ["cert.pem", "key.pem"]        # no temporary file left behind


@posix_only
def test_a_failed_key_write_leaves_neither_a_key_nor_a_temporary_file(tmp_path, monkeypatch):
    pytest.importorskip("cryptography")
    import c2pa_provenance
    target = tmp_path / "key.pem"

    def boom(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        c2pa_provenance._write_private(target, b"secret")
    assert os.listdir(tmp_path) == []
