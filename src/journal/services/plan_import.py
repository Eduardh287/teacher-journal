"""Розбір календарно-тематичного планування з .docx (етап 10, docs/specs/stage-10-plan-import.md).

Чистий Python: лише стандартна бібліотека (zipfile + xml.etree), без Qt і без бази даних.
Файл — недовірений ввід: обмежуємо розміри й відмовляємо XML з <!DOCTYPE (атаки на сутності).
Дату тут лише розпізнаємо як текст — у дату її перетворює сервіс (він знає навчальний рік).
"""
import re
import zipfile
import zlib
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from xml.etree import ElementTree

MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_XML_BYTES = 50 * 1024 * 1024
MAX_TOPIC = 255
MAX_HOMEWORK = 500
MAX_NOTES = 500

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

NOT_DOCX = "Файл має бути у форматі .docx. Відкрийте його у Word і збережіть як .docx."
NO_TABLE = "У файлі не знайдено таблиці з колонкою «Тема»."
UNSAFE = "Файл містить небезпечний вміст і не може бути імпортований."
TOO_BIG = "Файл завеликий для імпорту."

# Рядок-розділювач: лише «І/ІІ/I/II/1/2 семестр» (будь-яка суміш кирилиці й латиниці в римській цифрі),
# далі за бажанням «:» чи «.» і примітка про години/тижні: «94 год», «(94 год.)», «— 80 годин», «, 95 годин»,
# «(16 тижнів)», «- 34 год». Будь-що інше після «семестр» («– Контрольна робота №3») — це урок.
_HOURS_NOTE = r"\d+\s*(?:год(?:ин[аиу]?)?|тиж(?:день|ні|нів)?)\.?"
_SEMESTER_RE = re.compile(
    r"^(?:([іi]{1,2})|([12]))\s*семестр\s*[:.]?\s*"
    rf"(?:\(\s*{_HOURS_NOTE}\s*\)|(?:[,—–-]\s*)?{_HOURS_NOTE})?\s*[:.]?$"
)
_SECTION_RE = re.compile(r"^[РP]\.(\s|\d)")
_DATE_RE = re.compile(r"^(\d{1,2})[./-](\d{1,2})(?:[./-](\d{2}|\d{4}))?\.?$")


class PlanImportError(Exception):
    """Файл не вдалося прочитати; повідомлення українською можна показати користувачу."""


@dataclass
class PlanRow:
    index: int  # порядковий номер рядка серед прочитаних (з 1), у порядку файлу
    number: int | None  # «№ з/п» з файлу — лише для показу
    semester: int | None  # None — у файлі немає розділювачів семестрів
    lesson_date_text: str  # розпізнана дата як текст («дд.мм» чи «дд.мм.рррр») або ""
    topic: str
    homework: str
    notes: str
    lesson_type: str
    selected: bool
    topic_truncated: bool


@dataclass
class ParsedPlan:
    rows: list[PlanRow]
    has_semesters: bool
    warnings: list[str] = field(default_factory=list)


def parse_plan(path: str | Path) -> ParsedPlan:
    """Читає перший придатний стовпчик «Тема» у .docx. Помилки — PlanImportError."""
    root = _read_document(Path(path))
    table = _find_table(root)
    if table is None:
        raise PlanImportError(NO_TABLE)
    header, body = table
    columns = _columns(header)
    rows: list[PlanRow] = []
    warnings: list[str] = []
    semester: int | None = None
    has_semesters = False
    for cells in body:
        texts = [_join(paragraphs) for _, paragraphs in cells]
        filled = [t for t in texts if t]
        if len(filled) == 1 and (found := _semester_of(filled[0])) is not None:
            semester, has_semesters = found, True
            continue
        if filled and all(t.isdigit() for t in filled):  # рядок нумерації колонок («1 | 2 | 3 …») — не урок
            continue
        by_column = {start: paragraphs for start, paragraphs in cells}
        topic_cell = by_column.get(columns["topic"], [])
        topic_full = _join(topic_cell)
        if not topic_full:
            continue
        topic = _clean_topic(topic_cell, topic_full)
        index = len(rows) + 1
        homework = _join(by_column.get(columns.get("homework", -1), []))
        notes = _join(by_column.get(columns.get("notes", -1), []))
        if len(homework) > MAX_HOMEWORK:
            homework = homework[:MAX_HOMEWORK]
            warnings.append(f"Рядок {index}: домашнє завдання скорочено до {MAX_HOMEWORK} символів")
        if len(notes) > MAX_NOTES:
            notes = notes[:MAX_NOTES]
            warnings.append(f"Рядок {index}: примітки скорочено до {MAX_NOTES} символів")
        date_text = _join(by_column.get(columns.get("date", -1), []))
        recognized = ""
        if date_text:
            recognized = _recognize_date(date_text)
            if not recognized:
                warnings.append(f"Рядок {index}: дату «{date_text}» не розпізнано, урок буде без дати")
        truncated = len(topic) > MAX_TOPIC
        lowered = topic.lower()
        rows.append(
            PlanRow(
                index=index,
                number=_number(_join(by_column.get(columns.get("number", -1), []))),
                semester=semester,
                lesson_date_text=recognized,
                topic=topic[:MAX_TOPIC],
                homework=homework,
                notes=notes,
                lesson_type=_lesson_type(lowered),
                selected=not (topic.startswith("*") or "резервний урок" in lowered),
                topic_truncated=truncated,
            )
        )
    return ParsedPlan(rows, has_semesters, warnings)


# --- читання файлу ---


def _read_document(path: Path) -> ElementTree.Element:
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            raise PlanImportError(TOO_BIG)
        with zipfile.ZipFile(path) as archive:
            info = archive.getinfo("word/document.xml")
            if info.file_size > MAX_XML_BYTES:
                raise PlanImportError(TOO_BIG)
            with archive.open(info) as stream:
                data = stream.read(MAX_XML_BYTES + 1)
    except PlanImportError:
        raise
    except (zipfile.BadZipFile, KeyError, OSError, EOFError, NotImplementedError, RuntimeError, zlib.error):
        raise PlanImportError(NOT_DOCX) from None
    if len(data) > MAX_XML_BYTES:
        raise PlanImportError(TOO_BIG)
    if b"<!doctype" in data.lower() or "<!doctype".encode("utf-16-le") in data.lower():
        raise PlanImportError(UNSAFE)
    try:
        return ElementTree.fromstring(data)
    except (ElementTree.ParseError, LookupError, ValueError):  # LookupError — невідоме кодування XML
        raise PlanImportError(NOT_DOCX) from None


def _find_table(root: ElementTree.Element):
    """Перша таблиця, у чийому першому рядку є комірка з «тема»: (заголовок, рядки даних).
    Рядок — список (початкова колонка, абзаци комірки)."""
    for table in root.iter(f"{W}tbl"):
        rows = [_row_cells(tr) for tr in table.findall(f"{W}tr")]
        if not rows:
            continue
        if any("тема" in _join(paragraphs).lower() for _, paragraphs in rows[0]):
            return rows[0], rows[1:]
    return None


def _row_cells(row: ElementTree.Element) -> list[tuple[int, list[str]]]:
    cells = []
    column = 0
    for cell in row.findall(f"{W}tc"):
        span = 1
        span_el = cell.find(f"{W}tcPr/{W}gridSpan")
        if span_el is not None:
            try:
                span = max(1, int(span_el.get(f"{W}val", "1")))
            except ValueError:
                span = 1
        cells.append((column, [_paragraph_text(p) for p in cell.findall(f"{W}p")]))
        column += span
    return cells


def _paragraph_text(paragraph: ElementTree.Element) -> str:
    parts = []
    for element in paragraph.iter():
        if element.tag == f"{W}t" and element.text:
            parts.append(element.text)
        elif element.tag in (f"{W}tab", f"{W}br"):
            parts.append(" ")
    return _collapse("".join(parts))


# --- розбір рядків ---


def _columns(header: list[tuple[int, list[str]]]) -> dict[str, int]:
    """Колонки за текстом заголовка (підрядок, без урахування регістру)."""
    found: dict[str, int] = {}
    for start, paragraphs in header:
        text = _join(paragraphs).lower()
        if "тема" in text:
            key = "topic"
        elif "№" in text:
            key = "number"
        elif "дата" in text:
            key = "date"
        elif "домашн" in text or "д/з" in text:
            key = "homework"
        elif "примітк" in text:
            key = "notes"
        else:
            continue
        found.setdefault(key, start)
    return found


def _join(paragraphs: list[str]) -> str:
    return _collapse(" ".join(paragraphs))


def _collapse(text: str) -> str:
    return " ".join(text.split())


def _semester_of(text: str) -> int | None:
    match = _SEMESTER_RE.match(text.strip().lower())
    if match is None:
        return None
    roman, digit = match.groups()
    return int(digit) if digit else len(roman)


def _clean_topic(paragraphs: list[str], whole: str) -> str:
    kept = [p for p in paragraphs if p and not _SECTION_RE.match(p) and not p.startswith("П/О")]
    return _collapse(" ".join(kept)) or whole


def _lesson_type(lowered_topic: str) -> str:
    if "самостійна робота" in lowered_topic:
        return "independent"
    if "контрольна робота" in lowered_topic or "підсумкова робота" in lowered_topic:
        return "test"
    if "лабораторна робота" in lowered_topic:
        return "lab"
    if "проєкт" in lowered_topic or "проект" in lowered_topic:
        return "project"
    return "regular"


def _number(text: str) -> int | None:
    match = re.match(r"^\d+", text.strip())
    return int(match.group()) if match else None


def _recognize_date(text: str) -> str:
    """«дд.мм», «дд.мм.рр», «дд.мм.рррр» (також через / і -) → нормалізований текст; інакше ""."""
    match = _DATE_RE.match(text.strip())
    if match is None:
        return ""
    day, month, year = int(match.group(1)), int(match.group(2)), match.group(3)
    try:
        date(int(year) + (2000 if year and len(year) == 2 else 0) if year else 2000, month, day)
    except ValueError:
        return ""
    return f"{day:02d}.{month:02d}" + (f".{year}" if year else "")
