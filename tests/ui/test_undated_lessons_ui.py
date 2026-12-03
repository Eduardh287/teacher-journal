"""Етап 10 (UI): уроки без дати, примітки, місце уроку, попередження про порядок дат, експорт.

Усі запитання (ask_choice / confirm) підмінюються: вікна не показуються й не блокують тест.
"""
from contextlib import nullcontext
from datetime import date

import pytest
from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import QLabel

from journal.services.class_service import default_school_year
from journal.services.journal_types import AUTO, MAX_NOTES, LessonInfo
from journal.ui import export_dialog, journal_dialogs, journal_grid, journals_page
from journal.ui.export_dialog import ExportDialog
from journal.ui.journal_dialogs import LessonDialog
from journal.ui.journal_grid import header_text
from journal.ui.lesson_panel import NO_DATE_TEXT
from tests.fakes.fake_journal_service import FakeJournalService
from tests.ui.conftest import type_text
from tests.ui.test_journal_grid import cell_of, sets, skip_if_vacation


def factory_for(service):
    return lambda: nullcontext(service)


def make_dialog(qtbot, service, lesson=None, **kwargs):
    dialog = LessonDialog(1, factory_for(service), 1, lesson, **kwargs)
    qtbot.addWidget(dialog)
    return dialog


def place_texts(dialog):
    return [dialog.place_combo.itemText(i) for i in range(dialog.place_combo.count())]


@pytest.fixture
def answers(monkeypatch):
    """Підміна ask_choice в усіх модулях UI: відповіді беруться з черги, запитання пишуться в `asked`."""
    state = {"queue": [], "asked": []}

    def fake_ask(parent, text, options, *, default=0):
        state["asked"].append((text, list(options)))
        return state["queue"].pop(0) if state["queue"] else len(options) - 1

    for module in (journal_dialogs, journal_grid, journals_page):
        monkeypatch.setattr(module, "ask_choice", fake_ask)
    return state


# --- діалог уроку ---


def test_dialog_has_new_fields(qtbot, fake):
    dialog = make_dialog(qtbot, fake)
    captions = [w.text() for w in dialog.findChildren(QLabel)]
    assert "ПРИМІТКИ" in captions and "МІСЦЕ" in captions and "СЕМЕСТР" in captions
    assert dialog.undated_check.text() == "Без дати"
    assert not dialog.undated_check.isChecked() and dialog.date_edit.isEnabled()
    assert dialog.semester_field.isHidden()


def test_undated_checkbox_disables_date_and_shows_semester(qtbot, fake):
    dialog = make_dialog(qtbot, fake)
    dialog.show()
    dialog.undated_check.setChecked(True)
    assert not dialog.date_edit.isEnabled()
    assert dialog.semester_field.isVisible()
    assert [dialog.semester_combo.itemText(i) for i in range(2)] == ["I", "II"]
    dialog.undated_check.setChecked(False)
    assert dialog.date_edit.isEnabled() and dialog.semester_field.isHidden()


def test_create_undated_lesson_with_notes(qtbot, fake):
    dialog = make_dialog(qtbot, fake, semester=1)
    dialog.undated_check.setChecked(True)
    dialog.semester_combo.setCurrentIndex(dialog.semester_combo.findData(2))
    dialog.topic_edit.setText("Вступ до кінематики")
    dialog.notes_edit.setPlainText("  принести лінійки  ")
    dialog._on_submit()
    assert dialog.result_info is not None
    assert dialog.result_info.lesson_date is None and dialog.result_info.semester == 2
    assert dialog.result_info.notes == "принести лінійки"
    assert fake.calls_detail[-1]["date"] is None and fake.calls_detail[-1]["semester"] == 2
    assert fake.calls_of("date_order_warning") == []  # без дати порядок дат не перевіряється


def test_notes_limit(qtbot, fake):
    dialog = make_dialog(qtbot, fake)
    dialog.notes_edit.setPlainText("я" * (MAX_NOTES + 30))
    assert len(dialog.notes_edit.toPlainText()) == MAX_NOTES


def test_place_combo_lists_lessons_of_semester(qtbot, fake):
    dialog = make_dialog(qtbot, fake, semester=1)
    assert place_texts(dialog) == [
        "За датою (автоматично)",
        "На початку семестру",
        "Після уроку № 1 · 02.09",
        "Після уроку № 2 · 09.09 · Квадратні рівняння",
    ]
    assert dialog.selected_place() is AUTO
    # другий семестр порожній: лише два типові варіанти
    dialog.undated_check.setChecked(True)
    dialog.semester_combo.setCurrentIndex(dialog.semester_combo.findData(2))
    assert place_texts(dialog) == ["За датою (автоматично)", "На початку семестру"]


def test_place_combo_follows_date_semester(qtbot, fake):
    dialog = make_dialog(qtbot, fake, semester=1, boundaries=fake.journal.boundaries)
    dialog.date_edit.setDate(QDate(2026, 2, 10))  # II семестр — уроків ще немає
    assert place_texts(dialog) == ["За датою (автоматично)", "На початку семестру"]
    dialog.date_edit.setDate(QDate(2025, 10, 10))
    assert len(place_texts(dialog)) == 4


def test_place_start_puts_lesson_first_after_warning(qtbot, fake, answers):
    dialog = make_dialog(qtbot, fake, semester=1)
    dialog.date_edit.setDate(QDate(2025, 9, 20))
    dialog.place_combo.setCurrentIndex(1)  # «На початку семестру»
    answers["queue"] = [0]  # «Зберегти так»
    dialog._on_submit()
    text, options = answers["asked"][-1]
    assert options == ["Зберегти так", "Поставити за датою", "Скасувати"]
    assert "стоятиме перед уроком № 2" in text
    assert dialog.result_info.number == 1 and dialog.result_info.lesson_date == date(2025, 9, 20)
    assert fake.calls_detail[-1]["insert_after"] is None


def test_warning_reposition_by_date_on_create(qtbot, fake, answers):
    dialog = make_dialog(qtbot, fake, semester=1)
    dialog.date_edit.setDate(QDate(2025, 9, 20))
    dialog.place_combo.setCurrentIndex(1)
    answers["queue"] = [1]  # «Поставити за датою»
    dialog._on_submit()
    assert fake.calls_detail[-1]["insert_after"] is AUTO
    assert dialog.result_info.number == 3


def test_warning_cancel_saves_nothing(qtbot, fake, answers):
    dialog = make_dialog(qtbot, fake, semester=1)
    dialog.date_edit.setDate(QDate(2025, 9, 20))
    dialog.place_combo.setCurrentIndex(1)
    answers["queue"] = [2]  # «Скасувати»
    dialog._on_submit()
    assert dialog.result_info is None and fake.calls_of("create_lesson") == []
    assert len(fake.lessons) == 2


def test_no_warning_when_order_is_fine(qtbot, fake, answers):
    dialog = make_dialog(qtbot, fake, semester=1)
    dialog.date_edit.setDate(QDate(2025, 9, 20))
    dialog._on_submit()
    assert answers["asked"] == [] and dialog.result_info.number == 3


def test_edit_date_warning_keep_and_reposition(qtbot, fake, answers):
    first = fake.lessons[0]["id"]
    lesson = fake.get_grid(1, 1, 1).lessons[0]
    dialog = make_dialog(qtbot, fake, lesson)
    dialog.date_edit.setDate(QDate(2025, 9, 20))  # після 2-го за датою, але стоїть першим
    answers["queue"] = [0]
    dialog._on_submit()
    assert "стоятиме перед уроком № 2" in answers["asked"][-1][0]
    assert fake.calls_detail[-1]["reposition"] is False
    assert [r["id"] for r in fake.lessons][0] == first  # урок не зрушив

    lesson = fake.get_grid(1, 1, 1).lessons[0]
    dialog = make_dialog(qtbot, fake, lesson)
    dialog.date_edit.setDate(QDate(2025, 9, 25))
    answers["queue"] = [1]
    dialog._on_submit()
    assert fake.calls_detail[-1]["reposition"] is True
    assert [r["id"] for r in fake.lessons][-1] == first


def test_edit_without_date_change_does_not_warn(qtbot, fake, answers):
    lesson = fake.get_grid(1, 1, 1).lessons[1]
    dialog = make_dialog(qtbot, fake, lesson)
    dialog.topic_edit.setText("Інша тема")
    dialog._on_submit()
    assert answers["asked"] == [] and fake.calls_of("date_order_warning") == []


def test_edit_undated_lesson_prefill_date(qtbot, fake):
    lid = fake.add_lesson(None, "regular", "Тема з плану", semester=1, notes="нотатка")
    lesson = next(x for x in fake.get_grid(1, 1, 1).lessons if x.id == lid)
    plain = make_dialog(qtbot, fake, lesson)
    assert plain.undated_check.isChecked() and not plain.date_edit.isEnabled()
    assert plain.notes_edit.toPlainText() == "нотатка" and plain.semester_combo.currentData() == 1
    dialog = make_dialog(qtbot, fake, lesson, prefill_date=date(2025, 11, 4))
    assert not dialog.undated_check.isChecked()
    assert dialog.date_edit.date().toPython() == date(2025, 11, 4)
    dialog._on_submit()
    assert dialog.result_info.lesson_date == date(2025, 11, 4)


def test_column_type_disables_lesson_fields(qtbot, fake):
    dialog = make_dialog(qtbot, fake)
    dialog.type_combo.setCurrentIndex(dialog.type_combo.findData("thematic"))
    assert not dialog.undated_check.isEnabled() and not dialog.notes_edit.isEnabled()
    assert not dialog.place_combo.isEnabled()
    dialog.type_combo.setCurrentIndex(dialog.type_combo.findData("regular"))
    assert dialog.undated_check.isEnabled() and dialog.notes_edit.isEnabled() and dialog.place_combo.isEnabled()


def test_edit_mode_has_no_place_combo(qtbot, fake):
    lesson = fake.get_grid(1, 1, 1).lessons[0]
    assert make_dialog(qtbot, fake, lesson).place_combo is None


# --- панель уроків і таблиця ---


@pytest.fixture
def planned(fake):
    """До фікстури fake (2 уроки з датою) додано урок без дати в I семестрі, ще й з примітками."""
    fake.add_lesson(None, "regular", "Закон Ома", semester=1, notes="потрібні лінійки")
    return fake


def test_panel_columns_and_undated_row(make_page, planned):
    page = make_page(planned)
    table = page.lesson_panel.table
    assert [table.horizontalHeaderItem(c).text() for c in range(table.columnCount())] == [
        "№", "Дата", "Тема", "Д/з", "Примітки",
    ]
    row = [table.item(2, c).text() for c in range(5)]
    assert row == ["3", NO_DATE_TEXT, "Закон Ома", "", "потрібні лінійки"]
    assert table.item(2, 1).toolTip().startswith("Урок № 3 · без дати")
    assert table.item(0, 1).text() == "02.09" and table.item(0, 4).text() == ""


def test_grid_header_for_undated(make_page, planned):
    page = make_page(planned)
    model = page.grid_view.grid_model
    undated = model.lessons[2]
    assert header_text(undated) == "—"
    assert model.headerData(2, Qt.Orientation.Horizontal) == "—"
    tip = model.headerData(2, Qt.Orientation.Horizontal, Qt.ItemDataRole.ToolTipRole)
    assert tip.startswith("Урок № 3 · без дати · Звичайний урок")
    assert not page.grid_view.horizontalHeader().grab().isNull()  # заголовок малюється без помилок


def test_first_mark_in_undated_lesson_asks_once(make_page, planned, answers):
    page = make_page(planned)
    view = page.grid_view
    view.select_cell(0, 2)
    answers["queue"] = [1]  # «Ні»
    type_text(view, "н")
    assert answers["asked"][-1] == ("Урок № 3 ще без дати. Поставити все одно?", ["Так", "Ні"])
    assert sets(planned) == [] and cell_of(page, 0, 2).attendance == "present"
    answers["queue"] = [0]  # «Так»
    type_text(view, "н")
    assert len(answers["asked"]) == 2 and cell_of(page, 0, 2).attendance == "absent"
    # далі в цьому уроці — без запитань, навіть в іншого учня й для оцінки
    view.select_cell(1, 2)
    type_text(view, "5")
    type_text(view, "х")
    assert len(answers["asked"]) == 2 and len(sets(planned)) == 3


def test_dated_lessons_never_ask(page, fake, answers):
    page.grid_view.select_cell(0, 0)
    type_text(page.grid_view, "н")
    type_text(page.grid_view, "5")
    assert answers["asked"] == [] and len(sets(fake)) == 2


def test_clearing_undated_cell_does_not_ask(make_page, planned, answers):
    planned.put_cell(1, 3, "absent")
    page = make_page(planned)
    page.grid_view.select_cell(0, 2)
    type_text(page.grid_view, "н")  # повторна «н» знімає позначку
    assert answers["asked"] == [] and cell_of(page, 0, 2).attendance == "present"


def test_delete_undated_lesson_confirmation(make_page, planned, monkeypatch):
    seen = []
    monkeypatch.setattr(journals_page, "confirm", lambda parent, text, ok: seen.append(text) or True)
    page = make_page(planned)
    page._on_delete_lesson(3)
    assert seen == ["Видалити урок № 3?"] and len(planned.lessons) == 2
    page._on_delete_lesson(1)
    assert seen[-1] == "Видалити урок 02.09.2025?"


def test_move_column_dialog_handles_undated(make_page, planned, monkeypatch):
    planned.add_column("thematic", 3)
    page = make_page(planned)
    seen = {}

    def fake_get_item(parent, title, text, items, current, editable):
        seen["items"] = list(items)
        return items[0], False

    monkeypatch.setattr(journals_page.QInputDialog, "getItem", staticmethod(fake_get_item))
    page._on_move_column(1)
    assert seen["items"][2] == "3. — · Закон Ома"


# --- новий урок / Ctrl+N: «наступна тема з плану» ---


@pytest.fixture
def today_page(make_page):
    today = skip_if_vacation()
    service = FakeJournalService(["А Б"], school_year=default_school_year(today))
    year = int(service.journal.school_year[:4])
    service.add_lesson(date(year, 9, 1), "regular", "Перший")
    return service, today


def plan_lesson(service, today, topic="Закон Ома"):
    semester = service._semester_of(today)
    return service.add_lesson(None, "regular", topic, semester=semester)


def test_ctrl_n_without_undated_does_not_ask(make_page, today_page, answers):
    service, _today = today_page
    page = make_page(service)
    page.new_lesson_today()
    assert answers["asked"] == [] and len(service.calls_of("create_lesson")) == 1


def test_ctrl_n_takes_planned_lesson(make_page, today_page, answers):
    service, today = today_page
    lid = plan_lesson(service, today)
    page = make_page(service)
    answers["queue"] = [0]  # «Так, поставити дату»
    page.new_lesson_today()
    text, options = answers["asked"][0]
    assert text.startswith("Взяти наступну тему з плану? Урок № ") and text.endswith(": Закон Ома")
    assert options == ["Так, поставити дату", "Ні, новий урок", "Скасувати"]
    assert service.calls_of("create_lesson") == []
    row = next(r for r in service.lessons if r["id"] == lid)
    assert row["date"] == today and row["topic"] == "Закон Ома"
    assert service.next_undated_lesson(1, 1, row["semester"]) is None


@pytest.mark.parametrize("choice", [0, 1, 2])
def test_ctrl_n_planned_lesson_date_order_warning(make_page, today_page, answers, choice):
    """Урок з плану стоїть ПЕРЕД уроком з ранішою датою: сьогоднішня дата порушує порядок → попередження."""
    service, today = today_page
    semester = service._semester_of(today)
    year = int(service.journal.school_year[:4])
    earlier = date(year, 9, 1) if semester == 1 else date(year + 1, 1, 10)
    if earlier >= today:
        pytest.skip("сьогодні надто близько до початку семестру")
    if semester == 2:
        service.add_lesson(earlier, "regular", "Ранній")
    lid = service.add_lesson(None, "regular", "Закон Ома", semester=semester, insert_after=None)
    page = make_page(service)
    answers["queue"] = [0, choice]  # «Так, поставити дату», потім відповідь на попередження
    page.new_lesson_today()
    warning, options = answers["asked"][1]
    assert "стоятиме перед уроком №" in warning and "з ранішою датою" in warning
    assert options == ["Зберегти так", "Поставити за датою", "Скасувати"]
    row = next(r for r in service.lessons if r["id"] == lid)
    if choice == 2:
        assert row["date"] is None and service.calls_of("update_lesson") == []
        return
    assert row["date"] == today and service.calls_detail[-1]["reposition"] is (choice == 1)
    moved = service.lessons.index(row) > 0
    assert moved is (choice == 1)


def test_ctrl_n_keep_new_lesson_and_cancel(make_page, today_page, answers):
    service, today = today_page
    plan_lesson(service, today)
    page = make_page(service)
    answers["queue"] = [2]  # «Скасувати»
    page.new_lesson_today()
    assert service.calls_of("create_lesson") == [] and service.calls_of("update_lesson") == []
    answers["queue"] = [1]  # «Ні, новий урок»
    page.new_lesson_today()
    assert len(service.calls_of("create_lesson")) == 1 and service.calls_of("update_lesson") == []


def test_new_lesson_button_planned_opens_dialog_with_today(make_page, today_page, answers, monkeypatch):
    service, today = today_page
    lid = plan_lesson(service, today)
    page = make_page(service)
    page._semester = service._semester_of(today)
    page.reload_grid()
    opened = []

    def fake_exec(dialog):
        opened.append(dialog)
        return 0  # відхилено

    monkeypatch.setattr(LessonDialog, "exec", fake_exec)
    answers["queue"] = [0]
    page.new_lesson_btn.click()
    assert len(opened) == 1 and opened[0].lesson.id == lid
    assert opened[0].date_edit.date().toPython() == today and not opened[0].undated_check.isChecked()
    # «Ні» — звичайний діалог нового уроку; «Скасувати» — нічого
    answers["queue"] = [1]
    page.new_lesson_btn.click()
    assert len(opened) == 2 and opened[1].lesson is None
    answers["queue"] = [2]
    page.new_lesson_btn.click()
    assert len(opened) == 2


def test_new_lesson_button_without_plan_opens_dialog_directly(page, answers, monkeypatch):
    opened = []
    monkeypatch.setattr(LessonDialog, "exec", lambda dialog: opened.append(dialog) or 0)
    page.new_lesson_btn.click()
    assert answers["asked"] == [] and len(opened) == 1 and opened[0].lesson is None


# --- експорт ---


def test_export_dialog_undated_option(qtbot, fake):
    dialog = ExportDialog(fake.journal, today=date(2026, 5, 20))
    qtbot.addWidget(dialog)
    dialog.show()
    assert dialog.skip_undated_radio.text() == "пропускати"
    assert dialog.show_undated_radio.text() == "показувати з порожньою датою"
    assert dialog.skip_undated_radio.isChecked() and not dialog.include_undated()
    dialog.show_undated_radio.setChecked(True)
    assert dialog.include_undated() and not dialog.skip_undated_radio.isChecked()
    assert "УРОКИ БЕЗ ДАТИ" in [w.text() for w in dialog.findChildren(QLabel)]
    assert not dialog.grab().isNull()


@pytest.mark.parametrize("show", [False, True])
def test_ask_period_returns_option(qtbot, fake, monkeypatch, show):
    def fake_exec(dialog):
        dialog.preset_combo.setCurrentIndex(dialog.preset_combo.findText("I семестр"))
        dialog.show_undated_radio.setChecked(show)
        return 1

    monkeypatch.setattr(ExportDialog, "exec", fake_exec)
    assert export_dialog.ask_period(None, fake.journal) == (date(2025, 9, 1), date(2025, 12, 31), show)


@pytest.mark.parametrize("show", [False, True])
def test_export_journal_passes_include_undated(fake, monkeypatch, tmp_path, show):
    fake.add_lesson(None, "regular", "Без дати", semester=1)
    seen = {}
    real = export_dialog.build_export_table

    def spy(api, teacher_id, journal_id, start, end, **kwargs):
        seen.update(kwargs)
        return real(api, teacher_id, journal_id, start, end, **kwargs)

    monkeypatch.setattr(export_dialog, "build_export_table", spy)
    monkeypatch.setattr(export_dialog, "ask_period", lambda parent, info: (date(2025, 9, 1), date(2025, 12, 31), show))
    monkeypatch.setattr(export_dialog, "choose_save_path", lambda parent, name: tmp_path / "out.xlsx")
    monkeypatch.setattr(export_dialog, "show_saved", lambda parent, path: None)
    written = {}
    monkeypatch.setattr(export_dialog, "write_export", lambda table, path: written.setdefault("table", table))
    export_dialog.export_journal(None, factory_for(fake), 1, fake.journal)
    assert seen == {"include_undated": show}
    table = written["table"]
    assert (len(table.lessons) == 3) is show
    undated = [x for x in table.lessons if x.lesson_date is None]
    assert len(undated) == (1 if show else 0)
