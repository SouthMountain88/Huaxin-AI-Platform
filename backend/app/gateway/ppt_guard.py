"""Narrow exceptions for passive PPTX parts, shared by uploads and office workers."""

import hashlib
import io
import posixpath
import re
from zipfile import ZipFile

from defusedxml.ElementTree import fromstring

NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
MIME = "application/vnd.openxmlformats-officedocument."
PRINTER = "d7768f87e07d29634782e448ece1cddd05a52b9499254222b1190bc8f6dc579e"


def guard(ok):
    if not ok:
        raise ValueError("不支持的演示文稿部件或外部引用")


def xml(z, path):
    return fromstring(z.read(path), forbid_dtd=True)


def links(z):
    for name in z.namelist():
        if not name.lower().endswith(".rels"):
            continue
        base, leaf = posixpath.split(name)
        owner = posixpath.join(posixpath.dirname(base), leaf[:-5])
        seen = set()
        for rel in xml(z, name):
            target = rel.get("Target", "")
            key = rel.get("Id")
            guard(
                key
                and key not in seen
                and rel.get("TargetMode", "Internal") == "Internal"
                and target
                and not target.startswith("//")
                and not re.search(r"[:\\%?#]", target)
            )
            seen.add(key)
            part = posixpath.normpath(posixpath.join(posixpath.dirname(owner), target)).lstrip("/")
            guard(part in z.NameToInfo and not part.startswith("../"))
            kind = rel.get("Type", "")
            guard(
                kind.rsplit("/", 1)[-1].lower()
                not in {
                    "oleobject",
                    "control",
                    "activexcontrol",
                    "vbaproject",
                    "hyperlink",
                    "externallink",
                    "attachedtemplate",
                }
            )
            yield owner, part, kind, key


def types(z):
    defaults, overrides = {}, {}
    for item in xml(z, "[Content_Types].xml"):
        mime = item.get("ContentType", "")
        guard(not re.search("macro|oleobject|activex|vba|externalLink", mime, re.IGNORECASE))
        if "Extension" in item.attrib:
            key = item.get("Extension").lower()
            guard(key not in defaults)
            defaults[key] = mime
        else:
            key = item.get("PartName", "").lstrip("/")
            guard(key and key not in overrides)
            overrides[key] = mime
    return lambda name: overrides.get(name, defaults.get(name.split(".")[-1].lower(), ""))


def workbook(raw):
    with ZipFile(io.BytesIO(raw)) as inner:
        files = inner.infolist()
        size = sum(x.file_size for x in files)
        guard(
            0 < len(files) <= 32
            and size <= 2 << 20
            and len({x.filename.lower() for x in files}) == len(files)
        )
        for f in files:
            guard(not f.flag_bits & 1 and f.file_size <= max(4096, f.compress_size * 250))
            guard(
                re.fullmatch(
                    r"\[Content_Types\]\.xml|_rels/\.rels|docProps/(?:core|app)\.xml|xl/(?:_rels/workbook.xml.rels|worksheets/sheet1.xml|workbook.xml|sharedStrings.xml|styles.xml|theme/theme1.xml)",
                    f.filename,
                )
            )
            for node in xml(inner, f.filename).iter():
                guard(
                    node.tag.split("}")[-1].lower()
                    not in {
                        "f",
                        "formula",
                        "definedname",
                        "hyperlink",
                        "oleobject",
                        "externalreference",
                        "controls",
                        "ddeitem",
                        "connection",
                    }
                )
        mime = types(inner)
        guard(mime("xl/workbook.xml") == MIME + "spreadsheetml.sheet.main+xml")
        guard(mime("xl/worksheets/sheet1.xml") == MIME + "spreadsheetml.worksheet+xml")
        rels = list(links(inner))
        guard(
            any(
                o == "xl/workbook.xml" and p == "xl/worksheets/sheet1.xml" and k == NS + "worksheet"
                for o, p, k, _ in rels
            )
        )
        guard(
            all(
                k.split("/")[-1]
                in {
                    "officeDocument",
                    "core-properties",
                    "extended-properties",
                    "worksheet",
                    "styles",
                    "sharedStrings",
                    "theme",
                }
                for _, _, k, _ in rels
            )
        )
        return len(files), size


def allowed(z, limit):
    items = z.infolist()
    count = len(items)
    size = sum(i.file_size for i in items)
    for i in items:
        guard(not i.flag_bits & 1 and i.file_size <= max(4096, 250 * i.compress_size))
    mime = types(z)
    rels = list(links(z))
    exceptions = set()
    for name in z.namelist():
        lower = name.lower()
        if lower.endswith(".xml"):
            for node in xml(z, name).iter():
                guard(
                    node.tag.split("}")[-1].lower()
                    not in {
                        "oleobj",
                        "oleobject",
                        "control",
                        "altchunk",
                        "hlinkclick",
                        "hlinkhover",
                        "externalreference",
                    }
                )
        if not (lower.endswith((".bin", ".xlsx")) or "embeddings/" in lower):
            continue
        refs = [(o, k, key) for o, p, k, key in rels if p == name]
        guard(len(refs) == 1)
        owner, kind, key = refs[0]
        if lower.endswith(".bin"):
            guard(re.fullmatch(r"ppt/printerSettings/printerSettings\d+\.bin", name))
            guard(
                owner == "ppt/presentation.xml"
                and kind == NS + "printerSettings"
                and mime(name) == MIME + "presentationml.printerSettings"
            )
            guard(hashlib.sha256(z.read(name)).hexdigest() == PRINTER)
        else:
            guard(
                re.fullmatch(r"ppt/embeddings/[\w .-]+\.xlsx", name)
                and z.getinfo(name).file_size <= 512 << 10
            )
            guard(mime(name) == MIME + "spreadsheetml.sheet" and kind == NS + "package")
            guard(
                re.fullmatch(r"ppt/charts/chart\d+\.xml", owner)
                and mime(owner) == MIME + "drawingml.chart+xml"
            )
            guard(
                any(
                    re.fullmatch(r"ppt/slides/slide\d+\.xml", o)
                    and p == owner
                    and k == NS + "chart"
                    for o, p, k, _ in rels
                )
            )
            ext = xml(z, owner).findall(".//{*}externalData")
            guard(len(ext) == 1 and ext[0].get("{" + NS[:-1] + "}id") == key)
            n, b = workbook(z.read(name))
            count += n
            size += b
            guard(count <= limit["entries"] and size <= limit["expanded_bytes"])
        exceptions.add(lower)
    for _, part, k, _ in rels:
        if k.split("/")[-1] in {"package", "printerSettings"}:
            guard(part.lower() in exceptions)
    return exceptions
