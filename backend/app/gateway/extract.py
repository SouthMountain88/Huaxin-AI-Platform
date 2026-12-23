"""Sandboxed by the calling Gateway's worker limits. No disk paths or network I/O from files."""

import asyncio
import base64
import codecs
import csv
import io
import json
import posixpath
import re
import subprocess
import sys
import unicodedata
import zipfile
from pathlib import Path

from defusedxml.ElementTree import fromstring
from PIL import Image, ImageOps

LIMIT = json.loads(
    (Path(__file__).resolve().parents[2] / "configs/attachments.json").read_text(encoding="utf8")
)
FORMATS = {"docx", "xlsx", "pptx", "pdf", "txt", "md", "csv", "json", "png", "jpg", "jpeg", "webp"}
PICTURES = {"png": "PNG", "jpg": "JPEG", "jpeg": "JPEG", "webp": "WEBP"}
Image.MAX_IMAGE_PIXELS = LIMIT["pixels"]


class Invalid(ValueError):
    pass


def ensure(condition, message="文件损坏、加密或格式不符，请检查并重新导出"):
    if not condition:
        raise Invalid(message)


def extension(name):
    ensure(
        isinstance(name, str)
        and 0 < len(name) <= 160
        and name == name.strip()
        and not re.search(r'[/\\:*?"<>|]', name)
        and ".." not in name
        and not any(unicodedata.category(c).startswith("C") for c in name),
        "文件名无效，请重命名",
    )
    ext = name.rpartition(".")[2].lower()
    ensure(
        "." in name and ext in FORMATS, "暂不支持此格式，请转换为 DOCX、XLSX、PPTX、PDF、文本或图片"
    )
    return ext


def text_value(raw):
    ensure(len(raw) <= 4 * LIMIT["text_chars"] + 4, "文本文件过长，请拆分后上传")
    ensure(
        not raw.startswith(
            (
                b"PK\x03\x04",
                b"%PDF",
                b"MZ",
                b"\xd0\xcf",
                b"\x89PNG",
                b"\xff\xd8",
                b"RIFF",
                b"\x7fELF",
            )
        )
    )
    if raw.startswith((codecs.BOM_UTF16_BE, codecs.BOM_UTF16_LE)):
        s = raw.decode("utf-16")
    else:
        try:
            s = raw.decode("utf-8-sig")
        except UnicodeError:
            s = raw.decode("gb18030")
    ensure(not re.search(r"[\x00-\x08\x0b\x0e-\x1f]", s), "疑似二进制内容，请改用 UTF-8 文本")
    return s


def chunks(value, heading):
    lines = value.splitlines(keepends=True)
    current = ""
    begin = 1
    title = ""
    for i, line in enumerate(lines, 1):
        is_title = re.match(r"^#{1,6}\s+|^第.{1,10}[章节]", line)
        if current and (len(current) + len(line) > 1500 or is_title):
            yield f"{heading}行 {begin}–{i - 1} {title}".strip(), current
            begin = i
            current = ""
        if is_title:
            title = line.strip()[:48]
        current += line
    if current:
        yield f"{heading}行 {begin}–{len(lines)} {title}".strip(), current


def linux_ocr(gray):
    # Already inside the disposable parser process. Never send file paths to OCR.
    buf = io.BytesIO()
    gray.save(buf, "PNG")
    binary = Path(sys.prefix) / "bin/tesseract"
    env = {"LANG": "C.UTF-8", "OMP_THREAD_LIMIT": "1"}
    if binary.is_file() and (Path(sys.prefix) / "share/tessdata").is_dir():
        env.update(
            TESSDATA_PREFIX=str(Path(sys.prefix) / "share/tessdata"),
            LD_LIBRARY_PATH=str(Path(sys.prefix) / "lib"),
        )
    else:
        binary = Path("/usr/bin/tesseract")
    try:
        proc = subprocess.run(
            [
                str(binary),
                "stdin",
                "stdout",
                "-l",
                "chi_sim+eng",
                "--psm",
                "6",
                "--dpi",
                "200",
            ],
            input=buf.getvalue(),
            capture_output=True,
            env=env,
            timeout=min(15, LIMIT["timeout_seconds"]),
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise Invalid("离线 OCR 超时，请裁剪截图或拆分扫描页") from None
    except OSError:
        raise Invalid("未安装可用的 Linux 离线 OCR") from None
    # Tesseract may exit successfully with just one of the requested languages.
    ensure(
        not proc.returncode
        and b"Failed loading language" not in proc.stderr
        and b"Error opening data file" not in proc.stderr,
        "离线 OCR 不可用，请检查中英文语言包或图片",
    )
    return proc.stdout.decode("utf-8").strip()


async def recognize(im):
    ensure(sys.platform in {"win32", "linux"}, "本机未启用离线 OCR，无法分析扫描页或截图")
    im = ImageOps.exif_transpose(im).convert("RGBA")
    gray = Image.new("L", im.size, 255)
    gray.paste(im.convert("L"), mask=im.getchannel("A"))
    if max(gray.size) < (800 if sys.platform == "linux" else 1200):
        gray = gray.resize((gray.width * 2, gray.height * 2))
    if sys.platform == "linux":
        return linux_ocr(gray)

    from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.storage.streams import DataWriter

    engine = OcrEngine.try_create_from_user_profile_languages()
    ensure(engine, "没有安装可用的 Windows OCR 语言包")
    ensure(max(gray.size) <= OcrEngine.max_image_dimension, "图片边长过大，请裁剪后重试")
    writer = DataWriter()
    writer.write_bytes(gray.tobytes())
    bitmap = SoftwareBitmap.create_copy_from_buffer(
        writer.detach_buffer(), BitmapPixelFormat.GRAY8, *gray.size
    )
    try:
        result = await engine.recognize_async(bitmap)
        return "\n".join(x.text for x in result.lines).strip()
    finally:
        bitmap.close()
        writer.close()


def picture(raw, ext, native=False):
    with Image.open(io.BytesIO(raw), formats=[PICTURES[ext]]) as im:
        ensure(
            im.format == PICTURES[ext]
            and im.width * im.height <= LIMIT["pixels"]
            and getattr(im, "n_frames", 1) == 1,
            "仅支持像素上限内的静态图片",
        )
        im.load()
        if native:
            canvas = ImageOps.exif_transpose(im).convert("RGBA")
            w, h = canvas.size
            canvas.thumbnail((LIMIT["image_edge"],) * 2, Image.Resampling.LANCZOS)
            rgb = Image.new("RGB", canvas.size, "white")
            rgb.paste(canvas, mask=canvas.getchannel("A"))
            buf = io.BytesIO()
            rgb.save(buf, "PNG")
            mime = "png"
            if buf.tell() > LIMIT["image_bytes"]:
                buf = io.BytesIO()
                rgb.save(buf, "JPEG", quality=87)
                mime = "jpeg"
            ensure(buf.tell() <= LIMIT["image_bytes"], "图片编码过大，请裁剪后重试")
            label = f"原生视觉 · {w}×{h} → {rgb.width}×{rgb.height} {mime.upper()}"
            return {
                "image": f"data:image/{mime};base64," + base64.b64encode(buf.getvalue()).decode(),
                "notes": [label],
                "blocks": [["图片", label]],
            }
        return asyncio.run(recognize(im))


def pdf(raw, notes, scans=None):
    import pypdfium2 as pdfium

    ensure(raw.startswith(b"%PDF-") and b"%%EOF" in raw[-2048:])
    with pdfium.PdfDocument(raw) as doc:
        ensure(pdfium.raw.FPDF_GetSecurityHandlerRevision(doc.raw) == -1, "不支持加密 PDF")
        ensure(0 < len(doc) <= LIMIT["pages"], "PDF 超出页数限制，请拆分")
        count = 0
        for i in range(len(doc)):
            page = doc[i]
            tp = page.get_textpage()
            try:
                text = tp.get_text_bounded().strip()
                tag = f"第 {i + 1} 页"
                if not text:
                    count += 1
                    ensure(count <= LIMIT["scan_pages"], "扫描页过多，请拆分 PDF")
                    w, h = page.get_size()
                    ensure(
                        w > 0 and h > 0 and w * h * 4 <= LIMIT["pixels"] and max(w, h) <= 4500,
                        "PDF 页面尺寸过大",
                    )
                    bmp = page.render(scale=2)
                    try:
                        page_image = bmp.to_pil()
                        if scans is not None:
                            buf = io.BytesIO()
                            page_image.convert("RGB").save(buf, "PNG")
                            img = picture(buf.getvalue(), "png", True)["image"]
                            ensure(
                                sum(map(len, scans.values())) + len(img) <= 3500000,
                                "扫描图片过大，请拆分后上传",
                            )
                            scans[str(i + 1)] = img
                        text = asyncio.run(recognize(page_image))
                    finally:
                        bmp.close()
                    tag += " · OCR"
                    if not text:
                        notes.append(f"第 {i + 1} 页无可识别文字")
                        if scans is not None:
                            text = "此页无可识别文字"
                yield tag, text
            finally:
                tp.close()
                page.close()


def tag(el):
    return el.tag.rsplit("}", 1)[-1]


def words(node):
    return "".join(n.text or "" for n in node.iter() if tag(n) == "t")


def column(ref):
    match = re.fullmatch(r"([A-Z]{1,3})[0-9]+", ref)
    ensure(match)
    pos = 0
    for letter in match[1]:
        pos = pos * 26 + ord(letter) - 64
    ensure(0 < pos <= 1024, "工作表列范围过大，请只保留需要的列")
    return pos


def office(raw, ext, notes):
    ensure(raw[:4] == b"PK\x03\x04")
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        items = z.infolist()
        ensure(
            len(items) <= LIMIT["entries"]
            and sum(i.file_size for i in items) <= LIMIT["expanded_bytes"],
            "压缩包展开后过大，请拆分后重试",
        )
        exceptions = set()
        if ext == "pptx":
            from app.gateway.ppt_guard import allowed

            try:
                exceptions = allowed(z, LIMIT)
            except Exception as exc:
                raise Invalid("演示文稿包含不支持的嵌入部件、外部关系或损坏内容") from exc
        names = set()
        for info in items:
            name = info.filename.lower()
            ensure(
                not name.startswith("/")
                and ".." not in name.split("/")
                and "\\" not in name
                and ":" not in name
                and name not in names
                and not info.flag_bits & 1
                and (info.external_attr >> 28) != 10
            )
            ensure(info.file_size <= max(4096, info.compress_size * 250), "文件压缩比例异常")
            ensure(
                name in exceptions
                or not any(
                    s in name
                    for s in (
                        "vbaproject",
                        "activex/",
                        "embeddings/",
                        "macrosheets/",
                        "externallinks/",
                    )
                )
                and not name.endswith((".exe", ".bin", ".js", ".vbs")),
                "拒绝含宏、外部工作簿或嵌入对象的文件",
            )
            names.add(name)
        ensure(z.testzip() is None)

        def xml(path):
            return fromstring(z.read(path), forbid_dtd=True)

        content = xml("[Content_Types].xml")
        ensure(not any("macroenabled" in n.get("ContentType", "").lower() for n in content))
        if any("/media/" in name for name in names):
            notes.append("仅解析 Office 文字，不含内嵌图片")
        if ext == "docx":
            doc = xml("word/document.xml")
            ensure(tag(doc) == "document")
            body = doc.find("{*}body")
            ensure(body is not None)
            for i, el in enumerate(body, 1):
                if tag(el) == "tbl":
                    rows = [
                        "\t".join(words(cell) for cell in r.findall("{*}tc"))
                        for r in el.findall("{*}tr")
                    ]
                    yield f"表格 · 块 {i}", "\n".join(rows)
                else:
                    yield f"段落 {i}", words(el)
            return
        folder, base = ("xl", "workbook") if ext == "xlsx" else ("ppt", "presentation")
        index = xml(f"{folder}/{base}.xml")
        ensure(tag(index) == base)
        rel = xml(f"{folder}/_rels/{base}.xml.rels")
        paths = {
            n.get("Id"): n.get("Target")
            for n in rel
            if n.get("TargetMode", "Internal") == "Internal"
        }
        shared = (
            [words(t) for t in xml("xl/sharedStrings.xml")]
            if "xl/sharedstrings.xml" in names
            else []
        )
        entries = index.findall(".//{*}sheet" if ext == "xlsx" else ".//{*}sldId")
        ensure(0 < len(entries) <= LIMIT["pages"], "工作表或幻灯片数量超限")
        for i, entry in enumerate(entries, 1):
            rid = next(v for k, v in entry.attrib.items() if k.endswith("}id"))
            target = paths[rid]
            ensure(".." not in target.split("/") and ":" not in target)
            path = posixpath.join(folder, target).lstrip("/")
            ensure(path.startswith(folder + "/"))
            sheet = xml(path)
            if ext == "pptx":
                ensure(tag(sheet) == "sld")
                yield f"幻灯片 {i}", "\n".join(words(p) for p in sheet.iter() if tag(p) == "p")
                continue
            ensure(tag(sheet) == "worksheet")
            label = "工作表 " + entry.get("name", str(i))
            rows = []
            for idx, row in enumerate(sheet.findall(".//{*}sheetData/{*}row"), 1):
                cells = []
                for c in row.findall("{*}c"):
                    col = column(c.get("r")) if c.get("r") else len(cells) + 1
                    ensure(col > len(cells))
                    cells.extend([""] * (col - 1 - len(cells)))
                    val = c.findtext("{*}v", "")
                    if c.get("t") == "s":
                        ensure(val.isdecimal())
                        val = shared[int(val)]
                    elif c.get("t") == "inlineStr":
                        val = words(c)
                    if c.find("{*}f") is not None:
                        val = val or "=" + c.findtext("{*}f", "")
                        notes.append("公式只读缓存值或公式文本，不执行计算")
                    cells.append(val)
                if any(cells):
                    rows.append(row.get("r", str(idx)) + "\t" + "\t".join(cells))
            if rows:
                for start in range(0, len(rows), 60):
                    block = rows[start : start + 60]
                    yield (
                        f"{label} · {block[0].split(chr(9))[0]}–{block[-1].split(chr(9))[0]} 行",
                        "\n".join(([rows[0]] if start else []) + block),
                    )


def extract(name, raw, native=False):
    ext = extension(name)
    ensure(0 < len(raw) <= LIMIT["file_bytes"], "空文件或文件超过单件大小限制")
    notes = []
    media = {}
    if ext in PICTURES:
        if native:
            return picture(raw, ext, True)
        media["preview"] = picture(raw, ext, True)["image"]
        pairs = [("图片 · OCR", picture(raw, ext))]
    elif ext == "pdf":
        pairs = pdf(raw, notes, media.setdefault("scans", {}) if native else None)
    elif ext in {"docx", "xlsx", "pptx"}:
        pairs = office(raw, ext, notes)
    else:
        text = text_value(raw)
        if ext == "json":
            json.loads(text, parse_constant=lambda _: ensure(False))
        if ext == "csv":
            records = csv.reader(io.StringIO(text), strict=True)
            text = "\n".join("\t".join(r) for r in records)
        pairs = chunks(text, "")
    result = []
    size = 0
    for label, value in pairs:
        if not value.strip():
            continue
        if "OCR" in label:
            notes.append("OCR 文字识别，可能误读，不理解完整图表或非文字内容")
        size += len(value)
        ensure(size <= LIMIT["text_chars"], "文档文字超出解析上限，请拆分")
        offset = 0
        segment = 1
        width = LIMIT["fragment_chars"]
        while offset < len(value):
            end = min(len(value), offset + width)
            if end < len(value):
                # Prefer intact sentences and rows. Do not drop separators.
                cut = max(
                    value.rfind(mark, offset + width // 2, end) for mark in ("\n", "。", "！", "？")
                )
                if cut >= 0:
                    end = cut + 1
            extra = f" · 片段 {segment}" if len(value) > width else ""
            fragment = value[offset:end]
            if offset and label.startswith("工作表 ") and "\n" in value:
                header_end = value.find("\n", 0, width // 2)
                if header_end > 0:
                    fragment = value[: header_end + 1] + fragment
            result.append([label + extra, fragment])
            offset = end
            segment += 1
            ensure(len(result) <= LIMIT["blocks"], "文档分段过多，请拆分")
    ensure(result, "没有可识别文字，请提供清晰截图或带文本层的文件")
    return {**media, "blocks": result, "notes": list(dict.fromkeys(notes))}


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    try:
        name, native = json.loads(sys.stdin.buffer.readline(2048))
        if isinstance(name, list):
            # Private IPC only. Decode sequentially so only one pixel buffer is live.
            ensure(native is True and 1 < len(name) <= LIMIT["m2_image_count"])
            images = []
            for ext, size in name:
                ensure(ext in PICTURES and type(size) is int and 0 < size <= LIMIT["image_bytes"])
                raw = sys.stdin.buffer.read(size)
                ensure(len(raw) == size)
                images.append(picture(raw, ext, True)["image"])
            ensure(not sys.stdin.buffer.read(1))
            output = {"images": images}
        else:
            output = extract(name, sys.stdin.buffer.read(LIMIT["file_bytes"] + 1), native)
    except Invalid as exc:
        output = {"error": str(exc)}
    except Exception:  # noqa: BLE001 - parser details may include private content
        output = {"error": "内容不匹配、已损坏、加密或无法解析，请检查文件或转换格式"}
    sys.stdout.buffer.write(json.dumps(output, ensure_ascii=False).encode())
