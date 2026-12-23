"""Linux acceptance fixture. Synthesizes all pixels locally. Never accepts user files."""

import io
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


def samples():
    path = Path(sys.prefix) / "bin/NotoSansCJK-Regular.ttc"
    if not path.exists():
        path = subprocess.check_output(["fc-match", "-f", "%{file}", "Noto Sans CJK SC"], text=True)
    font = ImageFont.truetype(path, 48, index=2)
    pages = []
    for title, detail in [("员工手册 2026", "交通补贴 87 元"), ("会议通知 2026", "周五上午 9 点")]:
        im = Image.new("RGB", (1152, 420), "white")
        draw = ImageDraw.Draw(im)
        for i, line in enumerate([title, detail, "Project meeting 2026"]):
            draw.text((60, 40 + 106 * i), line, font=font, fill="black")
        pages.append(im)
    out = {}
    for fmt, filename in [("PNG", "notice.png"), ("JPEG", "notice.jpg")]:
        raw = io.BytesIO()
        pages[0].save(raw, fmt, quality=95)
        out[filename] = raw.getvalue()
    pdf = io.BytesIO()
    pages[0].save(pdf, "PDF", save_all=True, append_images=pages[1:], resolution=144, quality=95)
    out["scanned.pdf"] = pdf.getvalue()
    return out


def run():
    import pypdfium2 as pdfium

    from app.gateway.attachments import worker

    files = samples()
    with pdfium.PdfDocument(files["scanned.pdf"]) as doc:
        for page in doc:
            tp = page.get_textpage()
            assert not tp.get_text_bounded().strip()
            tp.close()
            page.close()
    data = {
        "tesseract": subprocess.check_output(["tesseract", "--version"], text=True).splitlines()[0],
        "langs": subprocess.check_output(["tesseract", "--list-langs"], text=True).splitlines()[1:],
        "pdf_text_layer": False,
        "cases": {},
    }
    for name, raw in files.items():
        tic = time.monotonic()
        result = worker(name, raw, threading.Event())
        rows = result["blocks"]
        data["cases"][name] = {"blocks": rows, "elapsed_ms": round((time.monotonic() - tic) * 1000)}
        merged = "".join(rows[0][1].lower().split())
        assert all(x in merged for x in ("员工手册", "交通补贴", "87", "projectmeeting2026"))
        if name == "scanned.pdf":
            assert len(rows) == 2 and "会议通知" in "".join(rows[1][1].split())
            assert all("OCR" in k for k, v in rows)
    return data


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False))
