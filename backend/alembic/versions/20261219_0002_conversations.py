"""Private employee conversations, independent of usage retention."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "20261219_0002"
down_revision = "20261217_0001"
branch_labels = None
depends_on = None


def upgrade():
    def common():
        return (
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
        )

    def parent():
        return sa.Column(
            "conversation_id",
            sa.Uuid(),
            sa.ForeignKey("conversations.id", ondelete="CASCADE"),
            nullable=False,
        )

    op.create_table(
        "conversations",
        *common(),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("title", sa.String(96), nullable=False),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_index("ix_conversation_recent", "conversations", ["user_id", "updated_at", "id"])
    op.create_table(
        "conversation_messages",
        *common(),
        parent(),
        sa.Column("position", sa.Integer, nullable=False),
        sa.Column("submission_id", sa.Uuid(), nullable=False),
        sa.Column("request_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.String(12), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("details", JSONB(), nullable=False),
        sa.UniqueConstraint("conversation_id", "position", name="uq_conversation_position"),
        sa.UniqueConstraint("submission_id", "role", name="uq_submission_role"),
        sa.CheckConstraint(
            "role IN ('user','assistant') AND position > 0", name="valid_role_position"
        ),
        sa.CheckConstraint(
            "status IN ('sent','generating','completed','stopped','incomplete')",
            name="valid_status",
        ),
    )
    op.create_index("ix_message_request", "conversation_messages", ["request_id"])
    op.create_table(
        "conversation_attachments",
        *common(),
        parent(),
        sa.Column(
            "message_id",
            sa.Uuid(),
            sa.ForeignKey("conversation_messages.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("size", sa.Integer, nullable=False),
        sa.Column("stored_bytes", sa.Integer, nullable=False),
        sa.Column("checksum", sa.String(64), nullable=False),
        sa.CheckConstraint("size > 0 AND stored_bytes > 0", name="valid_sizes"),
    )
    op.create_index(
        "ix_conversation_attachments_conversation_id",
        "conversation_attachments",
        ["conversation_id"],
    )


def downgrade():
    for table in ("conversation_attachments", "conversation_messages", "conversations"):
        op.drop_table(table)
