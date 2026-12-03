"""undated lessons, lesson position, notes

Revision ID: d4a9b6e13f58
Revises: c3f8a1d27e64
Create Date: 2026-12-03 10:00:00.000000

Етап 10: урок може бути без дати, порядок уроків задає порядковий номер (position), а не дата,
додано поле «Примітки». Існуючі журнали зберігають поточний порядок (семестр, дата, id).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd4a9b6e13f58'
down_revision: Union[str, Sequence[str], None] = 'c3f8a1d27e64'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

OLD_INDEX = "ix_lessons_journal_semester_date"
NEW_INDEX = "ix_lessons_journal_semester_position"
UNIQUE = "uq_lessons_journal_id_position"

BACKFILL_SQL = (
    "UPDATE lessons SET position = ranked.rn FROM ("
    "SELECT id, row_number() OVER (PARTITION BY journal_id ORDER BY semester, lesson_date, id) AS rn "
    "FROM lessons) AS ranked WHERE lessons.id = ranked.id"
)


def upgrade() -> None:
    op.add_column("lessons", sa.Column("position", sa.Integer(), nullable=True))
    op.execute(BACKFILL_SQL)
    op.alter_column("lessons", "position", nullable=False)
    # DEFERRABLE INITIALLY DEFERRED: зсув позицій усередині однієї транзакції не порушує унікальність.
    op.create_unique_constraint(
        UNIQUE, "lessons", ["journal_id", "position"], deferrable=True, initially="DEFERRED"
    )
    op.add_column("lessons", sa.Column("notes", sa.Text(), nullable=True))
    op.alter_column("lessons", "lesson_date", existing_type=sa.Date(), nullable=True)
    op.alter_column("extra_columns", "after_date", existing_type=sa.Date(), nullable=True)
    op.drop_index(OLD_INDEX, table_name="lessons")
    op.create_index(NEW_INDEX, "lessons", ["journal_id", "semester", "position"])


def downgrade() -> None:
    """Відмовляє, якщо є уроки чи стовпчики без дати: їх не можна повернути у схему з NOT NULL."""
    bind = op.get_bind()
    undated_lessons = bind.execute(sa.text("SELECT count(*) FROM lessons WHERE lesson_date IS NULL")).scalar()
    undated_columns = bind.execute(
        sa.text("SELECT count(*) FROM extra_columns WHERE after_date IS NULL")
    ).scalar()
    if undated_lessons or undated_columns:
        raise RuntimeError(
            "Не можна повернутися до старої схеми: є уроки без дати "
            f"({undated_lessons}) або стовпчики без дати ({undated_columns}). "
            "Спершу поставте їм дати або видаліть їх."
        )
    op.drop_index(NEW_INDEX, table_name="lessons")
    op.create_index(OLD_INDEX, "lessons", ["journal_id", "semester", "lesson_date"])
    op.alter_column("extra_columns", "after_date", existing_type=sa.Date(), nullable=False)
    op.alter_column("lessons", "lesson_date", existing_type=sa.Date(), nullable=False)
    op.drop_column("lessons", "notes")
    op.drop_constraint(UNIQUE, "lessons", type_="unique")
    op.drop_column("lessons", "position")
