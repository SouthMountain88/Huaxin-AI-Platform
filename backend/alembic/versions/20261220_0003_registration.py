"""Independent applications. Existing users retain their active/disabled state."""

import sqlalchemy as sa

from alembic import op

revision = "20261220_0003"
down_revision = "20261219_0002"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("users", sa.Column("employee_no", sa.String(64)))
    op.create_unique_constraint("uq_users_employee_no", "users", ["employee_no"])
    op.create_table(
        "registration_requests",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("username", sa.String(64), nullable=False),
        sa.Column("display_name", sa.String(128), nullable=False),
        sa.Column("employee_no", sa.String(64)),
        sa.Column("password_hash", sa.Text()),
        sa.Column("status", sa.Text(), nullable=False, server_default="pending"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("decided_at", sa.DateTime(timezone=True)),
        sa.Column("reviewer_id", sa.UUID(), sa.ForeignKey("users.id", ondelete="RESTRICT")),
        sa.Column(
            "user_id", sa.UUID(), sa.ForeignKey("users.id", ondelete="RESTRICT"), unique=True
        ),
        sa.Column("reason", sa.Text()),
        sa.CheckConstraint(
            "username=lower(btrim(username)) AND username<>'' AND btrim(display_name)<>''",
            name="identity",
        ),
        sa.CheckConstraint(
            "(status='pending' AND decided_at IS NULL AND reviewer_id IS NULL AND password_hash IS NOT NULL AND user_id IS NULL AND reason IS NULL) OR (status='approved' AND decided_at IS NOT NULL AND reviewer_id IS NOT NULL AND password_hash IS NULL AND user_id IS NOT NULL AND reason IS NULL) OR (status='rejected' AND decided_at IS NOT NULL AND reviewer_id IS NOT NULL AND user_id IS NULL AND reason IS NOT NULL AND btrim(reason)<>'')",
            name="decision",
        ),
    )
    op.create_index(
        "uq_registration_active_name",
        "registration_requests",
        ["username"],
        unique=True,
        postgresql_where=sa.text("password_hash IS NOT NULL"),
    )
    op.create_index(
        "uq_registration_pending_no",
        "registration_requests",
        ["employee_no"],
        unique=True,
        postgresql_where=sa.text("status='pending'"),
    )
    op.create_index(
        "ix_registration_status_time", "registration_requests", ["status", "created_at"]
    )


def downgrade():
    op.drop_table("registration_requests")
    op.drop_column("users", "employee_no")
