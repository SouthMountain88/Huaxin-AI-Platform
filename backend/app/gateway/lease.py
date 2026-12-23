"""One local owner, plus a PostgreSQL session advisory lock on a dedicated connection."""

import socket
from threading import Lock

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

MUTEX = 723302


class Lease:
    def __init__(self, engine, *, guard_port=18284):
        self.guard_port = guard_port
        self.engine = engine
        self.conn = None
        self.guard = None
        self.lock = Lock()
        self.valid = False

    def start(self):
        try:
            self.conn = self.engine.connect().execution_options(isolation_level="AUTOCOMMIT")
            if not self.conn.scalar(text("select pg_try_advisory_lock(:k)"), {"k": MUTEX}):
                raise RuntimeError("Gateway already active")
            # Exclusive local bind survives loss of the DB connection. No listener.
            self.guard = socket.socket()
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                self.guard.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            self.guard.bind(("127.0.0.1", self.guard_port))
            self.valid = True
        except BaseException:
            self.close()
            raise

    def check(self):
        with self.lock:
            if not self.valid:
                return False
            try:
                self.valid = bool(
                    self.conn.scalar(
                        text("""select exists(select 1 from pg_locks where
                   pid=pg_backend_pid() and locktype='advisory' and classid=0 and objid=:k
                   and objsubid=1 and granted)"""),
                        {"k": MUTEX},
                    )
                )
            except SQLAlchemyError:
                self.valid = False
            return self.valid

    def close(self):
        with self.lock:
            self.valid = False
            if self.conn:
                self.conn.invalidate()
                self.conn.close()
                self.conn = None
            if self.guard:
                self.guard.close()
                self.guard = None
