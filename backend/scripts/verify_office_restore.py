"""Offline V1.1 upgrade / downgrade and joint restore drill. Only fresh local test databases."""

import os
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import sqlalchemy as sa
from alembic.config import Config
from sqlalchemy.orm import Session

from alembic import command

BASE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(BASE), str(BASE / "scripts"), str(BASE.parent / "deploy/production")]
import backup
from verify_restore import NAME, SOURCE, docker

from app.core.config import get_settings
from app.db.models import (
    ApiRequestLog,
    AuditLog,
    Conversation,
    ConversationAttachment,
    ConversationMessage,
    OfficeFile,
    Registration,
    UsageDaily,
    UserSession,
)
from app.office import service, storage, tools
from tests.gateway.support import LLM, now, seed

OLD = "20261220_0003"


@contextmanager
def temporary_db():
    url = sa.engine.make_url(get_settings().database_url)
    if (get_settings().env, url.host, url.port, url.username, url.database) != (
        "test",
        "127.0.0.1",
        17433,
        SOURCE,
        SOURCE,
    ):
        raise RuntimeError("Wrong local database")
    name = "v11_drill_" + uuid4().hex
    docker("exec", NAME, "createdb", "-U", "postgres", "-O", SOURCE, name)
    try:
        engine = sa.create_engine(url.set(database=name), hide_parameters=True)
        try:
            yield engine
        finally:
            engine.dispose()
    finally:
        docker("exec", NAME, "dropdb", "-U", "postgres", name)


def migrate(engine, rev, down=False):
    with engine.begin() as conn:
        config = Config(str(BASE / "alembic.ini"))
        config.attributes["connection"] = conn
        (command.downgrade if down else command.upgrade)(config, rev)


def synthetic(engine, root):
    admin, *_ = seed(engine, "admin", password=uuid4().hex)
    uid, _, _, name = seed(engine, "employee", password=uuid4().hex)
    cid, mid, fid, rid, sid = [uuid4() for _ in range(5)]
    payload = root / (fid.hex + ".json")
    payload.write_bytes(b'{"parts":[["p1","synthetic"]]}')
    with Session(engine) as s, s.begin():
        s.add(
            UserSession(
                id=sid,
                user_id=uid,
                token_digest=os.urandom(32),
                csrf_digest=os.urandom(32),
                expires_at=now() + timedelta(hours=1),
            )
        )
        s.add(
            Registration(
                username=name,
                display_name="验收",
                status="approved",
                decided_at=now(),
                reviewer_id=admin,
                user_id=uid,
            )
        )
        s.add(
            AuditLog(
                actor_id=admin,
                action="registration.approve",
                target_type="user",
                target_id=str(uid),
                result="success",
            )
        )
        s.add(Conversation(id=cid, user_id=uid, title="drill"))
        s.flush()
        s.add(
            ConversationMessage(
                id=mid,
                conversation_id=cid,
                position=1,
                submission_id=uuid4(),
                request_id=rid,
                role="user",
                body="sample",
                status="sent",
                details={},
            )
        )
        s.flush()
        s.add(
            ConversationAttachment(
                id=fid,
                conversation_id=cid,
                message_id=mid,
                name="a.txt",
                size=9,
                stored_bytes=payload.stat().st_size,
                checksum=backup.sha(payload),
            )
        )
        metrics = {
            "user_id": uid,
            "model_id": LLM,
            "channel": "playground",
            "token_source": "actual",
            "total_tokens": 13,
        }
        s.add(
            ApiRequestLog(
                request_id=rid,
                endpoint="/v1/chat/completions",
                status="succeeded",
                status_code=200,
                settings_version=1,
                user_version=1,
                model_version=1,
                finished_at=now(),
                **metrics,
            )
        )
        s.add(
            UsageDaily(
                usage_date=now().date(),
                request_count=1,
                success_count=1,
                last_request_at=now(),
                **metrics,
            )
        )
    return (uid, sid), cid, mid


def records(engine, office=False):
    tables = [
        "users",
        "api_keys",
        "registration_requests",
        "audit_logs",
        "user_model_permissions",
        "conversations",
        "conversation_messages",
        "conversation_attachments",
        "api_request_logs",
        "usage_daily",
    ]
    if office:
        tables += ["office_jobs", "office_files"]
    with engine.connect() as conn:
        return [conn.exec_driver_sql(f"SELECT * FROM {name} order by 1").all() for name in tables]


def inventory(engine):
    with engine.connect() as conn:
        return backup.inventory(conn.connection.driver_connection)


def roundtrip(engine, root, folder, office, quartet=None):
    rows, counts, rev = inventory(engine)
    dump = subprocess.run(
        ["docker", "exec", NAME, "pg_dump", "-Fc", "-U", SOURCE, engine.url.database],
        check=True,
        capture_output=True,
    ).stdout
    backup.copy_assets(root, folder, rows)
    with temporary_db() as other:
        subprocess.run(
            [
                "docker",
                "exec",
                "-i",
                NAME,
                "pg_restore",
                "-U",
                SOURCE,
                "--exit-on-error",
                "--no-owner",
                "-d",
                other.url.database,
            ],
            input=dump,
            check=True,
        )
        assert records(other, office) == records(engine, office)
        assert inventory(other) == (rows, counts, rev)
        target = folder.parent / ("restored-" + rev)
        backup.copy_assets(folder, target, rows)
        if office:
            if quartet:
                assert counts == [2, 1, 1, 5, 9] and len(rows) == 10
            else:
                assert counts == [2, 1, 1, 4, 5] and len(rows) == 6
            # Only in this throw-away restore, roll back an intentionally incomplete file set.
            with other.connect() as check:
                check.exec_driver_sql("DELETE FROM office_files WHERE slot=1")
                try:
                    backup.inventory(check.connection.driver_connection)
                except ValueError as exc:
                    assert "Incomplete office deliverables" in str(exc)
                else:
                    raise AssertionError("Missing second output was accepted")
                finally:
                    check.rollback()
            print("Missing second deliverable rejected")
            with Session(other) as db:
                for f in db.scalars(sa.select(OfficeFile)):
                    if f.job_id == quartet:
                        check_report(target / "office" / f.kind / f.id.hex, f.name.split(".")[-1])
                        continue
                    if f.name.endswith(".docx"):
                        from docx import Document

                        assert (
                            Document(target / "office" / f.kind / f.id.hex).paragraphs[0].text
                            == "Dual"
                        )
                        continue
                    tools.verify_pdf(
                        tools.Context(
                            target / "office" / f.kind / f.id.hex, {"pages": f.version}, None
                        )
                    )
            (folder / rows[-1][0]).write_bytes(b"tampered")
            try:
                backup.copy_assets(folder, folder.parent / "damaged", rows)
            except ValueError:
                pass
            else:
                raise AssertionError("corrupt object accepted")
    print("Joint restore OK", rev, counts, "objects", len(rows))


def produce(engine, owner, cid, mid):
    def do(name, args, stage):
        jid, new = service.register(engine, owner, cid, uuid4(), mid, name, args, True)
        assert new
        try:
            service.execute(engine, service.Entry(jid, owner[0], cid, stage), service.Limits())
        finally:
            storage.cleanup([("tmp", stage)])
        with Session(engine) as s:
            f = s.scalar(sa.select(OfficeFile).filter_by(job_id=jid))
            return f.id, storage.check(f)

    stage = uuid4()
    p = storage.path("tmp", stage)
    tools.create_pdf(tools.Context(p, {"pages": 1}, None))
    n = p.stat().st_size
    src, _ = do(
        "source.keep",
        {"name": "sample.pdf", "checksum": backup.sha(p), "size": n, "reserve": n},
        stage,
    )
    v1, _ = do("sample.pdf", {"pages": 1, "reserve": 65536, "source_id": str(src)}, uuid4())
    do("sample.pdf", {"pages": 2, "reserve": 65536, "previous_id": str(v1)}, uuid4())


def dual(engine, owner, cid, mid):
    import time

    from app.db.models import OfficeJob
    from app.office import pipeline

    params = {"intent": "generate", "formats": ["docx", "pdf"], "reserve": 8 << 20}
    jid, new = service.register(engine, owner, cid, uuid4(), mid, "office.compose", params, True)
    assert new
    with Session(engine) as db, db.begin():
        db.get(OfficeJob, jid).status = "running"
    e = service.Entry(jid, owner[0], cid, uuid4())
    stage = storage.path("tmp", e.stage)
    try:
        tools.rendering.write(
            stage.parent / "draft.json", {"title": "Dual", "paragraphs": ["Page 1"]}
        )
        for fmt in params["formats"]:
            ctx = tools.Context(stage, {"step": fmt}, None)
            tools.rendering.execute(ctx)
            tools.rendering.verify(ctx)
        pipeline.publish(engine, e, stage.parent, params, time.monotonic() + 30)
    finally:
        storage.cleanup([("tmp", e.stage)])
    try:
        migrate(engine, "20261221_0004", True)
    except RuntimeError as exc:
        assert "Dual output present" in str(exc)
    else:
        raise AssertionError("unsafe downgrade allowed")
    print("Dual output rollback guard OK")


def check_report(path, fmt):
    from io import BytesIO

    import pypdfium2 as pdf
    from docx import Document
    from openpyxl import load_workbook
    from pptx import Presentation

    blob = path.read_bytes()
    if fmt == "docx":
        assert Document(BytesIO(blob)).paragraphs[0].text
    elif fmt == "pptx":
        assert any(o.has_chart for s in Presentation(BytesIO(blob)).slides for o in s.shapes)
    elif fmt == "pdf":
        with pdf.PdfDocument(blob) as d:
            assert len(d) > 0
    else:
        assert fmt == "xlsx"
        book = load_workbook(BytesIO(blob))
        assert len(book.sheetnames) >= 3
        book.close()


def four(engine, owner, cid, mid):
    import shutil
    import time

    from app.db.models import OfficeJob
    from app.office import pipeline

    formats = ["xlsx", "docx", "pptx", "pdf"]
    params = {"intent": "compute", "formats": formats, "reserve": 48 << 20}
    jid, new = service.register(engine, owner, cid, uuid4(), mid, "office.compose", params, True)
    assert new
    with Session(engine) as db, db.begin():
        db.get(OfficeJob, jid).status = "running"
    entry = service.Entry(jid, owner[0], cid, uuid4())
    folder = storage.path("tmp", entry.stage).parent
    try:
        for fmt in formats:
            src = BASE.parent / ".local" / "office75-samples" / ("quality." + fmt)
            check_report(src, fmt)
            shutil.copyfile(src, folder / ("out." + fmt))
        pipeline.publish(engine, entry, folder, params, time.monotonic() + 30)
    finally:
        storage.cleanup([("tmp", entry.stage)])
    return jid


def large_outputs(engine, owner, cid, mid):
    import time

    from verify_office_capacity import large

    from app.db.models import OfficeJob
    from app.gateway.protocol import Reject
    from app.office import pipeline
    from app.office.capacity import OUTPUT_BYTES

    params = {
        "intent": "compute",
        "formats": ["xlsx", "docx", "pptx", "pdf"],
        "reserve": 4 * OUTPUT_BYTES,
    }
    jid, new = service.register(engine, owner, cid, uuid4(), mid, "office.compose", params, True)
    assert new
    with Session(engine) as db, db.begin():
        db.get(OfficeJob, jid).status = "running"
    entry = service.Entry(jid, owner[0], cid, uuid4())
    folder = storage.path("tmp", entry.stage).parent
    try:
        large(folder)
        output = folder / "out.pdf"
        data = output.read_bytes()
        with output.open("ab") as f:
            f.truncate(OUTPUT_BYTES + 1)
        try:
            pipeline.publish(engine, entry, folder, params, time.monotonic() + 30)
        except Reject:
            with Session(engine) as db:
                assert db.scalar(sa.select(OfficeFile).filter_by(job_id=jid)) is None
        else:
            raise AssertionError("Oversize accepted")
        output.write_bytes(data)
        pipeline.publish(engine, entry, folder, params, time.monotonic() + 30)
        with Session(engine) as db:
            assert (
                len(
                    [
                        storage.check(f)
                        for f in db.scalars(sa.select(OfficeFile).filter_by(job_id=jid))
                    ]
                )
                == 4
            )
        print("Oversize rejection and four large publications OK")
    finally:
        storage.cleanup([("tmp", entry.stage)])


def verify():
    if (
        not __debug__
        or os.getenv("DOCKER_HOST")
        or not docker("context", "inspect", "--format", "{{.Endpoints.docker.Host}}").startswith(
            ("npipe://", "unix://")
        )
    ):
        raise RuntimeError("Local Docker in verification mode only")
    if docker("inspect", "--format", '{{index .Config.Labels "huaxin.v11"}}', NAME) != "test":
        raise RuntimeError("Unexpected container")
    with tempfile.TemporaryDirectory() as temp, temporary_db() as engine:
        root = Path(temp) / "source"
        root.mkdir()
        os.environ["HX_CONVERSATION_DIR"] = str(root)
        migrate(engine, OLD)
        assert len(sa.inspect(engine).get_table_names()) == 18
        values = synthetic(engine, root)
        before = records(engine)
        roundtrip(engine, root, root.parent / "before", False)
        migrate(engine, "head")
        assert records(engine) == before
        migrate(engine, OLD, True)
        assert records(engine) == before
        migrate(engine, "head")
        assert records(engine) == before
        assert len(sa.inspect(engine).get_table_names()) == 20
        with engine.connect() as cx:
            assert (
                cx.exec_driver_sql("select version_num from alembic_version").scalar()
                == "20261221_0006"
            )
        print("Upgrade, rollback, upgrade preserved all seeded rows")
        produce(engine, *values)
        with engine.connect() as conn:
            rows = conn.exec_driver_sql(
                "select id,version,checksum from office_files order by id"
            ).all()
        migrate(engine, "20261221_0004", True)
        assert inventory(engine)[1] == [2, 1, 1, 3, 3]
        migrate(engine, "head")
        with engine.connect() as conn:
            assert (
                rows
                == conn.exec_driver_sql(
                    "select id,version,checksum from office_files where slot=0 order by id"
                ).all()
            )
        dual(engine, *values)
        roundtrip(engine, root, root.parent / "after", True)
        group = four(engine, *values)
        parent = root.parent / "four"
        parent.mkdir()
        roundtrip(engine, root, parent / "pack", True, group)
        print("4 recovered formats reopened")
        large_outputs(engine, *values)
        assert records(engine) == before
    print("Version links, PDF readback, corruption check and cleanup OK")


if __name__ == "__main__":
    verify()
