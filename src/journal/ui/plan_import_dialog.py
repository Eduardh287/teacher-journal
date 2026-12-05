"""Імпорт календарно-тематичного планування (UI): вибір файлу, перегляд рядків, створення уроків.

Специфікація: docs/specs/stage-10-plan-import.md, розділ C. Розбір файлу — чисте читання (без БД);
до «Створити уроки» нічого не записується. Створення йде через `importer` (замикання сторінки журналу:
один виклик JournalService.import_plan у своїй транзакції). Функції choose_plan_file / show_plan_error /
run_preview винесено окремо, щоб тести підміняли їх (без справжніх вікон і файлових діалогів).
"""
import re
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QStandardPaths, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QMessageBox,
    QStyledItemDelegate,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from journal.logging_setup import log_failure
from journal.services.grid_text import LESSON_TYPES, plural
from journal.services.journal_types import JournalError, PlanImportItem
from journal.services.plan_import import (
    MAX_HOMEWORK,
    MAX_NOTES,
    MAX_TOPIC,
    ParsedPlan,
    PlanImportError,
    PlanRow,
    parse_plan,
)
from journal.ui import theme
from journal.ui.widgets import button, error_label, label

FILE_FILTER = "Документ Word (*.docx)"
GENERIC_IMPORT_ERROR = "Не вдалося створити уроки. Спробуйте ще раз."
ROMAN = {1: "I", 2: "II"}
BY_DATE = "за датою"  # семестр рядка без семестру в файлі, але з датою визначає сервіс за датою
MAX_SHOWN_WARNINGS = 8

COL_CHECK, COL_NUMBER, COL_SEMESTER, COL_TOPIC, COL_TYPE, COL_HOMEWORK, COL_NOTES, COL_DATE = range(8)
HEADERS = ["☑", "№", "Семестр", "Тема", "Тип", "Д/з", "Примітки", "Дата"]
CELL_WIDGET_MARGIN = 14  # відступи комірки в темі: padding 6+6 і нижня рамка 1 (+ запас) — віджет комірки менший за рядок
LIMITS = {COL_TOPIC: MAX_TOPIC, COL_HOMEWORK: MAX_HOMEWORK, COL_NOTES: MAX_NOTES}

Importer = Callable[[list[PlanImportItem]], dict[int, int]]


def lessons_text(count: int) -> str:
    """«1 урок», «3 уроки», «5 уроків», «11 уроків»."""
    return f"{count} {plural(count, 'урок', 'уроки', 'уроків')}"


def created_text(count: int) -> str:
    """Текст банера після імпорту: «Створено 3 уроки з планування»."""
    return f"Створено {lessons_text(count)} з планування"


class _LimitDelegate(QStyledItemDelegate):
    """Редактор клітинки з обмеженням довжини за стовпцем (255 / 500 / 500)."""

    def createEditor(self, parent, option, index):  # noqa: N802 (Qt API)
        editor = super().createEditor(parent, option, index)
        limit = LIMITS.get(index.column())
        if isinstance(editor, QLineEdit) and limit:
            editor.setMaxLength(limit)
        return editor


class PlanImportDialog(QDialog):
    """Великий вікно-перегляд рядків планування з вибором, правкою й підсумком."""

    def __init__(
        self,
        plan: ParsedPlan,
        locked_semesters: set[int],
        importer: Importer,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Імпорт планування")
        self.resize(1180, 680)
        self.setSizeGripEnabled(True)
        self.plan = plan
        self.locked = set(locked_semesters)
        self._importer = importer
        self.created: dict[int, int] = {}
        self._row_locked: list[bool] = [False] * len(plan.rows)
        self._needs_combo = (not plan.has_semesters) or any(r.semester is None for r in plan.rows)

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(10)
        root.addWidget(label("Імпорт планування", object_name="EmptyTitle"))

        self.semester_combo: QComboBox | None = None
        if self._needs_combo:
            caption = "Семестр для всіх уроків:" if not plan.has_semesters else "Семестр для рядків без семестру:"
            self.semester_combo = QComboBox()
            self.semester_combo.addItem("I", 1)
            self.semester_combo.addItem("II", 2)
            row = QHBoxLayout()
            row.addWidget(label(caption))
            row.addWidget(self.semester_combo)
            row.addStretch(1)
            root.addLayout(row)
            self.semester_combo.currentIndexChanged.connect(self._on_semester_chosen)

        self.warnings_label = label("", wrap=True)
        self.warnings_label.setStyleSheet(f"color: {theme.color('mark_sick')};")
        self.warnings_label.setVisible(False)
        root.addWidget(self.warnings_label)
        self.lock_hint = label("", muted=True, wrap=True)
        self.lock_hint.setVisible(False)
        root.addWidget(self.lock_hint)

        root.addLayout(self._build_selection_bar())
        self.table = self._build_table()
        root.addWidget(self.table, 1)

        self.summary_label = label("")
        summary_font = self.summary_label.font()
        summary_font.setBold(True)
        self.summary_label.setFont(summary_font)
        root.addWidget(self.summary_label)
        self.error_label = error_label()
        root.addWidget(self.error_label)

        cancel = button("Скасувати")
        cancel.clicked.connect(self.reject)
        self.create_button = button("Створити уроки", variant="primary")
        self.create_button.setMinimumHeight(40)
        self.create_button.clicked.connect(self._on_create)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(cancel)
        buttons.addWidget(self.create_button)
        root.addLayout(buttons)

        self._show_warnings()
        self._apply_locks(initial=True)
        self.table.itemChanged.connect(self._on_item_changed)

    # ------------------------------------------------------------------
    # Побудова
    # ------------------------------------------------------------------

    def _build_selection_bar(self) -> QHBoxLayout:
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.select_all_btn = button("Вибрати все")
        self.select_none_btn = button("Зняти все")
        self.select_all_btn.clicked.connect(lambda: self._select(None))
        self.select_none_btn.clicked.connect(lambda: self._select(set()))
        bar.addWidget(self.select_all_btn)
        bar.addWidget(self.select_none_btn)
        self.only_first_btn = button("Лише I семестр")
        self.only_second_btn = button("Лише II семестр")
        self.only_first_btn.clicked.connect(lambda: self._select({1}))
        self.only_second_btn.clicked.connect(lambda: self._select({2}))
        for semester_button in (self.only_first_btn, self.only_second_btn):
            semester_button.setVisible(self.plan.has_semesters)  # без розділювачів «лише семестр» не має сенсу
            bar.addWidget(semester_button)
        bar.addStretch(1)
        return bar

    def _build_table(self) -> QTableWidget:
        rows = self.plan.rows
        table = QTableWidget(len(rows), len(HEADERS))
        table.setHorizontalHeaderLabels(HEADERS)
        # підпис рядка = PlanRow.index: саме на нього посилаються «Рядок N» у помилках і попередженнях
        # (колонка «№» показує номер із файлу, який часто порожній)
        table.setVerticalHeaderLabels([str(row.index) for row in rows])
        table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        table.verticalHeader().setMinimumWidth(36)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setItemDelegate(_LimitDelegate(table))
        table.setAlternatingRowColors(False)
        table.setWordWrap(False)
        header = table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(COL_TOPIC, QHeaderView.ResizeMode.Stretch)
        for column, width in ((COL_CHECK, 40), (COL_NUMBER, 50), (COL_SEMESTER, 90), (COL_TYPE, 210),
                              (COL_HOMEWORK, 180), (COL_NOTES, 150), (COL_DATE, 90)):
            table.setColumnWidth(column, width)
        warned = self._warned_rows()
        # рядки мають вміщувати комбо «Тип» (у темі в нього відступи 8/10 px), інакше текст обрізається
        row_height = 0
        warn_bg = QColor(theme.color("mark_sick_soft"))
        for position, row in enumerate(rows):
            table.setItem(position, COL_CHECK, self._check_item())
            number = self._readonly_item("" if row.number is None else str(row.number))
            table.setItem(position, COL_NUMBER, number)
            if row.index in warned:
                number.setBackground(warn_bg)
                number.setToolTip("\n".join(warned[row.index]))
            table.setItem(position, COL_SEMESTER, self._readonly_item(""))
            topic = self._text_item(row.topic)
            topic.setToolTip(row.topic)
            if row.topic_truncated:
                topic.setBackground(warn_bg)
                topic.setToolTip(f"Тему скорочено до {MAX_TOPIC} символів.\n{row.topic}")
            table.setItem(position, COL_TOPIC, topic)
            combo = QComboBox()
            for code, (name, _abbr) in LESSON_TYPES.items():
                combo.addItem(name, code)
            combo.setCurrentIndex(max(combo.findData(row.lesson_type), 0))
            table.setCellWidget(position, COL_TYPE, combo)
            combo.ensurePolished()  # sizeHint з урахуванням стилів теми
            row_height = max(row_height, combo.sizeHint().height() + CELL_WIDGET_MARGIN)
            table.setItem(position, COL_HOMEWORK, self._text_item(row.homework))
            table.setItem(position, COL_NOTES, self._text_item(row.notes))
            table.setItem(position, COL_DATE, self._readonly_item(row.lesson_date_text))
        if row_height:
            table.verticalHeader().setDefaultSectionSize(row_height)
            for position in range(len(rows)):
                table.setRowHeight(position, row_height)
        return table

    @staticmethod
    def _check_item() -> QTableWidgetItem:
        item = QTableWidgetItem()
        item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsSelectable)
        item.setCheckState(Qt.CheckState.Unchecked)
        return item

    @staticmethod
    def _readonly_item(text: str) -> QTableWidgetItem:
        item = QTableWidgetItem(text)
        item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
        return item

    @staticmethod
    def _text_item(text: str) -> QTableWidgetItem:
        item = QTableWidgetItem(text)
        item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEditable)
        return item

    def _warned_rows(self) -> dict[int, list[str]]:
        """Попередження розбору за номером рядка («Рядок N: …»)."""
        found: dict[int, list[str]] = {}
        for text in self.plan.warnings:
            match = re.match(r"Рядок (\d+)", text)
            if match:
                found.setdefault(int(match.group(1)), []).append(text)
        return found

    def _show_warnings(self) -> None:
        warnings = self.plan.warnings
        if not warnings:
            return
        shown = list(warnings[:MAX_SHOWN_WARNINGS])
        if len(warnings) > MAX_SHOWN_WARNINGS:
            shown.append(f"… і ще {len(warnings) - MAX_SHOWN_WARNINGS}")
        self.warnings_label.setText("\n".join(shown))
        self.warnings_label.setVisible(True)

    # ------------------------------------------------------------------
    # Семестри, блокування, вибір
    # ------------------------------------------------------------------

    def is_by_date(self, row: PlanRow) -> bool:
        """Рядок без семестру у файлі, але з датою: семестр визначить сервіс за датою."""
        return row.semester is None and bool(row.lesson_date_text)

    def effective_semester(self, row: PlanRow) -> int:
        if row.semester is not None:
            return row.semester
        return int(self.semester_combo.currentData()) if self.semester_combo is not None else 1

    def _on_semester_chosen(self) -> None:
        self._apply_locks(initial=False)

    def _apply_locks(self, *, initial: bool) -> None:
        """Оновлює колонку «Семестр», вимикає й знімає позначки з рядків уже імпортованих семестрів."""
        table = self.table
        table.blockSignals(True)
        blocked: set[int] = set()
        for position, row in enumerate(self.plan.rows):
            by_date = self.is_by_date(row)
            semester = self.effective_semester(row)
            table.item(position, COL_SEMESTER).setText(BY_DATE if by_date else ROMAN[semester])
            is_locked = not by_date and semester in self.locked  # за датою — замок перевірить сервіс
            check = table.item(position, COL_CHECK)
            if is_locked:
                blocked.add(semester)
                check.setCheckState(Qt.CheckState.Unchecked)
                self._set_row_enabled(position, False)
            else:
                self._set_row_enabled(position, True)
                if initial or self._row_locked[position]:
                    check.setCheckState(Qt.CheckState.Checked if row.selected else Qt.CheckState.Unchecked)
            self._row_locked[position] = is_locked
        table.blockSignals(False)
        self._show_lock_hint(blocked)
        self._update_summary()

    def _set_row_enabled(self, position: int, enabled: bool) -> None:
        for column in range(len(HEADERS)):
            item = self.table.item(position, column)
            if item is None:
                continue
            flags = item.flags()
            item.setFlags(flags | Qt.ItemFlag.ItemIsEnabled if enabled else flags & ~Qt.ItemFlag.ItemIsEnabled)
        self.table.cellWidget(position, COL_TYPE).setEnabled(enabled)

    def _show_lock_hint(self, blocked: set[int]) -> None:
        if not blocked:
            self.lock_hint.setVisible(False)
            return
        if blocked == {1, 2}:
            self.lock_hint.setText("I і II семестри вже імпортовано — ці рядки пропущено")
        else:
            self.lock_hint.setText(f"{ROMAN[min(blocked)]} семестр уже імпортовано — ці рядки пропущено")
        self.lock_hint.setVisible(True)

    def _select(self, semesters: set[int] | None) -> None:
        """Позначає доступні рядки: всі (None), жодного (порожня множина) або лише вказаних семестрів."""
        self.table.blockSignals(True)
        for position, row in enumerate(self.plan.rows):
            if self._row_locked[position]:
                continue
            if self.is_by_date(row):
                wanted = semesters is None
            else:
                wanted = semesters is None or self.effective_semester(row) in semesters
            self.table.item(position, COL_CHECK).setCheckState(
                Qt.CheckState.Checked if wanted else Qt.CheckState.Unchecked
            )
        self.table.blockSignals(False)
        self._update_summary()

    def _is_checked(self, position: int) -> bool:
        return self.table.item(position, COL_CHECK).checkState() == Qt.CheckState.Checked

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if item.column() == COL_CHECK:
            self._update_summary()

    def selected_counts(self) -> dict[int, int]:
        """Позначені рядки за семестром; ключ 0 — рядки «за датою» (семестр визначить сервіс)."""
        counts: dict[int, int] = {}
        for position, row in enumerate(self.plan.rows):
            if self._is_checked(position) and not self._row_locked[position]:
                semester = 0 if self.is_by_date(row) else self.effective_semester(row)
                counts[semester] = counts.get(semester, 0) + 1
        return counts

    def summary_text(self) -> str:
        counts = self.selected_counts()
        if not counts:
            return "Буде створено: нічого"
        parts = [f"{ROMAN[s]} семестр — {lessons_text(counts[s])}" for s in sorted(counts) if s]
        if 0 in counts:
            parts.append(f"{BY_DATE} — {lessons_text(counts[0])}")
        return "Буде створено: " + ", ".join(parts)

    def _update_summary(self) -> None:
        self.summary_label.setText(self.summary_text())
        self.create_button.setEnabled(bool(self.selected_counts()))

    # ------------------------------------------------------------------
    # Створення
    # ------------------------------------------------------------------

    def build_items(self) -> list[PlanImportItem]:
        """Позначені рядки (з правками) у порядку файлу."""
        items: list[PlanImportItem] = []
        for position, row in enumerate(self.plan.rows):
            if not self._is_checked(position) or self._row_locked[position]:
                continue
            combo: QComboBox = self.table.cellWidget(position, COL_TYPE)
            items.append(
                PlanImportItem(
                    semester=None if self.is_by_date(row) else self.effective_semester(row),
                    lesson_date_text=row.lesson_date_text,
                    topic=self.table.item(position, COL_TOPIC).text(),
                    homework=self.table.item(position, COL_HOMEWORK).text(),
                    notes=self.table.item(position, COL_NOTES).text(),
                    lesson_type=combo.currentData(),
                    row_number=row.index,
                )
            )
        return items

    def _on_create(self) -> None:
        items = self.build_items()
        if not items:
            return
        self.error_label.hide()
        try:
            counts = self._importer(items)
        except JournalError as error:  # транзакція вже відкотилась: нічого не створено, діалог лишається
            self.error_label.setText(str(error))
            self.error_label.show()
            return
        except Exception:
            log_failure("Помилка під час імпорту планування")
            self.error_label.setText(GENERIC_IMPORT_ERROR)
            self.error_label.show()
            return
        self.created = counts
        self.accept()


# ---------- діалоги, які підміняють тести ----------


def choose_plan_file(parent: QWidget | None) -> Path | None:
    """Діалог вибору .docx; None, якщо скасовано."""
    start = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation) or str(Path.home())
    chosen, _filter = QFileDialog.getOpenFileName(parent, "Файл планування", start, FILE_FILTER)
    return Path(chosen) if chosen else None


def show_plan_error(parent: QWidget | None, text: str) -> None:
    QMessageBox.warning(parent, "Імпорт планування", text)


def load_plan(parent: QWidget | None, path: Path) -> ParsedPlan | None:
    """Читає файл (без БД). Помилка читання — вікно з текстом і None."""
    try:
        return parse_plan(path)
    except PlanImportError as error:
        show_plan_error(parent, str(error))
    except Exception:
        log_failure("Помилка під час читання файлу планування")
        show_plan_error(parent, "Не вдалося прочитати файл. Спробуйте інший файл.")
    return None


def run_preview(
    parent: QWidget | None, plan: ParsedPlan, locked_semesters: set[int], importer: Importer
) -> dict[int, int] | None:
    """Показує діалог перегляду. Повертає кількість створених уроків за семестром або None (скасовано)."""
    dialog = PlanImportDialog(plan, locked_semesters, importer, parent)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return None
    return dialog.created
