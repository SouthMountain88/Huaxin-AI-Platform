from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from app.db.models import GpuMetric, HostMetric

GPU = ("memory_used_bytes", "utilization_pct", "temperature_c", "power_w")
HOST = ("memory_used_bytes", "cpu_pct", "disk_used_bytes")


def aggregate(samples, minute, gpu):
    fields = ("gpu_index", "gpu_name", "gpu_uuid") if gpu else ("disk_mount", "disk_total_bytes")
    out = {k: samples[-1][k] for k in (*fields, "memory_total_bytes")}
    out.update(minute_at=minute, sample_count=len(samples))
    for key in GPU if gpu else HOST:
        nums = [r[key] for r in samples if r.get(key) is not None]
        out[key + "_samples"] = len(nums)
        out[key + "_peak"] = max(nums, default=None)
        out[key + "_avg"] = sum(nums) / len(nums) if nums else None
    return out


def commit(engine, buckets, mode=None):
    with engine.begin() as c:
        for (minute, uid), samples in buckets.items():
            table = GpuMetric if uid else HostMetric
            row = aggregate(samples, minute, bool(uid))
            if mode == "local":
                field = "gpu_uuid" if uid else "disk_mount"
                row[field] = "local:" + row[field]
            if not uid and c.scalar(
                select(HostMetric.disk_mount).where(HostMetric.minute_at == minute)
            ) not in (None, row["disk_mount"]):
                raise RuntimeError("different host source")
            stmt = insert(table).values(**row)
            c.execute(stmt.on_conflict_do_nothing())


def history(db, at, span, mode, index=None, metric=None):
    hours, width = {"24h": (24, 600), "7d": (168, 3600), "30d": (720, 21600)}[span]
    end = int(at.timestamp()) // width * width + width
    start = end - hours * 3600
    points = []
    for table, keys in [(GpuMetric, GPU), (HostMetric, HOST)]:
        card = table is GpuMetric
        epoch = func.floor(func.extract("epoch", table.minute_at) / width) * width
        ids = [table.gpu_uuid, table.gpu_index] if card else [table.disk_mount]
        cols = []
        for k in keys:
            if metric and k != metric:
                continue
            n = getattr(table, k + "_samples")
            cols.extend(
                [
                    func.sum(n).label(k + "_samples"),
                    func.max(getattr(table, k + "_peak")).label(k + "_peak"),
                    (func.sum(n * getattr(table, k + "_avg")) / func.nullif(func.sum(n), 0)).label(
                        k + "_avg"
                    ),
                ]
            )
        if not cols or (not card and index is not None):
            continue
        mask = table.gpu_uuid.startswith("MOCK-") if card else table.disk_mount.startswith("mock:")
        local = ids[0].startswith("local:")
        source = {"mock": mask, "local": local, "server": ~mask & ~local}[mode]
        stmt = select(epoch.label("ts"), *ids, *cols).where(
            source,
            table.minute_at >= at.fromtimestamp(start, at.tzinfo),
            table.minute_at < at.replace(second=0, microsecond=0),
        )
        if card and index is not None:
            stmt = stmt.where(table.gpu_index == index)
        points.extend(
            dict(r) for r in db.execute(stmt.group_by(epoch, *ids).order_by(epoch)).mappings()
        )
    return {
        "mode": mode,
        "start": start,
        "end": end,
        "width": width,
        "points": points,
        "units": {
            k: (
                "bytes"
                if k.endswith("bytes")
                else "%"
                if k.endswith("pct")
                else "W"
                if k == "power_w"
                else "°C"
            )
            for k in set(GPU + HOST)
        },
    }
