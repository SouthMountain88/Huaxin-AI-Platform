"""Bound external image preflight on the Gateway loop, outside the DB pool."""

import asyncio
import threading

from .protocol import Reject


class DecodeQueue:
    def __init__(self, slots=2, waiting=8, byte_limit=24 * 1024 * 1024, timeout=9):
        self.sem = asyncio.BoundedSemaphore(slots)
        self.waiting = waiting
        self.byte_limit = byte_limit
        self.timeout = timeout
        self.count = self.size = 0

    async def run(self, size, job, cancel):
        if self.sem.locked():
            if self.count >= self.waiting:
                raise Reject(429, "image_queue_full", 1)
            if self.size + size > self.byte_limit:
                raise Reject(429, "image_queue_bytes", 1)
            self.count += 1
            self.size += size
            try:
                async with asyncio.timeout(self.timeout):
                    await self.sem.acquire()
            except TimeoutError:
                raise Reject(429, "image_queue_timeout", 1) from None
            finally:
                self.count -= 1
                self.size -= size
        else:
            await self.sem.acquire()
        try:
            if cancel.is_set():
                raise Reject(499, "client_disconnected")
            future = asyncio.get_running_loop().run_in_executor(None, job)
        except BaseException:
            self.sem.release()
            raise
        # The worker, not its awaiter, owns capacity until process reaping finishes.
        future.add_done_callback(lambda _: self.sem.release())
        try:
            return await asyncio.shield(future)
        except asyncio.CancelledError:
            cancel.set()
            await asyncio.gather(asyncio.shield(future), return_exceptions=True)
            raise


async def checked(rt, request, channel, spec, data, error, disconnect):
    from . import admission

    msgs = data.get("messages")
    visual = (
        channel == "api_key"
        and isinstance(msgs, list)
        and any(
            isinstance(m, dict)
            and isinstance(m.get("content"), list)
            and any(isinstance(p, dict) and p.get("type") == "image_url" for p in m["content"])
            for m in msgs
        )
    )
    if not visual:
        return await asyncio.to_thread(
            admission.preflight, rt.engine, request, channel, spec, data, error
        )

    flag = request.state.decode_cancel = threading.Event()

    async def prepare():
        try:
            grants = await asyncio.to_thread(admission.catalogue, rt.engine, request)
            if spec and spec.model_id not in grants:
                return await asyncio.to_thread(
                    admission.preflight,
                    rt.engine,
                    request,
                    channel,
                    spec,
                    data,
                    Reject(403, "model_forbidden"),
                )
            if spec:
                return await rt.decode.run(
                    request.state.body_size,
                    lambda: admission.preflight(rt.engine, request, channel, spec, data, error),
                    flag,
                )
        except Reject as exc:
            # preflight itself persists protocol errors. Only queue failures need a row.
            if not exc.code.startswith("image_queue_"):
                raise
            return await asyncio.to_thread(
                admission.preflight, rt.engine, request, channel, spec, data, exc
            )
        return await asyncio.to_thread(
            admission.preflight, rt.engine, request, channel, spec, data, error
        )

    watcher = asyncio.create_task(disconnect(request.receive))
    work = asyncio.create_task(prepare())
    try:
        done, _ = await asyncio.wait((watcher, work), return_when=asyncio.FIRST_COMPLETED)
        if watcher not in done:
            return work.result()
        raise Reject(499, "client_disconnected")
    except (asyncio.CancelledError, Reject) as exc:
        if isinstance(exc, Reject) and exc.status != 499:
            raise
        flag.set()
        work.cancel()
        await asyncio.gather(work, return_exceptions=True)
        await asyncio.shield(
            asyncio.to_thread(
                admission.cancel_before_register, rt.engine, request, channel, spec, data
            )
        )
        raise
    finally:
        watcher.cancel()
        await asyncio.gather(watcher, return_exceptions=True)
