"""Friendly attachment names. Never used to open or construct storage paths."""

import re
import unicodedata

from . import rendering


def title_for(folder, spec):
    source = next(iter(spec.get("inputs", [])), {}).get("name", "").rsplit(".", 1)[0]
    path = folder / "draft.json"
    draft = rendering.read(path) if path.is_file() else {}
    title = draft.get("title") or draft.get("deck", {}).get("title")
    if source and (spec.get("intent") == "convert" or title == "文档修订版" or not title):
        return source
    return title or "办公报告"


def filename(title, fmt, version):
    if fmt not in {"docx", "xlsx", "pptx", "pdf"} or version < 1:
        raise ValueError("unsupported output")
    s = unicodedata.normalize("NFKC", title)
    s = "".join(" " if unicodedata.category(c).startswith("C") else c for c in s)
    s = re.sub(r'[\\/:*?"<>|%#]+', " ", s).replace("..", " ")
    s = re.sub(r"\s+", " ", s).strip(" .")
    s = re.sub(r"(?i)\.(docx|pptx|pdf|xlsx)$", "", s)
    if version > 1:
        s = re.sub(r"(?i)_v\d+$", "", s)
    s = s.encode()[:130].decode("utf8", errors="ignore").strip(" .")
    if not s or re.match(r"(?i)^(con|prn|aux|nul|com\d|lpt\d)(\.|$)", s):
        s = "办公报告"
    return s + (f"_v{version}" if version > 1 else "") + "." + fmt
