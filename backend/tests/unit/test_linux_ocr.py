"""Check the Linux OCR boundary without requiring system OCR for ordinary unit tests."""

import asyncio
import subprocess
from types import SimpleNamespace

import pytest
from PIL import Image

from app.gateway import extract


@pytest.mark.parametrize("failure", ["missing", "timeout", "language", "status"])
def test_unavailable_ocr_is_explicit(monkeypatch, failure):
    def run(args, **kwargs):
        if failure == "missing":
            raise FileNotFoundError
        if failure == "timeout":
            raise subprocess.TimeoutExpired(args, 1)
        return SimpleNamespace(
            returncode=int(failure == "status"),
            stderr=b"Failed loading language 'chi_sim'",
            stdout=b"private",
        )

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(extract.Invalid, match="OCR") as err:
        extract.linux_ocr(Image.new("L", (40, 40)))
    assert "private" not in str(err.value)


def test_linux_ocr_only_receives_pixels(monkeypatch):
    def run(args, **kwargs):
        assert extract.Path(args[0]).as_posix() == "/usr/bin/tesseract"
        assert args[1:5] == ["stdin", "stdout", "-l", "chi_sim+eng"]
        assert kwargs["input"].startswith(b"\x89PNG")
        assert kwargs["env"] == {"LANG": "C.UTF-8", "OMP_THREAD_LIMIT": "1"}
        assert 0 < kwargs["timeout"] <= extract.LIMIT["timeout_seconds"]
        return SimpleNamespace(returncode=0, stdout=" 单号 A9 ".encode(), stderr=b"")

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(extract.sys, "platform", "linux")
    monkeypatch.setattr(extract.sys, "prefix", "/absent-test-prefix")
    assert asyncio.run(extract.recognize(Image.new("RGBA", (50, 40)))) == "单号 A9"
