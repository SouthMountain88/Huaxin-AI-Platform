import csv
import hashlib
import io
import re
from typing import Annotated, Literal

from fastapi import Form, Query, Request, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import ValidationError
from sqlalchemy import select

from app.db.models import QuotaPolicy, User

from .admin import router
from .auth import Admin
from .reports import Totals, bounds, format_stats, rollup
from .schemas import UserCreate
from .shared import DB, Problem, audit


@router.post("/users/import", name="user.import")
def bulk(
    db: DB,
    actor: Admin,
    request: Request,
    file: UploadFile,
    mode: Annotated[Literal["preview", "commit"], Form()],
    digest: Annotated[str, Form()] = "",
):
    raw = file.file.read(256 * 1024 + 1)
    if len(raw) > 256 * 1024:
        raise Problem(413, "too_large", "文件不能超过 256 KiB")
    checksum = hashlib.sha256(raw).hexdigest()
    if mode == "commit" and checksum != digest:
        raise Problem(409, "changed", "内容已变化，请重新预检")
    try:
        reader = csv.reader(io.StringIO(raw.decode("utf-8-sig")), strict=True)
        if next(reader, None) != ["username", "display_name"]:
            raise ValueError
        rows = [(reader.line_num, r) for r in reader]
        if not 1 <= len(rows) <= 500:
            raise ValueError
    except (ValueError, csv.Error):
        raise Problem(422, "invalid_csv", "请使用 UTF-8 模板，仅含两列，限 1 至 500 行") from None
    errors = []
    valid = {}
    for line, row in rows:
        try:
            if len(row) != 2 or any(re.search(r"[\x00-\x1f]", s) for s in row):
                raise ValueError
            data = UserCreate(username=row[0], display_name=row[1], role="employee")
        except (ValueError, ValidationError):
            errors.append({"line": line, "reason": "账号、姓名或列数无效"})
            continue
        login = data.username.lower()
        if login in valid:
            errors.append({"line": line, "reason": f"与第 {valid[login][0]} 行重复"})
        else:
            valid[login] = (line, data.display_name)
    for name in db.scalars(select(User.username).where(User.username.in_(valid.keys()))):
        errors.append({"line": valid[name][0], "reason": "工号已存在"})
    result = {"mode": mode, "count": len(rows), "invalid": len(errors)}
    if mode == "commit":
        from .registration import reserve_names

        reserve_names(db, list(valid))
        if errors:
            raise Problem(409, "invalid_csv", "存在错误或冲突，未写入任何账号，请重新预检")
        users = [
            User(username=k, display_name=v[1], role="employee", must_change_password=True)
            for k, v in valid.items()
        ]
        db.add_all(users)
        db.flush()
        db.add_all(QuotaPolicy(user_id=u.id) for u in users)
    audit(
        db,
        request,
        "user.import",
        actor,
        "batch",
        request.state.request_id,
        after=result,
        error="invalid_csv" if errors else None,
    )
    db.commit()
    return result | {"digest": checksum, "errors": errors}


def clean(v):
    s = "" if v is None else str(v).replace("\n", " ").replace("\r", " ")
    return "'" + s if s.startswith("\t") or s.lstrip().startswith(("=", "+", "-", "@")) else s


@router.get("/usage/export", name="usage.export")
def export(request: Request, db: DB, actor: Admin, q: Annotated[Totals, Query()]):
    start, end = bounds(q)
    if (end - start).days > 92:
        raise Problem(422, "range", "导出最多 92 天")
    rows = rollup(db, q, start, end)
    if len(rows) > 5000:
        raise Problem(422, "limit", "导出最多 5000 组，请缩小筛选范围")
    fields = {
        "group": "分组",
        "label": "名称或前缀",
        "request_count": "结算请求数",
        "success_count": "成功",
        "failed_count": "失败",
        "timeout_count": "超时",
        "disconnected_count": "断开",
        "limited_count": "限流拒绝",
        "actual_tokens": "实际 Token",
        "estimated_tokens": "估算 Token",
        "unknown_count": "未知用量笔数",
        "reserved_tokens": "在途预留 Token",
        "reserved_unknown_count": "未知预留笔数",
        "average_ms": "平均毫秒",
        "p95_ms": "P95 毫秒",
        "vector_count": "向量数",
        "scored_document_count": "评分文档数",
    }
    for part, name in zip(
        ("input", "output", "query", "document"), ("输入", "输出", "查询", "文档"), strict=True
    ):
        fields[part + "_actual_tokens"] = name + "实际 Token"
        fields[part + "_estimated_tokens"] = name + "估算 Token"
    filters = q.model_dump(
        mode="json", exclude_none=True, exclude={"page", "page_size", "start", "end"}
    )
    filters.update(start=start.isoformat(), end=end.isoformat())
    if q.model_id and not re.fullmatch(r"[a-z0-9.-]{1,64}", q.model_id):
        raise Problem(422, "invalid_model", "模型无效")
    audit(
        db,
        request,
        "usage.export",
        actor,
        "usage",
        request.state.request_id,
        after=filters | {"rows": len(rows)},
    )
    db.commit()

    def stream():
        buf = io.StringIO()
        writer = csv.writer(buf)
        yield "\ufeff"
        writer.writerow(
            [
                "起始（上海）",
                "结束（不含）",
                "维度",
                "用户",
                "Key ID",
                "模型",
                "渠道",
                "账号类型",
                *fields.values(),
            ]
        )
        yield buf.getvalue()
        for row in rows:
            buf.seek(0)
            buf.truncate()
            item = format_stats(row)
            writer.writerow(
                [
                    start.isoformat(),
                    end.isoformat(),
                    q.group_by,
                    *[
                        clean(v)
                        for v in (q.user_id, q.api_key_id, q.model_id, q.channel, q.account_type)
                    ],
                    *[clean(item.get(k)) for k in fields],
                ]
            )
            yield buf.getvalue()

    return StreamingResponse(
        stream(),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=usage.csv"},
    )
