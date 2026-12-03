"""Міграція «уроки без дати»: порядок існуючих уроків зберігається, downgrade працює на даних з датами
і відмовляє, якщо є уроки чи стовпчики без дати. Після тесту схема знову на head (журнал_test)."""
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

from journal.config import PROJECT_ROOT, get_test_database_url

REVISION = "d4a9b6e13f58"
PREVIOUS = "c3f8a1d27e64"


def _config() -> Config:
    cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
    cfg.attributes["database_url"] = get_test_database_url()
    cfg.attributes["skip_logging_config"] = True
    return cfg


def _seed_old_schema(conn) -> int:
    """Журнал з уроками, вставленими НЕ за датою (id не збігається з порядком дат); повертає journal_id."""
    teacher = conn.execute(
        text("INSERT INTO teachers (username, password_hash, full_name) VALUES ('mig_t', 'x', 'M') RETURNING id")
    ).scalar()
    class_id = conn.execute(
        text("INSERT INTO classes (teacher_id, name, school_year) VALUES (:t, '9-М', '2026-2027') RETURNING id"),
        {"t": teacher},
    ).scalar()
    subject = conn.execute(text("SELECT id FROM subjects ORDER BY id LIMIT 1")).scalar()
    journal = conn.execute(
        text("INSERT INTO journals (class_id, subject_id) VALUES (:c, :s) RETURNING id"),
        {"c": class_id, "s": subject},
    ).scalar()
    for lesson_date, semester in (("2027-02-01", 2), ("2026-09-10", 1), ("2026-09-02", 1), ("2026-10-01", 1)):
        conn.execute(
            text("INSERT INTO lessons (journal_id, lesson_date, semester) VALUES (:j, :d, :s)"),
            {"j": journal, "d": lesson_date, "s": semester},
        )
    return journal


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM extra_columns WHERE journal_id IN (SELECT j.id FROM journals j JOIN classes c ON c.id = j.class_id WHERE c.name = '9-М')"))
        conn.execute(text("DELETE FROM lessons WHERE journal_id IN (SELECT j.id FROM journals j JOIN classes c ON c.id = j.class_id WHERE c.name = '9-М')"))
        conn.execute(text("DELETE FROM journals WHERE class_id IN (SELECT id FROM classes WHERE name = '9-М')"))
        conn.execute(text("DELETE FROM classes WHERE name = '9-М'"))
        conn.execute(text("DELETE FROM teachers WHERE username = 'mig_t'"))


def test_upgrade_keeps_order_and_downgrade_works(engine):
    cfg = _config()
    engine.dispose()
    test_engine = create_engine(get_test_database_url())
    try:
        command.downgrade(cfg, PREVIOUS)
        columns = {c["name"] for c in inspect(test_engine).get_columns("lessons")}
        assert "position" not in columns and "notes" not in columns
        with test_engine.begin() as conn:
            journal = _seed_old_schema(conn)
        command.upgrade(cfg, "head")
        insp = inspect(test_engine)
        cols = {c["name"]: c for c in insp.get_columns("lessons")}
        assert cols["lesson_date"]["nullable"] is True
        assert cols["position"]["nullable"] is False
        assert cols["notes"]["nullable"] is True
        assert {c["name"]: c for c in insp.get_columns("extra_columns")}["after_date"]["nullable"] is True
        names = {i["name"] for i in insp.get_indexes("lessons")}
        assert "ix_lessons_journal_semester_position" in names
        assert "ix_lessons_journal_semester_date" not in names
        with test_engine.connect() as conn:
            rows = conn.execute(
                text("SELECT lesson_date::text, position FROM lessons WHERE journal_id = :j ORDER BY position"),
                {"j": journal},
            ).all()
            deferrable = conn.execute(
                text("SELECT condeferrable, condeferred FROM pg_constraint WHERE conname = 'uq_lessons_journal_id_position'")
            ).one()
        assert [r[0] for r in rows] == ["2026-09-02", "2026-09-10", "2026-10-01", "2027-02-01"]
        assert [r[1] for r in rows] == [1, 2, 3, 4]
        assert tuple(deferrable) == (True, True)
        command.downgrade(cfg, PREVIOUS)  # дані з датами — повертається без помилок
        assert "position" not in {c["name"] for c in inspect(test_engine).get_columns("lessons")}
    finally:
        command.upgrade(cfg, "head")
        _cleanup(test_engine)
        test_engine.dispose()


def test_downgrade_refuses_undated_lesson(engine):
    cfg = _config()
    engine.dispose()
    test_engine = create_engine(get_test_database_url())
    try:
        command.upgrade(cfg, "head")
        with test_engine.begin() as conn:
            journal = _seed_old_schema_new(conn)
        with pytest.raises(RuntimeError, match="без дати"):
            command.downgrade(cfg, PREVIOUS)
        # схема лишилась на head (транзакція міграції відкотилась)
        assert "position" in {c["name"] for c in inspect(test_engine).get_columns("lessons")}
        assert journal
    finally:
        _cleanup(test_engine)
        command.upgrade(cfg, "head")
        test_engine.dispose()


def test_downgrade_refuses_undated_column(engine):
    cfg = _config()
    engine.dispose()
    test_engine = create_engine(get_test_database_url())
    try:
        command.upgrade(cfg, "head")
        with test_engine.begin() as conn:
            journal = _seed_old_schema_new(conn, undated_lesson=False)
            conn.execute(
                text("INSERT INTO extra_columns (journal_id, kind, semester, after_date) VALUES (:j, 'thematic', 1, NULL)"),
                {"j": journal},
            )
        with pytest.raises(RuntimeError, match="без дати"):
            command.downgrade(cfg, PREVIOUS)
    finally:
        _cleanup(test_engine)
        command.upgrade(cfg, "head")
        test_engine.dispose()


def _seed_old_schema_new(conn, undated_lesson: bool = True) -> int:
    teacher = conn.execute(
        text("INSERT INTO teachers (username, password_hash, full_name) VALUES ('mig_t', 'x', 'M') RETURNING id")
    ).scalar()
    class_id = conn.execute(
        text("INSERT INTO classes (teacher_id, name, school_year) VALUES (:t, '9-М', '2026-2027') RETURNING id"),
        {"t": teacher},
    ).scalar()
    subject = conn.execute(text("SELECT id FROM subjects ORDER BY id LIMIT 1")).scalar()
    journal = conn.execute(
        text("INSERT INTO journals (class_id, subject_id) VALUES (:c, :s) RETURNING id"),
        {"c": class_id, "s": subject},
    ).scalar()
    conn.execute(
        text("INSERT INTO lessons (journal_id, lesson_date, position, semester) VALUES (:j, :d, 1, 1)"),
        {"j": journal, "d": None if undated_lesson else "2026-09-02"},
    )
    return journal


def test_revision_follows_previous():
    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(_config())
    assert script.get_revision(REVISION).down_revision == PREVIOUS
    assert len(script.get_heads()) == 1
