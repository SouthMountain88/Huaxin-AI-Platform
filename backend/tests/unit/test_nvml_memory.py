from types import SimpleNamespace

import pytest

from app.monitor.hardware import gpu


@pytest.mark.parametrize("reported", [37, 32])
def test_memory_excludes_driver_reservation_once(reported):
    def read(handle, version):
        assert version == 2
        return SimpleNamespace(total=100, used=reported, free=63, reserved=5)

    n = SimpleNamespace(
        nvmlDeviceGetHandleByIndex=lambda i: i,
        nvmlDeviceGetUUID=lambda i: "test",
        nvmlMemory_v2=2,
        nvmlDeviceGetMemoryInfo=read,
    )
    row = gpu(n, 0)
    assert row["memory_reserved_bytes"] == 5
    assert row["memory_used_bytes"] == 32 and row["memory_pct"] == 32


def test_unavailable_inconsistent_and_zero_memory():
    n = SimpleNamespace(
        nvmlDeviceGetHandleByIndex=lambda i: i,
        nvmlDeviceGetUUID=lambda i: "test",
        nvmlDeviceGetMemoryInfo=lambda d: SimpleNamespace(total=100, used=48),
    )
    row = gpu(n, 0)
    assert row["memory_total_bytes"] == 100 and row["memory_used_bytes"] is None
    assert row["memory_pct"] is None and row["memory_reserved_bytes"] is None
    n.nvmlMemory_v2 = 2
    for reserved, expected in ((None, None), (5, None), (4, 0), (0, 4)):
        n.nvmlDeviceGetMemoryInfo = lambda d, version, r=reserved: SimpleNamespace(
            total=100, free=96, reserved=r
        )
        assert gpu(n, 0)["memory_used_bytes"] == expected
