"""Password and session primitives. These values are never logged."""

import hashlib
import secrets
import time
from collections import deque
from threading import Lock

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

hasher = PasswordHasher(time_cost=3, memory_cost=32768, parallelism=1)
DUMMY_PASSWORD = hasher.hash(secrets.token_urlsafe(32))


def verify_password(digest: str | None, value: str) -> bool:
    try:
        return hasher.verify(digest or DUMMY_PASSWORD, value) and digest is not None
    except (VerificationError, InvalidHashError):
        return False


def digest(value: str) -> bytes:
    return hashlib.sha256(value.encode("utf-8")).digest()


def csrf_for(token: str) -> str:
    return digest("hx-control:csrf:" + token).hex()


class LoginWindow:
    """Bounded 60-second attempt budget for a single local control process."""

    def __init__(self):
        self.lock = Lock()
        self.entries = {}

    def allow(self, key: bytes, budget: int) -> bool:
        now = time.monotonic()
        with self.lock:
            if len(self.entries) >= 4096:
                self.entries = {k: q for k, q in self.entries.items() if q and q[-1] > now - 60}
                if len(self.entries) >= 4096 and key not in self.entries:
                    return False
            q = self.entries.setdefault(key, deque())
            while q and q[0] <= now - 60:
                q.popleft()
            if len(q) >= budget:
                return False
            q.append(now)
            return True

    def reset(self, key: bytes):
        with self.lock:
            self.entries.pop(key, None)


attempts = LoginWindow()
