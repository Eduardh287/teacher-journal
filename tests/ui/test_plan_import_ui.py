"""Імпорт планування (UI): перегляд, вибір рядків, замки семестрів, створення, помилки, кнопка. Лише фейки й offscreen."""
import pytest
from PySide6.QtCore import Qt

from journal.services.journal_types import JournalError
from journal.services.plan_import import ParsedPlan, PlanImportError, PlanRow
from journal.ui import plan_import_dialog
from journal.ui.plan_import_dialog import (
    COL_HOMEWORK,
    COL_NOTES,
    COL_SEMESTER,
    COL_TOPIC,
    COL_TYPE,
    PlanImportDialog,
    created_text,
    lessons_text,
)


def make_row(index, semester, topic=None, **kwargs):
    values = dict(
        index=index, number=index, semester=semester, lesson_date_text="", topic=topic or f"Тема {index}",
        homework="", notes="", lesson_type="regular", selected=True, topic_truncated=False,
    )
    values.update(kwargs)
    return PlanRow(**values)


def make_plan(first=3, second=2, has_semesters=True, warnings=None):
    rows = [make_row(i + 1, 1 if has_semesters else None) for i in range(first)]
    rows += [make_row(first + i + 1, 2 if has_semesters else None) for i in range(second)]
    return ParsedPlan(rows, has_semesters, warnings or [])


@pytest.fixture
def make_dialog(qtbot):
    def factory(plan, locked=frozenset(), importer=None):
        calls = []

        def default_importer(items):
            calls.append(items)
            counts: dict[int, int] = {}
            for item in items:
                counts[item.semester] = counts.get(item.semester, 0) + 1
            return counts

        dialog = PlanImportDialog(plan, set(locked), importer or default_importer)
        dialog.calls = calls
        qtbot.addWidget(dialog)
        dialog.show()
        return dialog

    return factory


def checked(dialog):
    return [dialog.table.item(i, 0).checkState() == Qt.CheckState.Checked for i in range(dialog.table.rowCount())]


# ---------- відмінювання ----------


@pytest.mark.parametrize(
    ("count", "text"),
    [(1, "1 урок"), (2, "2 уроки"), (4, "4 уроки"), (5, "5 уроків"), (11, "11 уроків"), (14, "14 уроків"),
     (21, "21 урок"), (22, "22 уроки"), (80, "80 уроків"), (94, "94 уроки")],
)
def test_lessons_plural(count, text):
    assert lessons_text(count) == text
    assert created_text(count) == f"Створено {text} з планування"


# ---------- перегляд ----------


def test_preview_shows_all_rows_and_columns(make_dialog):
    plan = make_plan(first=2, second=1)
    plan.rows[0].homework = "с. 17"
    plan.rows[0].notes = "нотатка"
    plan.rows[0].lesson_date_text = "02.09"
    plan.rows[1].lesson_type = "test"
    dialog = make_dialog(plan)
    table = dialog.table
    assert [table.horizontalHeaderItem(c).text() for c in range(8)] == [
        "☑", "№", "Семестр", "Тема", "Тип", "Д/з", "Примітки", "Дата"]
    assert table.rowCount() == 3
    assert table.item(0, COL_TOPIC).text() == "Тема 1"
    assert table.item(0, COL_HOMEWORK).text() == "с. 17" and table.item(0, COL_NOTES).text() == "нотатка"
    assert table.item(0, 7).text() == "02.09"
    assert [table.item(i, COL_SEMESTER).text() for i in range(3)] == ["I", "I", "II"]
    assert table.cellWidget(1, COL_TYPE).currentText() == "Контрольна робота"
    assert dialog.summary_label.text() == "Буде створено: I семестр — 2 уроки, II семестр — 1 урок"
    assert dialog.create_button.isEnabled() and not dialog.grab().isNull()


def test_initial_selection_follows_parser(make_dialog):
    plan = make_plan(first=2, second=1)
    plan.rows[1].selected = False
    dialog = make_dialog(plan)
    assert checked(dialog) == [True, False, True]
    assert dialog.summary_label.text() == "Буде створено: I семестр — 1 урок, II семестр — 1 урок"


def test_warnings_listed_and_truncated_marked(make_dialog):
    plan = make_plan(first=2, second=0, warnings=["Рядок 2: дату «абв» не розпізнано, урок буде без дати"])
    plan.rows[0].topic_truncated = True
    dialog = make_dialog(plan)
    assert dialog.warnings_label.isVisible() and "Рядок 2" in dialog.warnings_label.text()
    assert "скорочено" in dialog.table.item(0, COL_TOPIC).toolTip()
    assert dialog.table.item(0, COL_TOPIC).background().color().name() != dialog.table.item(1, COL_TOPIC).background().color().name()
    assert "Рядок 2" in dialog.table.item(1, 1).toolTip()
    assert not make_dialog(make_plan()).warnings_label.isVisible()


def test_edit_limits(make_dialog):
    dialog = make_dialog(make_plan(first=1, second=0))
    table = dialog.table
    for column, limit in ((COL_TOPIC, 255), (COL_HOMEWORK, 500), (COL_NOTES, 500)):
        table.openPersistentEditor(table.item(0, column))
        editor = table.cellWidget(0, column)
        assert editor.maxLength() == limit
    # колонки «№», «Семестр», «Дата» не редагуються
    for column in (1, COL_SEMESTER, 7):
        assert not table.item(0, column).flags() & Qt.ItemFlag.ItemIsEditable


def test_type_combo_is_not_clipped(make_dialog, qtbot):
    dialog = make_dialog(make_plan(first=2, second=0))
    qtbot.wait(50)  # дати таблиці розкласти віджети комірок
    for row in range(2):
        combo = dialog.table.cellWidget(row, COL_TYPE)
        assert dialog.table.rowHeight(row) >= combo.sizeHint().height()
        assert combo.height() >= combo.sizeHint().height()


def test_summary_is_not_page_title(make_dialog):
    assert make_dialog(make_plan()).summary_label.objectName() != "PageTitle"


# ---------- кнопки вибору ----------


def test_selection_buttons(make_dialog):
    dialog = make_dialog(make_plan(first=3, second=2))
    dialog.select_none_btn.click()
    assert checked(dialog) == [False] * 5
    assert dialog.summary_label.text() == "Буде створено: нічого" and not dialog.create_button.isEnabled()
    dialog.only_first_btn.click()
    assert checked(dialog) == [True, True, True, False, False]
    assert dialog.summary_label.text() == "Буде створено: I семестр — 3 уроки"
    dialog.only_second_btn.click()
    assert checked(dialog) == [False, False, False, True, True]
    assert dialog.summary_label.text() == "Буде створено: II семестр — 2 уроки"
    dialog.select_all_btn.click()
    assert checked(dialog) == [True] * 5 and dialog.create_button.isEnabled()


def test_checkbox_click_updates_summary_live(make_dialog):
    dialog = make_dialog(make_plan(first=3, second=0))
    dialog.table.item(0, 0).setCheckState(Qt.CheckState.Unchecked)
    assert dialog.summary_label.text() == "Буде створено: I семестр — 2 уроки"


def test_big_counts_use_correct_plural(make_dialog):
    dialog = make_dialog(make_plan(first=80, second=94))
    assert dialog.summary_label.text() == "Буде створено: I семестр — 80 уроків, II семестр — 94 уроки"


# ---------- замки ----------


def test_locked_semester_rows_disabled_and_skipped(make_dialog):
    dialog = make_dialog(make_plan(first=2, second=2), locked={1})
    assert checked(dialog) == [False, False, True, True]
    assert not dialog.table.item(0, COL_TOPIC).flags() & Qt.ItemFlag.ItemIsEnabled
    assert not dialog.table.cellWidget(0, COL_TYPE).isEnabled()
    assert dialog.table.item(2, COL_TOPIC).flags() & Qt.ItemFlag.ItemIsEnabled
    assert dialog.lock_hint.isVisible() and dialog.lock_hint.text() == "I семестр уже імпортовано — ці рядки пропущено"
    dialog.select_all_btn.click()  # заблоковані не вмикаються
    assert checked(dialog) == [False, False, True, True]
    assert dialog.summary_label.text() == "Буде створено: II семестр — 2 уроки"
    dialog.create_button.click()
    assert [item.semester for item in dialog.calls[0]] == [2, 2]


def test_locked_hint_for_second_and_both(make_dialog):
    assert make_dialog(make_plan(), locked={2}).lock_hint.text() == "II семестр уже імпортовано — ці рядки пропущено"
    both = make_dialog(make_plan(), locked={1, 2})
    assert both.lock_hint.text() == "I і II семестри вже імпортовано — ці рядки пропущено"
    assert not both.create_button.isEnabled() and both.summary_label.text() == "Буде створено: нічого"


def test_no_lock_no_hint(make_dialog):
    assert not make_dialog(make_plan()).lock_hint.isVisible()


# ---------- файл без семестрів ----------


def test_no_semester_combo(make_dialog):
    dialog = make_dialog(make_plan(first=2, second=1, has_semesters=False))
    assert dialog.semester_combo is not None
    assert [dialog.semester_combo.itemText(i) for i in range(2)] == ["I", "II"]
    assert not dialog.only_first_btn.isVisible() and not dialog.only_second_btn.isVisible()
    assert dialog.summary_label.text() == "Буде створено: I семестр — 3 уроки"
    dialog.semester_combo.setCurrentIndex(1)
    assert dialog.summary_label.text() == "Буде створено: II семестр — 3 уроки"
    assert {dialog.table.item(i, COL_SEMESTER).text() for i in range(3)} == {"II"}
    dialog.create_button.click()
    assert {item.semester for item in dialog.calls[0]} == {2}


def test_combo_semester_respects_lock(make_dialog):
    dialog = make_dialog(make_plan(first=2, second=0, has_semesters=False), locked={1})
    assert checked(dialog) == [False, False] and not dialog.create_button.isEnabled()
    dialog.semester_combo.setCurrentIndex(1)  # II не заблоковано → рядки знову доступні
    assert checked(dialog) == [True, True] and not dialog.lock_hint.isVisible()
    dialog.semester_combo.setCurrentIndex(0)
    assert checked(dialog) == [False, False] and dialog.lock_hint.isVisible()


def test_combo_hidden_when_file_has_semesters(make_dialog):
    assert make_dialog(make_plan()).semester_combo is None


# ---------- семестр за датою, номери рядків ----------


def test_dated_rows_without_file_semester_are_by_date(make_dialog):
    plan = make_plan(first=3, second=0, has_semesters=False)
    plan.rows[0].lesson_date_text = "20.09"
    plan.rows[1].lesson_date_text = "03.02"
    dialog = make_dialog(plan)
    assert [dialog.table.item(i, COL_SEMESTER).text() for i in range(3)] == ["за датою", "за датою", "I"]
    assert dialog.summary_label.text() == "Буде створено: I семестр — 1 урок, за датою — 2 уроки"
    dialog.semester_combo.setCurrentIndex(1)  # комбо впливає лише на рядок без дати
    assert [dialog.table.item(i, COL_SEMESTER).text() for i in range(3)] == ["за датою", "за датою", "II"]
    assert dialog.summary_label.text() == "Буде створено: II семестр — 1 урок, за датою — 2 уроки"
    dialog.create_button.click()
    assert [(i.semester, i.row_number) for i in dialog.calls[0]] == [(None, 1), (None, 2), (2, 3)]


def test_by_date_rows_ignore_locks_and_semester_buttons(make_dialog):
    plan = make_plan(first=1, second=1)
    plan.rows[0].semester = None
    plan.rows[0].lesson_date_text = "20.09"  # перед першим розділювачем
    dialog = make_dialog(plan, locked={1, 2})
    assert checked(dialog) == [True, False]  # «за датою» не блокується в UI — замок перевірить сервіс
    assert dialog.summary_label.text() == "Буде створено: за датою — 1 урок"
    dialog.only_first_btn.click()
    assert checked(dialog) == [False, False]
    dialog.select_all_btn.click()
    assert checked(dialog) == [True, False]


def test_rows_with_file_semester_keep_it_even_with_date(make_dialog):
    plan = make_plan(first=1, second=0)
    plan.rows[0].lesson_date_text = "20.09"
    dialog = make_dialog(plan)
    assert dialog.table.item(0, COL_SEMESTER).text() == "I"
    dialog.create_button.click()
    assert dialog.calls[0][0].semester == 1


def test_create_passes_preview_row_numbers(make_dialog):
    plan = make_plan(first=3, second=0)
    dialog = make_dialog(plan)
    dialog.table.item(0, 0).setCheckState(Qt.CheckState.Unchecked)
    dialog.create_button.click()
    assert [i.row_number for i in dialog.calls[0]] == [2, 3]


# ---------- створення ----------


def test_create_passes_edited_values(make_dialog, qtbot):
    plan = make_plan(first=2, second=1)
    plan.rows[0].lesson_date_text = "02.09"
    dialog = make_dialog(plan)
    dialog.table.item(0, COL_TOPIC).setText("Нова тема")
    dialog.table.item(0, COL_HOMEWORK).setText("§ 1")
    dialog.table.item(0, COL_NOTES).setText("увага")
    dialog.table.cellWidget(0, COL_TYPE).setCurrentIndex(dialog.table.cellWidget(0, COL_TYPE).findData("independent"))
    dialog.table.item(1, 0).setCheckState(Qt.CheckState.Unchecked)
    with qtbot.waitSignal(dialog.accepted):
        dialog.create_button.click()
    items = dialog.calls[0]
    assert [(i.semester, i.topic) for i in items] == [(1, "Нова тема"), (2, "Тема 3")]
    assert (items[0].homework, items[0].notes, items[0].lesson_type, items[0].lesson_date_text) == (
        "§ 1", "увага", "independent", "02.09")
    assert dialog.created == {1: 1, 2: 1}


def test_cancel_writes_nothing(make_dialog, qtbot):
    dialog = make_dialog(make_plan())
    with qtbot.waitSignal(dialog.rejected):
        dialog.reject()
    assert dialog.calls == [] and dialog.created == {}


def test_service_error_keeps_dialog_open(make_dialog):
    def failing(items):
        raise JournalError("Рядок 2 («Тема 2»): Дата належить іншому семестру")

    dialog = make_dialog(make_plan(), importer=failing)
    dialog.create_button.click()
    assert dialog.isVisible() and dialog.result() == 0
    assert dialog.error_label.isVisible() and "Рядок 2" in dialog.error_label.text()
    assert dialog.created == {}


def test_unexpected_error_shows_generic_text(make_dialog):
    def broken(items):
        raise RuntimeError("секрет")

    dialog = make_dialog(make_plan(), importer=broken)
    dialog.create_button.click()
    assert dialog.isVisible() and dialog.error_label.text() == plan_import_dialog.GENERIC_IMPORT_ERROR


# ---------- кнопка на панелі й сценарій сторінки ----------


def test_toolbar_button_is_before_export(page):
    assert page.import_plan_btn.text() == "Імпорт планування…"
    assert page.import_plan_btn.toolTip() == "Створити уроки з календарно-тематичного планування (.docx)"
    layout = page.import_plan_btn.parentWidget().layout()
    # кнопка у вкладеному layout панелі: порядок за геометрією — ліворуч від «Експорт в Excel…»
    assert page.import_plan_btn.geometry().right() < page.export_btn.geometry().left()
    assert page.import_plan_btn.geometry().left() > page.new_lesson_btn.geometry().right()
    assert layout is not None


@pytest.fixture
def flow(monkeypatch, page, tmp_path):
    """Підміна файлового діалогу, вікон помилок і діалогу перегляду; тест керує результатом."""
    state = {"path": tmp_path / "plan.docx", "errors": [], "previews": [], "plan": make_plan(first=2, second=1)}
    monkeypatch.setattr(plan_import_dialog, "choose_plan_file", lambda parent: state["path"])
    monkeypatch.setattr(plan_import_dialog, "show_plan_error", lambda parent, text: state["errors"].append(text))

    def parse(path):
        if isinstance(state["plan"], Exception):
            raise state["plan"]
        return state["plan"]

    monkeypatch.setattr(plan_import_dialog, "parse_plan", parse)

    def preview(parent, plan, locked, importer):
        state["previews"].append((plan, locked))
        if "result" in state:
            return state["result"]
        return importer_result(importer, plan)

    def importer_result(importer, plan):
        from journal.services.journal_types import PlanImportItem

        items = [PlanImportItem(r.semester, "", r.topic, "", "", "regular") for r in plan.rows]
        return importer(items)

    monkeypatch.setattr(plan_import_dialog, "run_preview", preview)
    return state


def test_page_import_creates_lessons_and_shows_banner(page, fake, flow):
    before = len(fake.lessons)
    page.import_plan_btn.click()
    assert len(fake.calls_of("import_plan")) == 1
    assert len(fake.lessons) == before + 3
    assert fake.calls_of("plan_semesters_locked")
    assert page.banner.isVisible() and page.banner.text() == "Створено 3 уроки з планування"
    assert flow["previews"][0][1] == set()


def test_page_passes_locked_semesters_to_preview(page, fake, flow):
    fake.plan_locked = {1}
    flow["result"] = None  # скасовано в діалозі
    page.import_plan_btn.click()
    assert flow["previews"][0][1] == {1}
    assert not fake.calls_of("import_plan") and not page.banner.isVisible()


def test_page_parse_error_shows_message_only(page, fake, flow):
    flow["plan"] = PlanImportError("Файл має бути у форматі .docx. Відкрийте його у Word і збережіть як .docx.")
    page.import_plan_btn.click()
    assert flow["errors"] == [str(flow["plan"])]
    assert not flow["previews"] and not fake.calls_of("import_plan")


def test_page_cancelled_file_dialog_does_nothing(page, fake, flow, monkeypatch):
    monkeypatch.setattr(plan_import_dialog, "choose_plan_file", lambda parent: None)
    page.import_plan_btn.click()
    assert not flow["previews"] and not fake.calls_of("plan_semesters_locked")


def test_page_service_error_propagates_to_dialog(page, fake, flow, monkeypatch):
    from journal.services.journal_types import PlanImportItem

    seen = {}

    def preview(parent, plan, locked, importer):
        fake.plan_locked = {1}  # семестр став «імпортованим» після відкриття діалогу
        with pytest.raises(JournalError) as info:
            importer([PlanImportItem(1, "", "Тема", "", "", "regular")])
        seen["error"] = str(info.value)
        return None

    monkeypatch.setattr(plan_import_dialog, "run_preview", preview)
    before = len(fake.lessons)
    page.import_plan_btn.click()
    assert "вже є уроки з планування" in seen["error"]
    assert len(fake.lessons) == before and not page.banner.isVisible()


def test_row_labels_show_plan_index_used_in_messages(make_dialog):
    plan = make_plan(first=2, second=1)
    plan.rows[0].number = None  # у файлі номера немає, а «Рядок N» у повідомленнях — це index
    plan.rows[2].number = 99  # номер з файлу не збігається з index
    dialog = make_dialog(plan)
    table = dialog.table
    assert table.verticalHeader().isVisible()
    assert [table.verticalHeaderItem(i).text() for i in range(3)] == ["1", "2", "3"]
    assert [row.index for row in plan.rows] == [1, 2, 3]
