"""Permit two checked deliverables in one job. Old records always own slot zero."""

import sqlalchemy as sa

from alembic import op

revision = "20261221_0005"
down_revision = "20261221_0004"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "office_files", sa.Column("slot", sa.SmallInteger(), nullable=False, server_default="0")
    )
    op.drop_constraint(op.f("uq_office_files_job_id"), "office_files", type_="unique")
    op.create_check_constraint("slot", "office_files", "slot=0 or (slot=1 and kind='result')")
    op.create_unique_constraint(
        op.f("uq_office_files_job_id"), "office_files", ["job_id", "kind", "slot"]
    )


def downgrade():
    if op.get_bind().scalar(sa.text("select exists(select 1 from office_files where slot<>0)")):
        raise RuntimeError("Dual output present. Restore a matched backup instead.")
    op.drop_constraint(op.f("uq_office_files_job_id"), "office_files", type_="unique")
    op.drop_constraint(op.f("ck_office_files_slot"), "office_files", type_="check")
    op.create_unique_constraint(op.f("uq_office_files_job_id"), "office_files", ["job_id", "kind"])
    op.drop_column("office_files", "slot")
