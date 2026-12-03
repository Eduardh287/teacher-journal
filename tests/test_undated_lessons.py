"""Етап 10: уроки без дати, порядок за номером (position), примітки, попередження про порядок дат."""
from datetime import date

import pytest
from sqlalchemy import select

from journal.models import ExtraColumn, Lesson, Subject, Teacher
from journal.services.class_service import ClassService
from journal.services.export_service import build_export_table
from journal.services.journal_service import JournalService
from journal.services.journal_types import AUTO, MAX_NOTES, JournalError, LessonNotFound, SemesterConflict
from journal.services.semesters import SemesterBoundaries
from journal.services.settings_service import SettingsService
from journal.services.xlsx_writer import build_workbook

YEAR = "2026-2027"
S1 = [date(2026, 9, d) for d in (1, 2, 3, 4, 7)]
S2 = [date(2027, 2, d) for d in (1, 2, 3)]


@pytest.fixture
def svc(session):
    return JournalService(session)


@pytest.fixture
def teacher(session):
    t = Teacher(username="pytest_undated", password_hash="x", full_name="Викладач")
    session.add(t)
    session.flush()
    return t


@pytest.fixture
def journal(svc, session, teacher):
    school_class = ClassService(session).create_class(teacher.id, "9-А", YEAR)
    ClassService(session).add_student(teacher.id, school_class.id, "Учень Перший")
    subject = session.scalars(select(Subject).where(Subject.name == "Математика")).one()
    return svc.create_journal(teacher.id, school_class.id, subject.id)


def lesson(svc, teacher, journal, day=None, **kwargs):
    return svc.create_lesson(teacher.id, journal.id, day, **kwargs)


def order(svc, teacher, journal, semester=1):
    """id уроків семестру в порядку таблиці."""
    grid = svc.get_grid(teacher.id, journal.id, semester)
    return [x.id for x in grid.lessons]


def positions(session, journal):
    return [
        (row.semester, row.position)
        for row in session.scalars(
            select(Lesson).where(Lesson.journal_id == journal.id).order_by(Lesson.semester, Lesson.position)
        )
    ]


# ---------- AUTO: так само, як було за датою ----------


def test_auto_dated_lessons_sort_by_date(svc, teacher, journal):
    c = lesson(svc, teacher, journal, S1[2])
    a = lesson(svc, teacher, journal, S1[0])
    b = lesson(svc, teacher, journal, S1[1])
    d = lesson(svc, teacher, journal, S1[2])  # та сама дата — після попереднього
    assert order(svc, teacher, journal) == [a.id, b.id, c.id, d.id]
    assert [x.number for x in svc.get_grid(teacher.id, journal.id, 1).lessons] == [1, 2, 3, 4]


def test_auto_second_semester_numbers_continue(svc, teacher, journal):
    a = lesson(svc, teacher, journal, S2[0])
    b = lesson(svc, teacher, journal, S1[0])
    assert (b.number, svc.get_grid(teacher.id, journal.id, 2).lessons[0].number) == (1, 2)
    assert a.semester == 2 and b.semester == 1


def test_positions_stay_unique_and_ordered_after_inserts(svc, teacher, journal, session):
    for day in (S1[3], S1[0], S1[2], S1[1], S2[1], S1[4], S2[0]):
        lesson(svc, teacher, journal, day)
    session.flush()
    pos = [p for _, p in positions(session, journal)]
    assert len(set(pos)) == len(pos)


# ---------- без дати ----------


def test_undated_requires_semester(svc, teacher, journal):
    with pytest.raises(JournalError, match="Оберіть семестр"):
        lesson(svc, teacher, journal, None)
    with pytest.raises(JournalError):
        lesson(svc, teacher, journal, None, semester=3)


def test_date_and_semester_must_agree(svc, teacher, journal):
    with pytest.raises(JournalError):
        lesson(svc, teacher, journal, S1[0], semester=2)
    assert lesson(svc, teacher, journal, S1[0], semester=1).semester == 1


def test_undated_goes_to_end_of_semester(svc, teacher, journal):
    a = lesson(svc, teacher, journal, S1[0])
    u1 = lesson(svc, teacher, journal, None, semester=1, topic="Тема 2")
    u2 = lesson(svc, teacher, journal, None, semester=1)
    b = lesson(svc, teacher, journal, S1[1])  # за датою — після останнього датованого з датою ≤: після a
    assert order(svc, teacher, journal) == [a.id, b.id, u1.id, u2.id]
    info = svc.get_grid(teacher.id, journal.id, 1).lessons[2]
    assert info.lesson_date is None and info.topic == "Тема 2" and info.number == 3


def test_undated_in_other_semester(svc, teacher, journal):
    a = lesson(svc, teacher, journal, S1[0])
    u = lesson(svc, teacher, journal, None, semester=2)
    assert order(svc, teacher, journal, 2) == [u.id]
    assert u.number == 2 and a.number == 1


def test_dated_lands_after_last_earlier_dated_skipping_undated(svc, teacher, journal):
    a = lesson(svc, teacher, journal, S1[0])
    u = lesson(svc, teacher, journal, None, semester=1)
    c = lesson(svc, teacher, journal, S1[2])  # після a (u без дати — не береться до уваги), тобто перед u
    assert order(svc, teacher, journal) == [a.id, c.id, u.id]


def test_dated_before_everything_goes_to_start(svc, teacher, journal):
    b = lesson(svc, teacher, journal, S1[1])
    u = lesson(svc, teacher, journal, None, semester=1)
    a = lesson(svc, teacher, journal, S1[0])
    assert order(svc, teacher, journal) == [a.id, b.id, u.id]


# ---------- insert_after ----------


def test_insert_after_none_and_id(svc, teacher, journal, session):
    a, b, c = (lesson(svc, teacher, journal, d) for d in S1[:3])
    first = lesson(svc, teacher, journal, S1[4], insert_after=None)
    middle = lesson(svc, teacher, journal, None, semester=1, insert_after=a.id)
    assert order(svc, teacher, journal) == [first.id, a.id, middle.id, b.id, c.id]
    pos = [p for _, p in positions(session, journal)]
    assert len(set(pos)) == len(pos)
    assert first.number == 1 and middle.number == 3


def test_insert_after_first_of_empty_second_semester(svc, teacher, journal):
    a = lesson(svc, teacher, journal, S1[0])
    b = lesson(svc, teacher, journal, S2[0], insert_after=None)
    assert order(svc, teacher, journal, 2) == [b.id] and order(svc, teacher, journal, 1) == [a.id]


def test_insert_after_must_be_same_semester_and_journal(svc, teacher, journal, session):
    a = lesson(svc, teacher, journal, S1[0])
    with pytest.raises(JournalError):
        lesson(svc, teacher, journal, S2[0], insert_after=a.id)
    with pytest.raises(JournalError):
        lesson(svc, teacher, journal, S1[1], insert_after=987654321)
    other_class = ClassService(session).create_class(teacher.id, "9-Б", YEAR)
    subject = session.scalars(select(Subject).where(Subject.name == "Фізика")).one()
    other = svc.create_journal(teacher.id, other_class.id, subject.id)
    with pytest.raises(JournalError):
        lesson(svc, teacher, other, S1[1], insert_after=a.id)


def test_auto_is_sentinel_default(svc, teacher, journal):
    a = lesson(svc, teacher, journal, S1[1], insert_after=AUTO)
    assert repr(AUTO) == "AUTO" and a.number == 1


# ---------- примітки ----------


def test_notes_saved_cleaned_and_limited(svc, teacher, journal):
    created = lesson(svc, teacher, journal, S1[0], notes="  перенесено \n")
    assert created.notes == "перенесено"
    assert lesson(svc, teacher, journal, S1[1]).notes is None
    updated = svc.update_lesson(teacher.id, created.id, S1[0], "regular", None, notes="x" * MAX_NOTES)
    assert len(updated.notes) == MAX_NOTES
    with pytest.raises(JournalError, match="Примітки"):
        svc.update_lesson(teacher.id, created.id, S1[0], "regular", None, notes="x" * (MAX_NOTES + 1))
    with pytest.raises(JournalError, match="Примітки"):
        lesson(svc, teacher, journal, S1[2], notes="y" * (MAX_NOTES + 1))
    assert svc.get_grid(teacher.id, journal.id, 1).lessons[0].notes == "x" * MAX_NOTES
    assert svc.update_lesson(teacher.id, created.id, S1[0], "regular", None).notes is None


# ---------- update_lesson ----------


def test_update_date_does_not_move_lesson(svc, teacher, journal):
    a, b = lesson(svc, teacher, journal, S1[0]), lesson(svc, teacher, journal, S1[1])
    svc.update_lesson(teacher.id, a.id, S1[4], "regular", None)
    assert order(svc, teacher, journal) == [a.id, b.id]


def test_update_reposition_moves_to_date_place(svc, teacher, journal, session):
    a, b, c = (lesson(svc, teacher, journal, d) for d in S1[:3])
    svc.update_lesson(teacher.id, a.id, S1[4], "regular", None)
    svc.update_lesson(teacher.id, a.id, S1[4], "regular", None, reposition=True)
    assert order(svc, teacher, journal) == [b.id, c.id, a.id]
    pos = [p for _, p in positions(session, journal)]
    assert len(set(pos)) == len(pos)


def test_update_to_other_semester_moves_to_date_place(svc, teacher, journal):
    a = lesson(svc, teacher, journal, S1[0])
    x, y = lesson(svc, teacher, journal, S2[0]), lesson(svc, teacher, journal, S2[2])
    updated = svc.update_lesson(teacher.id, a.id, S2[1], "regular", None)
    assert updated.semester == 2
    assert order(svc, teacher, journal, 2) == [x.id, a.id, y.id]
    assert order(svc, teacher, journal, 1) == []
    assert updated.number == 2


def test_update_undated_changes_semester_to_end(svc, teacher, journal):
    x = lesson(svc, teacher, journal, S2[0])
    u = lesson(svc, teacher, journal, None, semester=1)
    moved = svc.update_lesson(teacher.id, u.id, None, "regular", None, semester=2)
    assert moved.semester == 2 and moved.lesson_date is None
    assert order(svc, teacher, journal, 2) == [x.id, u.id]
    # без явного семестру лишається у своєму
    kept = svc.update_lesson(teacher.id, u.id, None, "regular", "Тема")
    assert kept.semester == 2 and kept.topic == "Тема"


def test_update_sets_and_clears_date(svc, teacher, journal):
    a, u = lesson(svc, teacher, journal, S1[0]), lesson(svc, teacher, journal, None, semester=1)
    dated = svc.update_lesson(teacher.id, u.id, S1[3], "regular", None)
    assert dated.lesson_date == S1[3] and order(svc, teacher, journal) == [a.id, u.id]
    cleared = svc.update_lesson(teacher.id, a.id, None, "regular", None)
    assert cleared.lesson_date is None and cleared.semester == 1 and order(svc, teacher, journal) == [a.id, u.id]


def test_update_date_semester_mismatch_rejected(svc, teacher, journal):
    a = lesson(svc, teacher, journal, S1[0])
    with pytest.raises(JournalError):
        svc.update_lesson(teacher.id, a.id, S1[1], "regular", None, semester=2)
    assert svc.get_grid(teacher.id, journal.id, 1).lessons[0].lesson_date == S1[0]


def test_delete_does_not_renumber_positions(svc, teacher, journal, session):
    a, b, c = (lesson(svc, teacher, journal, d) for d in S1[:3])
    before = dict.fromkeys([a.id, c.id])
    svc.delete_lesson(teacher.id, b.id)
    assert [x.number for x in svc.get_grid(teacher.id, journal.id, 1).lessons] == [1, 2]
    assert [session.get(Lesson, i).position for i in before] == [1, 3]


def test_set_cell_on_undated_lesson(svc, teacher, journal, session):
    u = lesson(svc, teacher, journal, None, semester=1)
    student = svc.get_grid(teacher.id, journal.id, 1).students[0]
    assert svc.set_cell(teacher.id, u.id, student.id, "present", 9, None).grade == 9
    assert svc.set_cell(teacher.id, u.id, student.id, "absent", None, None).attendance == "absent"


# ---------- попередження ----------


def test_warning_none_when_in_order(svc, teacher, journal):
    lesson(svc, teacher, journal, S1[0])
    lesson(svc, teacher, journal, S1[2])
    assert svc.date_order_warning(teacher.id, journal.id, S1[1]) is None
    assert svc.date_order_warning(teacher.id, journal.id, None) is None
    assert svc.date_order_warning(teacher.id, journal.id, date(2026, 7, 10)) is None  # канікули


def test_warning_for_edited_undated_lesson_after_later_one(svc, teacher, journal):
    a = lesson(svc, teacher, journal, S1[0])
    b = lesson(svc, teacher, journal, date(2026, 9, 10))
    u = lesson(svc, teacher, journal, None, semester=1)
    text = svc.date_order_warning(teacher.id, journal.id, date(2026, 9, 5), lesson_id=u.id)
    assert text == "Урок № 3 (05.09) стоятиме після уроку № 2 з пізнішою датою (10.09)."
    assert svc.date_order_warning(teacher.id, journal.id, date(2026, 9, 11), lesson_id=u.id) is None
    assert a and b


def test_warning_edit_before_earlier_lesson(svc, teacher, journal):
    u = lesson(svc, teacher, journal, None, semester=1)
    b = lesson(svc, teacher, journal, date(2026, 9, 10), insert_after=u.id)
    text = svc.date_order_warning(teacher.id, journal.id, date(2026, 9, 12), lesson_id=u.id)
    assert text == "Урок № 1 (12.09) стоятиме перед уроком № 2 з ранішою датою (10.09)."
    assert b


def test_warning_for_new_lesson_with_explicit_place(svc, teacher, journal):
    a, b = lesson(svc, teacher, journal, S1[0]), lesson(svc, teacher, journal, S1[2])
    assert svc.date_order_warning(teacher.id, journal.id, S1[1]) is None  # AUTO — за датою
    text = svc.date_order_warning(teacher.id, journal.id, S1[1], insert_after=b.id)
    assert text == "Урок № 3 (02.09) стоятиме після уроку № 2 з пізнішою датою (03.09)."
    text = svc.date_order_warning(teacher.id, journal.id, S1[2], insert_after=None)
    assert text == "Урок № 1 (03.09) стоятиме перед уроком № 2 з ранішою датою (01.09)."
    assert a


def test_warning_other_semester_and_foreign_lesson(svc, teacher, journal):
    a = lesson(svc, teacher, journal, S1[0])
    assert svc.date_order_warning(teacher.id, journal.id, S2[0], lesson_id=a.id) is None  # переходить в інший семестр
    with pytest.raises(LessonNotFound):
        svc.date_order_warning(teacher.id, journal.id, S1[1], lesson_id=987654321)


# ---------- next_undated_lesson ----------


def test_next_undated_lesson(svc, teacher, journal):
    assert svc.next_undated_lesson(teacher.id, journal.id, 1) is None
    lesson(svc, teacher, journal, S1[0])
    u1 = lesson(svc, teacher, journal, None, semester=1, topic="Перша")
    lesson(svc, teacher, journal, None, semester=1, topic="Друга")
    u3 = lesson(svc, teacher, journal, None, semester=2)
    first = svc.next_undated_lesson(teacher.id, journal.id, 1)
    assert (first.id, first.topic, first.number) == (u1.id, "Перша", 2)
    assert svc.next_undated_lesson(teacher.id, journal.id, 2).id == u3.id
    svc.update_lesson(teacher.id, u1.id, S1[1], "regular", "Перша")
    assert svc.next_undated_lesson(teacher.id, journal.id, 1).topic == "Друга"


# ---------- стовпчики ----------


def test_column_on_undated_lesson_and_order(svc, teacher, journal, session):
    a = lesson(svc, teacher, journal, S1[0])
    u = lesson(svc, teacher, journal, None, semester=1)
    column = svc.create_column(teacher.id, journal.id, "thematic", u.id)
    assert column.after_date is None and column.semester == 1
    grid = svc.get_grid(teacher.id, journal.id, 1)
    assert [(c.kind, c.id) for c in grid.columns] == [
        ("lesson", a.id), ("lesson", u.id), ("thematic", column.id), ("semester", None)
    ]
    svc.update_lesson(teacher.id, u.id, S1[3], "regular", None)
    assert session.get(ExtraColumn, column.id).after_date == S1[3]
    svc.update_lesson(teacher.id, u.id, None, "regular", None, semester=2)
    stored = session.get(ExtraColumn, column.id)
    assert (stored.after_date, stored.semester) == (None, 2)


def test_unanchored_column_stands_at_semester_start(svc, teacher, journal):
    a, b = lesson(svc, teacher, journal, S1[0]), lesson(svc, teacher, journal, S1[1])
    column = svc.create_column(teacher.id, journal.id, "notebook", a.id)
    svc.delete_lesson(teacher.id, a.id)
    grid = svc.get_grid(teacher.id, journal.id, 1)
    assert [(c.kind, c.id) for c in grid.columns][:2] == [("notebook", column.id), ("lesson", b.id)]


# ---------- налаштування семестрів ----------


def test_semester_settings_skip_undated(svc, teacher, journal, session):
    lesson(svc, teacher, journal, S1[0])
    u = lesson(svc, teacher, journal, None, semester=1)
    column = svc.create_column(teacher.id, journal.id, "thematic", u.id)
    settings = SettingsService(session)
    settings.set_semesters(teacher.id, SemesterBoundaries(9, 11, 2, 5))  # недатовані не заважають
    assert session.get(Lesson, u.id).semester == 1
    assert session.get(ExtraColumn, column.id).semester == 1
    # датований урок у грудні дає конфлікт (і лише він)
    settings.set_semesters(teacher.id, SemesterBoundaries(9, 12, 1, 6))
    lesson(svc, teacher, journal, date(2026, 12, 1))
    with pytest.raises(SemesterConflict) as error:
        settings.set_semesters(teacher.id, SemesterBoundaries(9, 11, 2, 5))
    assert [c.lesson_date for c in error.value.conflicts] == [date(2026, 12, 1)]


# ---------- експорт ----------


def test_export_include_undated_option(svc, teacher, journal):
    a = lesson(svc, teacher, journal, S1[0], topic="Дати", notes="нотатка")
    u = lesson(svc, teacher, journal, None, semester=1, topic="Без дати", notes="з плану")
    column = svc.create_column(teacher.id, journal.id, "thematic", u.id)
    far = lesson(svc, teacher, journal, S2[0])
    start, end = date(2026, 9, 1), date(2026, 12, 31)

    plain = build_export_table(svc, teacher.id, journal.id, start, end, today=date(2026, 9, 30))
    assert [c.kind for c in plain.columns] == ["lesson", "semester"]
    assert [x.number for x in plain.lessons] == [1]

    full = build_export_table(svc, teacher.id, journal.id, start, end, today=date(2026, 9, 30), include_undated=True)
    assert [c.kind for c in full.columns] == ["lesson", "lesson", "thematic", "semester"]
    assert [c.date_text for c in full.columns[:2]] == ["01.09", ""]
    assert [(x.number, x.lesson_date, x.topic, x.notes) for x in full.lessons] == [
        (1, S1[0], "Дати", "нотатка"),
        (2, None, "Без дати", "з плану"),
    ]
    sheet = build_workbook(full)["Уроки"]
    assert [c.value for c in sheet[1]][-1] == "Примітки"
    assert [c.value for c in sheet[3]][:2] == [2, None] and sheet.cell(3, 6).value == "з плану"
    assert a and column and far

    # період, що не перетинає семестр недатованого уроку, його не бере навіть із прапорцем
    second = build_export_table(
        svc, teacher.id, journal.id, date(2027, 2, 1), date(2027, 2, 28), today=date(2027, 2, 1),
        include_undated=True,
    )
    assert [c.kind for c in second.columns if c.kind in ("lesson", "thematic")] == ["lesson"]
