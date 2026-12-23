"""Bound passive display text and fit editable text frames in points."""

import re
import unicodedata


def invalid_display(text):
    return not text.strip() or bool(
        re.search(
            r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069\ud800-\udfff\ufffe\uffff]|已生成文件|已成功生成|下载链接",
            text,
        )
    )


def lines(value, width, size):
    # Allow for font substitution, Latin word breaks and CJK punctuation.
    limit = width / (size * 1.09)
    count = 1
    pos = 0
    for part in re.findall(r"\n|[a-zA-Z0-9_]+|.", value):
        if part == "\n":
            count += 1
            pos = 0
            continue

        def measure(c):
            return 1 if unicodedata.east_asian_width(c) in "FWA" or c in "MWmw@" else 0.72

        if pos and len(part) > 1 and pos + sum(map(measure, part)) > limit:
            count += 1
            pos = 0
        for char in part:
            advance = measure(char)
            if pos and pos + advance > limit:
                count += 1
                pos = 0
            pos += advance
    return count


def fit(value, w, h, start, minimum):
    for size in range(start, minimum - 1, -1):
        if lines(value, w, size) * size * 1.26 <= h + 1:
            return size
    return None


def rows(points, width, height, start):
    for size in range(start, 15, -1):
        heights = [int(lines(v, width, size) * size * 1.26) + 7 for v in points]
        if sum(heights) <= height:
            extra = (height - sum(heights)) // len(points)
            return size, [v + extra for v in heights]
    raise OverflowError("layout capacity")


def layout_kind(kind, pts):
    if kind == "process" and (
        len(pts) > 4 or any(not fit(v, 850 // len(pts) - 36, 120, 20, 16) for v in pts)
    ):
        return "point"
    if kind == "compare":
        for v in pts:
            label, _, detail = v.partition("：")
            if (
                not label
                or not fit(label, 391, 95, 24, 16)
                or (detail and not fit(detail, 390, 150, 21, 16))
            ):
                return "point"
    if kind == "section" and not fit(pts[0], 840, 82, 21, 16):
        return "point"
    return kind


def fits(deck):
    if not fit(deck["title"], 850, 135, 42, 20) or not fit(deck["audience"], 845, 74, 22, 16):
        return False
    for page in deck["pages"]:
        pts = page["points"]
        kind = layout_kind(page["kind"], pts)
        if not fit(page["title"], 850, 58, 30, 18):
            return False
        if kind in {"metric", "table", "chart"} and not fit(pts[0], 848, 46, 18, 16):
            return False
        if kind in {"agenda", "summary", "point", "image"}:
            try:
                rows(pts, 411 if kind == "image" else 758, 312, 23)
            except OverflowError:
                return False
    return True
