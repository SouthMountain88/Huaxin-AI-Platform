"""Four deliverables, no change to existing rows or original-file constraints."""

import sqlalchemy as sa

from alembic import op

revision = "20261221_0006"
down_revision = "20261221_0005"
branch_labels = None
depends_on = None


def replace(rule):
    op.drop_constraint(op.f("ck_office_files_slot"), "office_files", type_="check")
    op.create_check_constraint("slot", "office_files", rule)


def upgrade():
    replace("slot=0 or (slot between 1 and 3 and kind='result')")


def downgrade():
    if op.get_bind().scalar(sa.text("select exists(select 1 from office_files where slot>1)")):
        raise RuntimeError("Four-format release present. Restore a matched backup.")
    replace("slot=0 or (slot=1 and kind='result')")
