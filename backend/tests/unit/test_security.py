import secrets

from app.core.security import LoginWindow, csrf_for, digest, hasher, verify_password


def test_password_hash():
    value = secrets.token_hex(12)
    hashed = hasher.hash(value)
    assert hashed.startswith("$argon2id$") and verify_password(hashed, value)
    assert not verify_password(hashed, value + "x")
    assert not verify_password(None, value)
    assert len(digest(value)) == 32 and csrf_for(value) != value


def test_window(monkeypatch):
    clock = [10]
    monkeypatch.setattr("app.core.security.time.monotonic", lambda: clock[0])
    limits = LoginWindow()
    assert limits.allow(b"a", 1)
    assert not limits.allow(b"a", 1)
    clock[0] += 61
    assert limits.allow(b"a", 1)
