"""Synthetic files only. Probe the post-render publication envelope independently of prompts."""

import time
from io import BytesIO
from pathlib import Path
from random import Random

import openpyxl
import psutil
import pypdfium2
import xlsxwriter
from docx import Document
from PIL import Image
from pptx import Presentation
from pptx.util import Inches
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas


def large(folder):
    rng = Random(76)
    data = BytesIO()
    img = Image.frombytes("RGB", (1440, 1200), rng.randbytes(1440 * 1200 * 3))
    img.save(data, format="PNG")
    word = Document()
    word.add_picture(data, width=Inches(5))
    word.save(folder / "out.docx")
    assert len(Document(folder / "out.docx").inline_shapes) == 1
    deck = Presentation()
    deck.slides.add_slide(deck.slide_layouts[6]).shapes.add_picture(data, 0, 0, width=Inches(6))
    deck.save(folder / "out.pptx")
    assert len(Presentation(folder / "out.pptx").slides[0].shapes) == 1
    pdf = Canvas(str(folder / "out.pdf"))
    pdf.drawImage(ImageReader(img), 0, 0, 480, 400)
    pdf.save()
    with pypdfium2.PdfDocument(folder / "out.pdf") as p:
        assert len(p) == 1 and p[0].render(scale=0.5).width > 0
    with xlsxwriter.Workbook(
        folder / "out.xlsx", {"constant_memory": True, "tmpdir": str(folder)}
    ) as wb:
        tab = wb.add_worksheet()
        for i in range(15000):
            tab.write_row(i, 0, [rng.randbytes(32).hex() for _ in range(8)])
    w = openpyxl.load_workbook(folder / "out.xlsx", read_only=True)
    assert w.active.max_row == 15000
    w.close()
    for path in folder.glob("out.*"):
        print(path.name, path.stat().st_size)
        assert 4 << 20 < path.stat().st_size <= 8 << 20


if __name__ == "__main__":
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        start = time.monotonic()
        large(Path(tmp))
        p = psutil.Process()
        print(
            "sec",
            time.monotonic() - start,
            "peak",
            getattr(p.memory_info(), "peak_wset", p.memory_info().rss),
            "cpu",
            time.process_time(),
        )
