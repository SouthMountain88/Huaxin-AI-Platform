"""office

Revision ID: 20261221_0004
Revises: 20261220_0003
Create Date: 2026-12-21 09:57:41.824501
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "20261221_0004"
down_revision = "20261220_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "office_jobs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("message_id", sa.Uuid(), nullable=True),
        sa.Column("submission_id", sa.Uuid(), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("tool", sa.Text(), nullable=False),
        sa.Column("params", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("request_ids", postgresql.ARRAY(sa.Uuid()), server_default="{}", nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("progress", sa.Integer(), server_default="0", nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(status in ('queued','running'))=(finished_at is null) and (status='cancelled')=(cancelled_at is not null) and (status='failed')=(error is not null)",
            name=op.f("ck_office_jobs_terminal"),
        ),
        sa.CheckConstraint(
            "progress between 0 and 100 and (status='succeeded')=(progress=100)",
            name=op.f("ck_office_jobs_progress"),
        ),
        sa.CheckConstraint(
            "status in ('queued','running','succeeded','failed','cancelled')",
            name=op.f("ck_office_jobs_status"),
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["conversations.id"],
            name=op.f("fk_office_jobs_conversation_id"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["message_id"],
            ["conversation_messages.id"],
            name=op.f("fk_office_jobs_message_id"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_office_jobs")),
        sa.UniqueConstraint(
            "conversation_id", "submission_id", name=op.f("uq_office_jobs_conversation_id")
        ),
    )
    op.create_index("ix_office_queue", "office_jobs", ["status", "created_at"], unique=False)
    op.create_table(
        "office_files",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("series_id", sa.Uuid(), nullable=False),
        sa.Column("parent_id", sa.Uuid(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("stored_bytes", sa.BigInteger(), nullable=False),
        sa.Column("checksum", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "kind in ('original','result') and (kind!='original' or version=1)",
            name=op.f("ck_office_files_kind"),
        ),
        sa.CheckConstraint(
            "stored_bytes>0 and checksum ~ '^[0-9a-f]{64}$'", name=op.f("ck_office_files_payload")
        ),
        sa.CheckConstraint(
            "version>=1 and (version=1)=(parent_id is null)", name=op.f("ck_office_files_version")
        ),
        sa.ForeignKeyConstraint(
            ["job_id"], ["office_jobs.id"], name=op.f("fk_office_files_job_id"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["parent_id"],
            ["office_files.id"],
            name=op.f("fk_office_files_parent_id"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_office_files")),
        sa.UniqueConstraint("job_id", "kind", name=op.f("uq_office_files_job_id")),
        sa.UniqueConstraint("series_id", "version", name=op.f("uq_office_files_series_id")),
    )
    op.create_index("ix_office_expires", "office_files", ["expires_at"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_office_expires", table_name="office_files")
    op.drop_table("office_files")
    op.drop_index("ix_office_queue", table_name="office_jobs")
    op.drop_table("office_jobs")
