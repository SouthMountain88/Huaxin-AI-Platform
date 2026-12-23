"""All semaphore and window operations run on the single asyncio loop."""

import asyncio
from collections import defaultdict, deque
from datetime import timedelta

from sqlalchemy import select

from app.control.shared import now
from app.db.models import ApiRequestLog as Log

from .protocol import Reject


class Slot:
    def __init__(self, limit):
        self.limit = limit
        self.used = 0
        self.sem = asyncio.Semaphore(limit)

    async def take(self, limit):
        if limit != self.limit:
            self.limit = limit
            self.sem = asyncio.Semaphore(max(0, limit - self.used))
        if self.sem.locked():
            raise Reject(429, "concurrency_limit")
        await self.sem.acquire()  # No queue. This cannot suspend while a permit is available.
        self.used += 1

    def give(self):
        self.used -= 1
        if self.used < self.limit:
            self.sem.release()


class Budget:
    def __init__(self):
        self.slots = {}
        self.windows = defaultdict(deque)
        self.last_sweep = 0

    def restore(self, engine):
        with engine.connect() as c:
            rows = c.execute(
                select(Log.user_id, Log.api_key_id, Log.created_at, Log.request_id)
                .where(Log.status != "rejected", Log.created_at > now() - timedelta(seconds=60))
                .order_by(Log.created_at)
            )
            for user, key, at, rid in rows:
                for ident in (user, key):
                    if ident:
                        self.windows[ident].append((at.timestamp(), rid))

    def sweep(self, ts):
        if ts - self.last_sweep >= 60:
            self.last_sweep = ts
            for key, window in list(self.windows.items()):
                if not window or window[-1][0] <= ts - 60:
                    del self.windows[key]

    async def take(self, plan, rid):
        ticket = Ticket(self, rid)
        try:
            for key, limit in plan.slots:
                slot = self.slots.setdefault(key, Slot(limit))
                try:
                    await slot.take(limit)
                except Reject as exc:
                    exc.layer = key[0]
                    raise
                ticket.taken.append(key)
            ts = now().timestamp()
            self.sweep(ts)
            for index, (ident, limit) in enumerate(plan.rates):
                q = self.windows[ident]
                while q and q[0][0] <= ts - 60:
                    q.popleft()
                if len(q) >= limit:
                    raise Reject(
                        429,
                        "rate_limit",
                        int(q[-limit][0] + 60 - ts) + 1,
                        "user" if index == 0 else "key",
                    )
                ticket.rates.append((ident, ts))
                q.append((ts, rid))
            return ticket
        except Reject:
            ticket.release()
            raise

    def summary(self):
        result = {"global": 0, "account_type": {"person": 0, "service": 0}, "model": {}}
        for (kind, ident), slot in self.slots.items():
            if kind == "global":
                result["global"] = slot.used
            if kind in ("model", "account_type"):
                result[kind][ident] = slot.used
        return result


class Ticket:
    def __init__(self, budget, rid):
        self.budget = budget
        self.rid = rid
        self.taken = []
        self.rates = []
        self.committed = False

    def commit(self, created_at):
        # Use persisted admission time, including when row lock contention delayed registration.
        for ident, ts in self.rates:
            q = self.budget.windows[ident]
            if (ts, self.rid) in q:
                q.remove((ts, self.rid))
            q.append((created_at.timestamp(), self.rid))
            if len(q) > 1 and q[-2][0] > q[-1][0]:
                self.budget.windows[ident] = deque(sorted(q))
        self.committed = True

    def release(self):
        if not self.committed:
            for ident, ts in self.rates:
                q = self.budget.windows.get(ident)
                if q and (ts, self.rid) in q:
                    q.remove((ts, self.rid))
        self.rates.clear()
        while self.taken:
            key = self.taken.pop()
            slot = self.budget.slots[key]
            slot.give()
            if not slot.used:
                del self.budget.slots[key]
