"""Small deterministic tasks executed only inside the existing private child process."""

import json
import os
import re
from decimal import Decimal, localcontext
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from . import documents
from .capacity import OUTPUT_BYTES

# Extraction and sheet arithmetic share the same bounded worker to avoid serializing raw cells.
ACTIONS = {
    "sheet.report": "sheet",
    "sheet.check": "recalc",
    "slides.write": "pptx",
    "slides.pdf": "export",
    "source.read": "read",
    "sheet.compute": "read",
    "word.write": "docx",
    "pdf.write": "pdf",
}


class Phase(BaseModel, extra="forbid"):
    step: Literal["sheet", "recalc", "read", "docx", "pdf", "pptx", "export"]


def write(path, data):
    with path.open("x", encoding="utf8") as f:
        json.dump(data, f, ensure_ascii=False, allow_nan=False)


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def compute(path, question):
    from openpyxl import load_workbook

    with path.open("rb") as raw:
        book = load_workbook(raw, read_only=True, data_only=False, keep_links=False)
        try:
            if len(book.worksheets) != 1:
                raise ValueError
            sheet = book.worksheets[0]
            sheet.reset_dimensions()
            rows = sheet.iter_rows()
            names = [str(c.value).strip() if c.value is not None else "" for c in next(rows)]
            if not 1 <= len(names) <= 64 or len(set(names)) != len(names):
                raise ValueError
            # Worksheet coordinates include the header in row 1.
            region = re.search(r"第?\s*(\d+)\s*(?:行)?\s*[-至到~]\s*第?(\d+)\s*行", question)
            if re.search(r"\d+\s*行|[A-Za-z]+\d+\s*[:：]|前.+条|后.+条", question) and not region:
                raise ValueError
            first, last = map(int, region.groups()) if region else (2, 5001)
            if not 2 <= first <= last <= 5001:
                raise ValueError
            count = 0
            values = [[] for _ in names]
            for count, row in enumerate(rows, 1):
                if count > 5000 or len(row) > len(names):
                    raise ValueError
                if not first <= count + 1 <= last:
                    continue
                for i, c in enumerate(row):
                    if c.data_type in {"e", "f"}:
                        raise ValueError
                    if c.value is None:
                        continue
                    if type(c.value) not in (int, float):
                        values[i] = None
                    elif values[i] is not None:
                        n = Decimal(str(c.value))
                        if (
                            not n.is_finite()
                            or abs(n) > Decimal("1e16")
                            or n.as_tuple().exponent < -12
                        ):
                            raise ValueError
                        values[i].append(n)
            if region and count + 1 < last:
                raise ValueError
            matches = [i for i, n in enumerate(names) if n and n in question]
            if not matches and "列" in question:
                raise ValueError
            if not matches:
                matches = [i for i, v in enumerate(values) if v]
            if len(matches) != 1:
                raise ValueError
            i = matches[0]
            nums = values[i]
            if not nums or not re.fullmatch(r"[\w ()（）%￥-]{1,48}", names[i]):
                raise ValueError
            with localcontext() as ctx:
                ctx.prec = 44
                total = sum(nums, Decimal())
                return {
                    "column": names[i],
                    "range": f"第{first}至{last}行" if region else "全列",
                    "count": len(nums),
                    "sum": format(total, "f"),
                    "mean": format(total / len(nums), ".2f"),
                    "min": format(min(nums), "f"),
                    "max": format(max(nums), "f"),
                }
        finally:
            book.close()


def collect(folder):
    from app.gateway.extract import extract

    spec = read(folder / "input.json")
    data = []
    refs = []
    try:
        for i, s in enumerate(spec["sources"]):
            src = folder / f"s{i}"
            if spec["intent"] == "compute":
                data.append(compute(src, spec["text"]))
            else:
                if "blocks" in s:
                    blocks = s["blocks"]
                else:
                    blocks = extract(s["name"], src.read_bytes())["blocks"]
                if spec["intent"] in ("convert", "rebuild"):
                    refs.extend(documents.evidence(folder, i, s, blocks))
                    if len(refs) > 120:
                        raise documents.CoverageError("narrow_scope")
                    if sum(r[2] is not None for r in refs) > 12 and spec["intent"] in (
                        "convert",
                        "rebuild",
                    ):
                        # Retain every page of text. Thumbnail rendering has a separate bound.
                        refs = [[label + "（仅转写文字）", body, None] for label, body, _ in refs]

                if spec["intent"] == "edit":
                    data.append("\n".join(body for _, body in blocks))
                else:
                    data.append("\n".join(f"{tag} {body}" for tag, body in blocks))
        # Old standalone worker calls lack a coordinator for metered reduction.
        limit = (
            5400
            if "formats" not in spec
            else 90000
            if spec["intent"] in ("convert", "edit")
            else 25200
        )
        if sum(len(str(x)) for x in data) > limit:
            write(folder / "material.json", {"error": "narrow_scope"})
            return
        write(folder / "material.json", {"data": data, "evidence": refs})
    except documents.CoverageError as exc:
        write(folder / "material.json", {"error": str(exc)})
    except (ValueError, TypeError, StopIteration, ArithmeticError):
        write(
            folder / "material.json",
            {"error": "sheet_scope" if spec["intent"] == "compute" else "source_unreadable"},
        )


def pdf(dest, title, paragraphs):
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen.canvas import Canvas

    font = next(
        p
        for p in (
            Path(os.getenv("SYSTEMROOT", "C:/Windows")) / "Fonts/NotoSansSC-VF.ttf",
            Path(__file__).resolve().parents[2] / "fonts/NotoSansSC-VF.ttf",
            Path("/usr/share/fonts/truetype/noto/NotoSansSC-Regular.ttf"),
            Path("/usr/local/share/fonts/NotoSansSC-Regular.ttf"),
        )
        if p.is_file()
    )
    face = TTFont("HX", str(font))
    pdfmetrics.registerFont(face)
    page = Canvas(str(dest), pagesize=(595, 842), invariant=True)
    page.setTitle(title)
    page.setAuthor("华芯 AI")

    # The Windows Noto variable font embeds its default (Thin) outline in ReportLab.
    thin = font.name.endswith("-VF.ttf")

    def draw(x, y, text, size, color, strong=False):
        page.setFont("HX", size)
        page.setFillColorRGB(*color)
        page.setStrokeColorRGB(*color)
        page.setLineWidth(size * (0.032 if strong else 0.021))
        page.drawString(x, y, text, mode=2 if thin else 0)

    def new_page():
        color = (0.22, 0.38, 0.54)
        draw(53, 804, "华芯 AI    /    办公文档", 9, color)
        number = f"第 {page.getPageNumber()} 页"
        draw(541 - pdfmetrics.stringWidth(number, "HX", 9), 31, number, 9, color)
        page.setLineWidth(0.75)
        page.setStrokeColorRGB(0.73, 0.82, 0.9)
        page.line(53, 794, 541, 794)
        return 754

    def lines(line, size):
        widths = []
        for char in line:
            if not face.face.charToGlyph.get(ord(char)):
                raise ValueError
            widths.append(pdfmetrics.stringWidth(char, "HX", size))
        start = 0
        while start < len(line):
            end = start
            width = 0
            while end < len(line) and width + widths[end] <= 484:
                width += widths[end]
                end += 1
            if end == start:
                raise ValueError
            if end < len(line):
                if len(line) - end < 5 and end - start > 10:
                    end = len(line) - 5
                while end > start + 1 and (
                    line[end] in "。？！：，；、）》”」" or line[end - 1] in "（《“「"
                ):
                    end -= 1
            yield line[start:end]
            start = end

    y = new_page()
    for i, para in enumerate([title, *paragraphs]):
        heading = documents.role(para) == "Heading 1"
        size = 22 if not i else 15 if heading else 12
        strong = heading or not i
        for line in para.expandtabs(4).splitlines():
            for text in lines(line, size):
                if y < (110 if strong else 63):
                    page.showPage()
                    y = new_page()
                draw(
                    53, y, text, size, (0.05, 0.32, 0.55) if strong else (0.11, 0.19, 0.28), strong
                )
                y -= size + 10
        y -= 8
    page.save()


def execute(ctx):
    folder = ctx.stage.parent
    step = ctx.params["step"]
    if (
        step == "sheet"
        and (folder / "draft.json").exists()
        and read(folder / "draft.json").get("answer") is True
    ):
        answer_book(folder / "out.xlsx", read(folder / "draft.json")["paragraphs"])
        return
    if step in ("sheet", "recalc"):
        from . import sheet_reports

        if step == "recalc":
            sheet_reports.confirm(folder)
        else:
            try:
                sheet_reports.run(folder)
            except (ValueError, ArithmeticError, IndexError, KeyError, TypeError) as exc:
                code = str(exc)
                write(
                    folder / "problem.json",
                    code
                    if re.fullmatch("sheet_[a-z_]+|unsupported_formula|quality_failed", code)
                    else "sheet_scope",
                )
        return
    if step == "read":
        collect(folder)
        return
    if (
        step == "docx"
        and (folder / "input.json").exists()
        and read(folder / "input.json").get("speech")
    ):
        source = folder / "out.pptx" if (folder / "out.pptx").exists() else folder / "s0"
        if not (folder / "speech.json").exists():
            write(folder / "speech.json", narration(source))
        data = read(folder / "speech.json")
    else:
        data = read(folder / "draft.json")
    if step == "pptx":
        from .presentation import build

        build(folder, data)
        return
    if step == "export":
        return
    dest = folder / ("out." + step)
    if step == "docx":
        documents.word(dest, data)
    else:
        pdf(dest, data["title"], data["paragraphs"] + data.get("references", []))


def verify(ctx):
    folder = ctx.stage.parent
    step = ctx.params["step"]
    if (
        step == "sheet"
        and (folder / "draft.json").exists()
        and read(folder / "draft.json").get("answer") is True
    ):
        answer_book(folder / "out.xlsx", read(folder / "draft.json")["paragraphs"], verify=True)
        return
    if step in ("sheet", "recalc"):
        return
    if step == "read":
        read(folder / "material.json")
        return
    if (
        step == "docx"
        and (folder / "input.json").exists()
        and read(folder / "input.json").get("speech")
    ):
        source = folder / "out.pptx" if (folder / "out.pptx").exists() else folder / "s0"
        if not (folder / "speech.json").exists():
            write(folder / "speech.json", narration(source))
        data = read(folder / "speech.json")
    else:
        data = read(folder / "draft.json")
    if step in ("pptx", "export"):
        from .presentation import check

        check(folder, data, step == "export")
        return
    expected = [data["title"], *data["paragraphs"]]
    path = folder / ("out." + step)
    if not 0 < path.stat().st_size <= OUTPUT_BYTES:
        raise ValueError
    if step == "docx":
        documents.verify_word(path, data)
    else:
        expected += data.get("references", [])
        import pypdfium2 as pdfium

        with pdfium.PdfDocument(path) as pdfdoc:
            texts = []
            for i in range(len(pdfdoc)):
                page = pdfdoc[i]
                tp = page.get_textpage()
                header = "".join(tp.get_text_bounded(0, 792, 595, 842).split())
                footer = "".join(tp.get_text_bounded(0, 0, 595, 49).split())
                if header != "华芯AI/办公文档" or footer != f"第{i + 1}页":
                    raise ValueError
                texts.append(tp.get_text_bounded(0, 50, 595, 790))
                tp.close()
                page.close()
            if not texts or "".join("".join(texts).split()) != "".join("".join(expected).split()):
                raise ValueError


def narration(path):
    from pptx import Presentation

    deck = Presentation(path)
    if not 1 <= len(deck.slides) <= 120:
        raise ValueError("narrow_scope")
    lines = []
    for i, page in enumerate(deck.slides, 1):
        shapes = [
            s
            for s in page.shapes
            if s.has_text_frame and s.name not in ("footer", "page") and s.text.strip()
        ]
        if not shapes:
            raise ValueError("missing slide text")
        title = next((s for s in shapes if s.name == "title"), shapes[0])
        lines.append(f"第{i}页  {title.text}")
        notes = page.notes_slide.notes_text_frame if page.has_notes_slide else None
        body = notes.text.split("\n来源：")[0].strip() if notes else ""
        if not body:
            body = ("各位好，今天我们一起了解" if i == 1 else "这一页我们关注") + title.text + "。"
            body += "。".join(
                s.text.strip() for s in shapes if s != title and not s.text.isdecimal()
            )
        lines.append(body)
    return {"title": "逐页参考讲稿", "paragraphs": lines}


def answer_book(path, lines, verify=False):
    from openpyxl import Workbook, load_workbook
    from openpyxl.styles import Alignment
    from openpyxl.utils import get_column_letter

    book = Workbook()
    sheet = book.active
    sheet.title = "回答原文"
    expected = []
    for i, line in enumerate(lines, 1):
        cells = line.strip("|").split("|") if line.startswith("|") else [line]
        if len(cells) > 80 or any(len(v) > 32000 for v in cells):
            raise ValueError("narrow_scope")
        for j, v in enumerate(cells, 1):
            cell = sheet.cell(i, j)
            cell.value = v
            cell.data_type = "s"
            cell.alignment = Alignment(wrap_text=True, vertical="top")
            column = sheet.column_dimensions[get_column_letter(j)]
            column.width = max(column.width, min(76, len(v) * 2 + 3))
            expected.append((i, j, v))
    if not verify:
        book.save(path)
    restored = load_workbook(path)
    if any((restored.active.cell(i, j).value or "") != v for i, j, v in expected):
        raise ValueError
    restored.close()
