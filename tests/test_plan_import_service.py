"""Сервіс імпорту планування (етап 10): порядок, дати, «усе або нічого», блокування семестрів, міграція."""
from datetime import date

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, select, text

from journal.config import PROJECT_ROOT, get_test_database_url
from journal.models import Lesson, Subject, Teacher
from journal.services.class_service import ClassService
from journal.services.journal_service import JournalService
from journal.services.journal_types import JournalError, JournalNotFound, PlanImportItem
from journal.services.semesters import SemesterBoundaries
from journal.services.settings_service import SettingsService

YEAR = "2026-2027"


@pytest.fixture
def svc(session):
    return JournalService(session)


@pytest.fixture
def teacher(session):
    t = Teacher(username="pytest_plan", password_hash="x", full_name="Викладач")
    session.add(t)
    session.flush()
    return t


def make_journal(svc, session, teacher, name="9-А", subject="Математика"):
    school_class = ClassService(session).create_class(teacher.id, name, YEAR)
    subject_row = session.scalars(select(Subject).where(Subject.name == subject)).one()
    return svc.create_journal(teacher.id, school_class.id, subject_row.id)


@pytest.fixture
def journal(svc, session, teacher):
    return make_journal(svc, session, teacher)


def item(semester=1, topic="Тема", date_text="", homework="", notes="", kind="regular", row_number=None):
    return PlanImportItem(semester, date_text, topic, homework, notes, kind, row_number)


def grid_topics(svc, teacher, journal, semester):
    return [(x.topic, x.lesson_date) for x in svc.get_grid(teacher.id, journal.id, semester).lessons]


def test_import_creates_lessons_in_file_order(svc, teacher, journal, session):
    result = svc.import_plan(
        teacher.id, journal.id,
        [
            item(1, "А", homework="д/з А", notes="нотатка", kind="independent"),
            item(2, "Б"),
            item(1, "В"),
            item(2, "Г"),
        ],
    )
    assert result == {1: 2, 2: 2}
    assert [t for t, _ in grid_topics(svc, teacher, journal, 1)] == ["А", "В"]
    assert [t for t, _ in grid_topics(svc, teacher, journal, 2)] == ["Б", "Г"]
    first = svc.get_grid(teacher.id, journal.id, 1).lessons[0]
    assert (first.homework, first.notes, first.lesson_type, first.lesson_date, first.number) == (
        "д/з А", "нотатка", "independent", None, 1,
    )
    assert svc.get_grid(teacher.id, journal.id, 2).lessons[0].number == 3
    rows = session.scalars(select(Lesson).where(Lesson.journal_id == journal.id)).all()
    assert all(r.from_plan for r in rows)


def test_import_appends_after_existing_lessons_of_semester(svc, teacher, journal, session):
    d1 = svc.create_lesson(teacher.id, journal.id, date(2026, 9, 1), topic="Звичайний 1")
    d2 = svc.create_lesson(teacher.id, journal.id, date(2026, 9, 2), topic="Звичайний 2")
    s2 = svc.create_lesson(teacher.id, journal.id, date(2027, 2, 1), topic="Другий семестр")
    svc.import_plan(teacher.id, journal.id, [item(1, "П1"), item(1, "П2"), item(2, "П3")])
    assert [t for t, _ in grid_topics(svc, teacher, journal, 1)] == ["Звичайний 1", "Звичайний 2", "П1", "П2"]
    assert [t for t, _ in grid_topics(svc, teacher, journal, 2)] == ["Другий семестр", "П3"]
    assert (d1.number, d2.number, s2.number) == (1, 2, 3)
    session.flush()
    positions = [p for p in session.scalars(select(Lesson.position).where(Lesson.journal_id == journal.id))]
    assert len(set(positions)) == len(positions)
    session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))  # унікальність (journal_id, position) тримається


def test_import_into_semester_two_only_keeps_semester_one_untouched(svc, teacher, journal):
    first = svc.create_lesson(teacher.id, journal.id, date(2026, 9, 1), topic="Перший")
    svc.import_plan(teacher.id, journal.id, [item(2, "Б")])
    assert svc.get_grid(teacher.id, journal.id, 1).lessons[0].id == first.id
    assert [t for t, _ in grid_topics(svc, teacher, journal, 2)] == ["Б"]


def test_import_dates_use_school_year_and_keep_file_order(svc, teacher, journal):
    svc.import_plan(
        teacher.id, journal.id,
        [
            item(1, "Пізніша", "20.09"),
            item(1, "Раніша", "05.09.2026"),
            item(2, "Лютий", "3.2"),
            item(2, "Рік двома цифрами", "04.02.27"),
        ],
    )
    assert grid_topics(svc, teacher, journal, 1) == [
        ("Пізніша", date(2026, 9, 20)), ("Раніша", date(2026, 9, 5)),
    ]
    assert grid_topics(svc, teacher, journal, 2) == [
        ("Лютий", date(2027, 2, 3)), ("Рік двома цифрами", date(2027, 2, 4)),
    ]


@pytest.mark.parametrize(
    ("row", "message"),
    [
        (item(1, "Канікули", "10.07"), "канікули"),
        (item(1, "Не той рік", "05.09.2025"), "навчальному року"),
        (item(1, "Не той семестр", "03.02"), "іншому семестру"),
        (item(2, "Не той семестр", "05.09"), "іншому семестру"),
        (item(1, "Неіснуюча", "31.02"), "не розпізнано"),
        (item(1, "Сміття", "вересень"), "не розпізнано"),
        (item(3, "Семестр"), "1 або 2"),
    ],
)
def test_bad_row_aborts_everything_and_names_the_row(svc, teacher, journal, session, row, message):
    rows = [item(1, "Добрий"), item(2, "Теж добрий"), row]
    with pytest.raises(JournalError, match=message) as error:
        svc.import_plan(teacher.id, journal.id, rows)
    assert "Рядок 3" in str(error.value) and row.topic[:10] in str(error.value)
    assert session.scalars(select(Lesson).where(Lesson.journal_id == journal.id)).all() == []
    assert svc.plan_semesters_locked(teacher.id, journal.id) == set()


def test_too_long_topic_rejected_without_writes(svc, teacher, journal, session):
    with pytest.raises(JournalError, match="Рядок 2"):
        svc.import_plan(teacher.id, journal.id, [item(1, "Добрий"), item(1, "Т" * 256)])
    assert session.scalars(select(Lesson).where(Lesson.journal_id == journal.id)).all() == []


def test_failure_midway_leaves_nothing_even_with_existing_lessons(svc, teacher, journal, session):
    svc.create_lesson(teacher.id, journal.id, date(2026, 9, 1), topic="Є")
    with pytest.raises(JournalError):
        svc.import_plan(teacher.id, journal.id, [item(1, "А"), item(2, "Б", "10.07")])
    assert [t for t, _ in grid_topics(svc, teacher, journal, 1)] == ["Є"]
    assert grid_topics(svc, teacher, journal, 2) == []


def test_lock_is_per_semester(svc, teacher, journal):
    assert svc.plan_semesters_locked(teacher.id, journal.id) == set()
    svc.import_plan(teacher.id, journal.id, [item(1, "А")])
    assert svc.plan_semesters_locked(teacher.id, journal.id) == {1}
    with pytest.raises(JournalError, match="У I семестрі вже є уроки з планування. Щоб імпортувати знову, видаліть їх."):
        svc.import_plan(teacher.id, journal.id, [item(1, "Б"), item(2, "В")])
    assert grid_topics(svc, teacher, journal, 2) == []  # нічого не створено навіть для вільного семестру
    svc.import_plan(teacher.id, journal.id, [item(2, "В")])  # семестр II ще вільний
    assert svc.plan_semesters_locked(teacher.id, journal.id) == {1, 2}
    with pytest.raises(JournalError, match="У II семестрі"):
        svc.import_plan(teacher.id, journal.id, [item(2, "Г")])


def test_manual_lessons_do_not_lock(svc, teacher, journal):
    svc.create_lesson(teacher.id, journal.id, None, semester=1, topic="Вручну")
    assert svc.plan_semesters_locked(teacher.id, journal.id) == set()
    assert svc.import_plan(teacher.id, journal.id, [item(1, "З плану")]) == {1: 1}


def test_unlock_after_deleting_all_imported_lessons_of_semester(svc, teacher, journal):
    svc.import_plan(teacher.id, journal.id, [item(1, "А"), item(1, "Б"), item(2, "В")])
    first, second = svc.get_grid(teacher.id, journal.id, 1).lessons
    svc.delete_lesson(teacher.id, first.id)
    assert svc.plan_semesters_locked(teacher.id, journal.id) == {1, 2}  # ще лишився один
    svc.delete_lesson(teacher.id, second.id)
    assert svc.plan_semesters_locked(teacher.id, journal.id) == {2}
    assert svc.import_plan(teacher.id, journal.id, [item(1, "Знову")]) == {1: 1}


def test_another_journal_is_independent(svc, session, teacher, journal):
    other = make_journal(svc, session, teacher, "9-Б", "Фізика")
    svc.import_plan(teacher.id, journal.id, [item(1, "А")])
    assert svc.plan_semesters_locked(teacher.id, other.id) == set()
    assert svc.import_plan(teacher.id, other.id, [item(1, "А")]) == {1: 1}


def test_foreign_journal_not_found(svc, session, teacher, journal):
    stranger = Teacher(username="pytest_plan_other", password_hash="x", full_name="Інший")
    session.add(stranger)
    session.flush()
    with pytest.raises(JournalNotFound):
        svc.import_plan(stranger.id, journal.id, [item(1, "А")])
    with pytest.raises(JournalNotFound):
        svc.plan_semesters_locked(stranger.id, journal.id)


def test_empty_import_is_noop(svc, teacher, journal):
    assert svc.import_plan(teacher.id, journal.id, []) == {}
    assert svc.plan_semesters_locked(teacher.id, journal.id) == set()


def test_empty_texts_become_none(svc, teacher, journal):
    svc.import_plan(teacher.id, journal.id, [item(1, "  Тема  ", homework="  ", notes="")])
    lesson = svc.get_grid(teacher.id, journal.id, 1).lessons[0]
    assert (lesson.topic, lesson.homework, lesson.notes) == ("Тема", None, None)


# ---------- зауваження рецензії PR #34: номери рядків, семестр за датою ----------


def test_error_uses_row_number_of_preview_and_keeps_topic(svc, teacher, journal, session):
    rows = [item(1, "Добрий", row_number=4), item(1, "Канікулярна тема", "10.07", row_number=17)]
    with pytest.raises(JournalError, match="канікули") as error:
        svc.import_plan(teacher.id, journal.id, rows)
    assert "Рядок 17 («Канікулярна тема»)" in str(error.value)
    assert session.scalars(select(Lesson).where(Lesson.journal_id == journal.id)).all() == []


def test_error_falls_back_to_list_position_without_row_number(svc, teacher, journal):
    with pytest.raises(JournalError, match=r"Рядок 2 \(«Б»\)"):
        svc.import_plan(teacher.id, journal.id, [item(1, "А"), item(1, "Б", "10.07")])


def test_row_number_is_last_optional_field():
    positional = PlanImportItem(1, "", "Т", "", "", "regular")
    assert positional.row_number is None
    assert PlanImportItem(1, "", "Т", "", "", "regular", 5).row_number == 5


def test_semester_derived_from_date_when_none(svc, teacher, journal):
    result = svc.import_plan(
        teacher.id, journal.id,
        [
            item(None, "Вересень", "20.09"),
            item(None, "Лютий", "03.02"),
            item(2, "З файлу", "04.02"),
            item(None, "Грудень", "05.12.2026"),
        ],
    )
    assert result == {1: 2, 2: 2}
    assert grid_topics(svc, teacher, journal, 1) == [("Вересень", date(2026, 9, 20)), ("Грудень", date(2026, 12, 5))]
    assert grid_topics(svc, teacher, journal, 2) == [("Лютий", date(2027, 2, 3)), ("З файлу", date(2027, 2, 4))]


def test_semester_none_without_date_is_rejected(svc, teacher, journal, session):
    with pytest.raises(JournalError, match="1 або 2") as error:
        svc.import_plan(teacher.id, journal.id, [item(1, "Добрий"), item(None, "Без дати", row_number=9)])
    assert "Рядок 9" in str(error.value)
    assert session.scalars(select(Lesson).where(Lesson.journal_id == journal.id)).all() == []


@pytest.mark.parametrize(
    ("date_text", "message"),
    [("10.07", "канікули"), ("05.09.2025", "навчальному року"), ("вересень", "не розпізнано")],
)
def test_derived_semester_bad_date_names_the_row(svc, teacher, journal, session, date_text, message):
    with pytest.raises(JournalError, match=message) as error:
        svc.import_plan(teacher.id, journal.id, [item(1, "Добрий"), item(None, "Погана", date_text, row_number=6)])
    assert "Рядок 6 («Погана»)" in str(error.value)
    assert session.scalars(select(Lesson).where(Lesson.journal_id == journal.id)).all() == []


def test_derived_semester_respects_lock_before_any_write(svc, teacher, journal, session):
    svc.import_plan(teacher.id, journal.id, [item(1, "Уже є")])
    with pytest.raises(JournalError, match="У I семестрі вже є уроки з планування"):
        svc.import_plan(teacher.id, journal.id, [item(2, "Лютий"), item(None, "Вересень", "20.09")])
    assert [t for t, _ in grid_topics(svc, teacher, journal, 1)] == ["Уже є"]
    assert grid_topics(svc, teacher, journal, 2) == []
    assert svc.import_plan(teacher.id, journal.id, [item(None, "Лютий", "03.02")]) == {2: 1}


# ---------- зауваження рецензії PR #33 ----------


def test_shifting_insert_satisfies_deferred_unique_constraint(svc, teacher, journal, session):
    for day in (date(2026, 9, 1), date(2026, 9, 3), date(2027, 2, 1)):
        svc.create_lesson(teacher.id, journal.id, day)
    svc.create_lesson(teacher.id, journal.id, date(2026, 9, 2))  # зсуває позиції наступних уроків
    svc.create_lesson(teacher.id, journal.id, None, semester=1, insert_after=None)  # і на початок семестру
    session.flush()
    session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))


def test_boundary_change_places_moved_lesson_at_auto_slot(svc, session, teacher, journal):
    """Січневий урок переходить у I семестр: стає за датою (після грудневого), а не на старий номер,
    тобто перед уроком без дати, що стоїть наприкінці семестру."""
    sep = svc.create_lesson(teacher.id, journal.id, date(2026, 9, 1), topic="Вер")
    dec = svc.create_lesson(teacher.id, journal.id, date(2026, 12, 1), topic="Гру")
    undated = svc.create_lesson(teacher.id, journal.id, None, semester=1, topic="Без дати")
    jan = svc.create_lesson(teacher.id, journal.id, date(2027, 1, 15), topic="Січ")
    feb = svc.create_lesson(teacher.id, journal.id, date(2027, 2, 1), topic="Лют")
    assert jan.semester == 2
    SettingsService(session).set_semesters(teacher.id, SemesterBoundaries(9, 1, 2, 6))
    session.expire_all()
    assert [x.topic for x in svc.get_grid(teacher.id, journal.id, 1).lessons] == ["Вер", "Гру", "Січ", "Без дати"]
    assert [x.topic for x in svc.get_grid(teacher.id, journal.id, 2).lessons] == ["Лют"]
    assert (sep.id, dec.id, undated.id, feb.id) and session.get(Lesson, jan.id).semester == 1
    session.flush()
    session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))


def test_boundary_change_moving_several_lessons_keeps_date_order(svc, session, teacher, journal):
    svc.create_lesson(teacher.id, journal.id, date(2026, 9, 1), topic="Вер")
    svc.create_lesson(teacher.id, journal.id, date(2026, 12, 10), topic="Гру 10")
    svc.create_lesson(teacher.id, journal.id, date(2026, 12, 3), topic="Гру 3")
    svc.create_lesson(teacher.id, journal.id, date(2027, 1, 20), topic="Січ")
    SettingsService(session).set_semesters(teacher.id, SemesterBoundaries(9, 11, 12, 6))  # грудень -> II семестр
    session.expire_all()
    assert [x.topic for x in svc.get_grid(teacher.id, journal.id, 1).lessons] == ["Вер"]
    # у I семестрі грудня було два уроки в порядку «Гру 3» (за датою), «Гру 10»
    assert [x.topic for x in svc.get_grid(teacher.id, journal.id, 2).lessons] == ["Гру 3", "Гру 10", "Січ"]
    session.flush()
    session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))


# ---------- міграція ----------

REVISION = "e5b7c2d94a16"
PREVIOUS = "d4a9b6e13f58"


def _config() -> Config:
    cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
    cfg.attributes["database_url"] = get_test_database_url()
    cfg.attributes["skip_logging_config"] = True
    return cfg


def test_migration_adds_from_plan_with_false_default(engine):
    cfg = _config()
    engine.dispose()
    test_engine = create_engine(get_test_database_url())
    created: dict[str, int] = {}
    try:
        command.downgrade(cfg, PREVIOUS)
        assert "from_plan" not in {c["name"] for c in inspect(test_engine).get_columns("lessons")}
        with test_engine.begin() as conn:
            teacher = conn.execute(
                text("INSERT INTO teachers (username, password_hash, full_name) VALUES ('mig_fp', 'x', 'M') RETURNING id")
            ).scalar()
            created["teacher"] = teacher
            class_id = conn.execute(
                text("INSERT INTO classes (teacher_id, name, school_year) VALUES (:t, '9-П', '2026-2027') RETURNING id"),
                {"t": teacher},
            ).scalar()
            created["class"] = class_id
            subject = conn.execute(text("SELECT id FROM subjects ORDER BY id LIMIT 1")).scalar()
            journal = conn.execute(
                text("INSERT INTO journals (class_id, subject_id) VALUES (:c, :s) RETURNING id"),
                {"c": class_id, "s": subject},
            ).scalar()
            created["journal"] = journal
            conn.execute(
                text("INSERT INTO lessons (journal_id, lesson_date, semester, position) VALUES (:j, '2026-09-01', 1, 1)"),
                {"j": journal},
            )
        command.upgrade(cfg, "head")
        column = {c["name"]: c for c in inspect(test_engine).get_columns("lessons")}["from_plan"]
        assert column["nullable"] is False
        with test_engine.connect() as conn:
            assert conn.execute(text("SELECT from_plan FROM lessons WHERE journal_id = :j"), {"j": journal}).scalar() is False
        command.downgrade(cfg, PREVIOUS)
        assert "from_plan" not in {c["name"] for c in inspect(test_engine).get_columns("lessons")}
    finally:
        command.upgrade(cfg, "head")
        with test_engine.begin() as conn:  # лише рядки, створені цим тестом (за id)
            if created.get("journal"):
                conn.execute(text("DELETE FROM lessons WHERE journal_id = :j"), {"j": created["journal"]})
                conn.execute(text("DELETE FROM journals WHERE id = :j"), {"j": created["journal"]})
            if created.get("class"):
                conn.execute(text("DELETE FROM classes WHERE id = :c"), {"c": created["class"]})
            if created.get("teacher"):
                conn.execute(text("DELETE FROM teachers WHERE id = :t"), {"t": created["teacher"]})
        test_engine.dispose()


def test_migration_is_single_head():
    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(_config())
    assert script.get_revision(REVISION).down_revision == PREVIOUS
    assert script.get_heads() == [REVISION]
