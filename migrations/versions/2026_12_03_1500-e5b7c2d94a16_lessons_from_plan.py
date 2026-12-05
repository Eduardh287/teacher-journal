"""lessons.from_plan

Revision ID: e5b7c2d94a16
Revises: d4a9b6e13f58
Create Date: 2026-12-03 15:00:00.000000

Етап 10 (імпорт планування): позначка уроків, створених імпортом, щоб не імпортувати двічі.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e5b7c2d94a16'
down_revision: Union[str, Sequence[str], None] = 'd4a9b6e13f58'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "lessons", sa.Column("from_plan", sa.Boolean(), server_default=sa.text("false"), nullable=False)
    )


def downgrade() -> None:
    op.drop_column("lessons", "from_plan")
