"""Парсер календарно-тематичного планування (.docx): синтетичні файли, зібрані в тесті (етап 10).

Справжній файл викладачки не комітиться; за наявності шляху в PLAN_SAMPLE_DOCX є необов'язкова перевірка.
"""
import os
import random
import zipfile
from xml.sax.saxutils import escape

import pytest

from journal.services.plan_import import PlanImportError, parse_plan

NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
HEADER = ("№ з/п", "Дата проведення", "Тема урок", "Очікувані результати", "Домашнє завдання", "Примітки")


def para(text: str) -> str:
    return f"<w:p><w:r><w:t>{escape(text)}</w:t></w:r></w:p>"


def cell(*paragraphs: str, span: int = 1) -> str:
    props = f'<w:tcPr><w:gridSpan w:val="{span}"/></w:tcPr>' if span > 1 else ""
    body = "".join(para(t) for t in paragraphs) or "<w:p/>"
    return f"<w:tc>{props}{body}</w:tc>"


def row(*cells: str) -> str:
    return f"<w:tr>{''.join(cells)}</w:tr>"


def header_row(titles=HEADER) -> str:
    return row(*(cell(t) for t in titles))


def lesson_row(topic, homework=(), notes="", date="", number="", expected="") -> str:
    topics = topic if isinstance(topic, (list, tuple)) else [topic]
    return row(cell(number), cell(date), cell(*topics), cell(expected), cell(*homework), cell(notes))


def separator(text: str) -> str:
    return row(cell(text, span=6))


def build(tmp_path, *rows: str, before: str = "", name: str = "plan.docx"):
    document = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document {NS}><w:body>{before}'
        f"<w:tbl>{''.join(rows)}</w:tbl></w:body></w:document>"
    )
    path = tmp_path / name
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", document)
    return path


def test_header_columns_and_semesters(tmp_path):
    path = build(
        tmp_path,
        header_row(),
        separator("І семестр"),
        lesson_row("Тема один", homework=["Підручник,", "с. 17-20", "Виконати завдання:", "№ 118, 121."],
                   notes="примітка", number="1", expected="результат"),
        lesson_row("Тема два"),
        separator("ІІ семестр"),
        lesson_row("Тема три"),
    )
    plan = parse_plan(path)
    assert plan.has_semesters and plan.warnings == []
    assert [(r.index, r.semester, r.topic) for r in plan.rows] == [
        (1, 1, "Тема один"), (2, 1, "Тема два"), (3, 2, "Тема три"),
    ]
    first = plan.rows[0]
    assert first.homework == "Підручник, с. 17-20 Виконати завдання: № 118, 121."
    assert (first.notes, first.number, first.lesson_type) == ("примітка", 1, "regular")
    assert first.selected and not first.topic_truncated and first.lesson_date_text == ""


def test_table_found_after_unrelated_table_and_text(tmp_path):
    other = "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>Клас</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"
    path = build(tmp_path, header_row(), lesson_row("Тема"), before=para("Заголовок") + other)
    assert [r.topic for r in parse_plan(path).rows] == ["Тема"]


def test_columns_by_header_text_in_other_order(tmp_path):
    titles = ("Примітки", "Тема уроку", "Д/з", "Дата")
    path = build(
        tmp_path,
        header_row(titles),
        row(cell("нотатка"), cell("Тема"), cell("вправа 5"), cell("12.09")),
    )
    plan = parse_plan(path)
    assert not plan.has_semesters
    row_ = plan.rows[0]
    assert (row_.semester, row_.topic, row_.homework, row_.notes, row_.lesson_date_text) == (
        None, "Тема", "вправа 5", "нотатка", "12.09",
    )


@pytest.mark.parametrize(
    ("text", "semester"),
    [("І семестр", 1), ("ІІ семестр", 2), ("I семестр", 1), ("II семестр", 2), ("1 семестр", 1), ("2 семестр", 2),
     ("  іі  Семестр ", 2),
     ("ІІ семестр (94 год)", 2), ("I семестр — 80 годин", 1), ("І семестр - 80 год", 1), ("ІІ семестр, 95 годин", 2),
     ("IІ семестр", 2), ("Iі семестр", 2), ("іI семестр", 2), ("Іi СЕМЕСТР.", 2), ("1 семестр (80 год)", 1),
     ("ІІ семестр:", 2), ("І семестр.", 1), ("ІІ семестр 94 год", 2), ("ІІ семестр: 94 год", 2),
     ("ІІ семестр (94 год.)", 2), ("І семестр (16 тижнів)", 1), ("ІІ семестр - 34 год", 2),
     ("І семестр — 80 год.", 1), ("ІІ семестр 95 годин:", 2), ("2 семестр (18 тижнів).", 2),
     ("ІІ семестр (94 год)", 2), (" І семестр ", 1), ("І семестр – 80 годин", 1)],
)
def test_semester_separators(tmp_path, text, semester):
    plan = parse_plan(build(tmp_path, header_row(), separator(text), lesson_row("Тема")))
    assert plan.has_semesters and plan.rows[0].semester == semester


@pytest.mark.parametrize(
    "topic",
    ["Узагальнення та систематизація знань за І-й семестр", "Повторення за I семестр", "Підсумки за 1 семестр",
     "Семестр", "ІІІ семестр"],
)
def test_long_sentence_about_semester_stays_a_lesson(tmp_path, topic):
    plan = parse_plan(build(tmp_path, header_row(), lesson_row(topic)))
    assert not plan.has_semesters and [r.topic for r in plan.rows] == [topic]


@pytest.mark.parametrize(
    "topic",
    ["І семестр – Контрольна робота №3", "ІІ семестр - підсумки", "І семестр, повторення", "І семестр за рік",
     "ІІ семестр (повторення)", "І семестр — 80", "І семестр (94 год", "ІІ семестр 94 год контрольна",
     "І семестр: Контрольна робота", "ІІ семестр 3 урок"],
)
def test_semester_text_with_other_content_stays_a_lesson(tmp_path, topic):
    plan = parse_plan(build(tmp_path, header_row(), lesson_row(topic)))
    assert not plan.has_semesters and [r.topic for r in plan.rows] == [topic]


def test_separator_with_trailing_text_does_not_become_a_lesson(tmp_path):
    plan = parse_plan(
        build(tmp_path, header_row(), separator("І семестр (80 год)"), lesson_row("А"),
              separator("ІІ семестр — 95 годин"), lesson_row("Б"))
    )
    assert [(r.semester, r.topic) for r in plan.rows] == [(1, "А"), (2, "Б")]


def test_column_numbering_row_is_skipped(tmp_path):
    numbering = row(*(cell(str(n)) for n in range(1, 7)))
    plan = parse_plan(build(tmp_path, header_row(), numbering, separator("І семестр"), lesson_row("Тема"), numbering))
    assert [(r.index, r.topic) for r in plan.rows] == [(1, "Тема")] and plan.warnings == []


def test_section_and_marker_paragraphs_are_dropped(tmp_path):
    path = build(
        tmp_path,
        header_row(),
        lesson_row(["Р. 1. Натуральні числа і дії з ними", "П/О. ГР1, ГР2.", "Натуральні числа.", "Цифри."]),
        lesson_row(["Р.2. Подільність", "Дільники"]),
        lesson_row(["Р. Повторюємо", "П/О. ГР3."]),  # лишилися б порожні — береться весь текст
        lesson_row("Різниця. Розв'язування"),  # «Р» без крапки — не заголовок
    )
    topics = [r.topic for r in parse_plan(path).rows]
    assert topics[0] == "Натуральні числа. Цифри."
    assert topics[1] == "Дільники"
    assert topics[2] == "Р. Повторюємо П/О. ГР3."
    assert topics[3] == "Різниця. Розв'язування"


def test_reserve_rows_kept_but_unselected(tmp_path):
    plan = parse_plan(
        build(tmp_path, header_row(), lesson_row("Тема"), lesson_row("*Резервний урок"),
              lesson_row("Урок. Резервний урок на вибір"))
    )
    assert [r.selected for r in plan.rows] == [True, False, False]
    assert plan.rows[1].topic == "*Резервний урок"


def test_empty_topic_rows_skipped_and_indexes_follow_kept_rows(tmp_path):
    plan = parse_plan(build(tmp_path, header_row(), lesson_row(""), lesson_row("Тема"), lesson_row("  ")))
    assert [(r.index, r.topic) for r in plan.rows] == [(1, "Тема")]


@pytest.mark.parametrize(
    ("topic", "kind"),
    [
        ("Розв'язування задач. Самостійна робота №3", "independent"),
        ("Контрольна робота за темою", "test"),
        ("ПІДСУМКОВА РОБОТА за ГР1", "test"),
        ("Лабораторна робота «Вимірювання»", "lab"),
        ("Проєкт «Математика навколо»", "project"),
        ("Проект з фізики", "project"),
        ("Звичайна тема", "regular"),
    ],
)
def test_lesson_type_from_topic(tmp_path, topic, kind):
    assert parse_plan(build(tmp_path, header_row(), lesson_row(topic))).rows[0].lesson_type == kind


@pytest.mark.parametrize(
    ("text", "expected"),
    [("05.09", "05.09"), ("5.9", "05.09"), ("05.09.26", "05.09.26"), ("05.09.2026", "05.09.2026"),
     ("05/09", "05.09"), ("05-09-2026", "05.09.2026"), ("05.09.", "05.09")],
)
def test_recognized_dates(tmp_path, text, expected):
    plan = parse_plan(build(tmp_path, header_row(), lesson_row("Тема", date=text)))
    assert plan.rows[0].lesson_date_text == expected and plan.warnings == []


@pytest.mark.parametrize("text", ["вересень", "31.02", "5", "32.01.2026", "01.13"])
def test_unrecognized_date_ignored_with_warning(tmp_path, text):
    plan = parse_plan(build(tmp_path, header_row(), lesson_row("Перша"), lesson_row("Тема", date=text)))
    assert plan.rows[1].lesson_date_text == ""
    assert plan.warnings == [f"Рядок 2: дату «{text}» не розпізнано, урок буде без дати"]


def test_truncation(tmp_path):
    path = build(
        tmp_path, header_row(),
        lesson_row("Т" * 300, homework=["д" * 600], notes="п" * 501),
        lesson_row("Т" * 255),
    )
    plan = parse_plan(path)
    long, exact = plan.rows
    assert (len(long.topic), long.topic_truncated) == (255, True)
    assert (len(long.homework), len(long.notes)) == (500, 500)
    assert (len(exact.topic), exact.topic_truncated) == (255, False)
    assert plan.warnings == [
        "Рядок 1: домашнє завдання скорочено до 500 символів",
        "Рядок 1: примітки скорочено до 500 символів",
    ]


def test_whitespace_collapsed_and_runs_joined(tmp_path):
    topic_cell = "<w:tc><w:p><w:r><w:t xml:space=\"preserve\">Тема   </w:t></w:r><w:r><w:tab/><w:t>  частина</w:t></w:r></w:p></w:tc>"
    path = build(tmp_path, header_row(("Тема",)), row(topic_cell))
    assert parse_plan(path).rows[0].topic == "Тема частина"


def test_non_zip_and_doc_files_refused(tmp_path):
    garbage = tmp_path / "x.docx"
    garbage.write_bytes(b"not a zip at all")
    old_doc = tmp_path / "old.doc"
    old_doc.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 100)
    for path in (garbage, old_doc, tmp_path / "missing.docx"):
        with pytest.raises(PlanImportError, match="Файл має бути у форматі .docx"):
            parse_plan(path)


def test_corrupted_deflate_stream_refused(tmp_path):
    path = tmp_path / "broken.docx"
    rng = random.Random(1)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", "".join(rng.choice("абвгдежзик ") for _ in range(4000)))
    raw = bytearray(path.read_bytes())
    for i in range(60, 80):  # псуємо початок стиснутого потоку (каталог zip лишається цілим)
        raw[i] ^= 0xFF
    path.write_bytes(bytes(raw))
    with pytest.raises(PlanImportError, match="Файл має бути у форматі .docx"):
        parse_plan(path)


def test_unknown_xml_encoding_refused(tmp_path):
    path = tmp_path / "enc.docx"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", f'<?xml version="1.0" encoding="foo"?><w:document {NS}/>')
    with pytest.raises(PlanImportError, match="Файл має бути у форматі .docx"):
        parse_plan(path)


def test_zip_without_document_xml_refused(tmp_path):
    path = tmp_path / "empty.docx"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("other.txt", "x")
    with pytest.raises(PlanImportError, match=".docx"):
        parse_plan(path)


def test_no_topic_table(tmp_path):
    path = build(tmp_path, header_row(("№", "Дата", "Зміст")), row(cell("1"), cell(""), cell("x")))
    with pytest.raises(PlanImportError, match="не знайдено таблиці з колонкою «Тема»"):
        parse_plan(path)


def test_doctype_refused(tmp_path):
    bomb = (
        '<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;">]>'
        f"<w:document {NS}><w:body><w:p><w:r><w:t>&b;</w:t></w:r></w:p></w:body></w:document>"
    )
    path = tmp_path / "bomb.docx"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", bomb)
    with pytest.raises(PlanImportError, match="небезпечний"):
        parse_plan(path)


def test_size_limits(tmp_path, monkeypatch):
    from journal.services import plan_import

    path = build(tmp_path, header_row(), lesson_row("Тема"))
    monkeypatch.setattr(plan_import, "MAX_FILE_BYTES", 10)
    with pytest.raises(PlanImportError, match="завеликий"):
        parse_plan(path)
    monkeypatch.undo()
    monkeypatch.setattr(plan_import, "MAX_XML_BYTES", 10)
    with pytest.raises(PlanImportError, match="завеликий"):
        parse_plan(path)


@pytest.mark.skipif(not os.environ.get("PLAN_SAMPLE_DOCX"), reason="PLAN_SAMPLE_DOCX не задано")
def test_real_sample_file():
    plan = parse_plan(os.environ["PLAN_SAMPLE_DOCX"])
    assert plan.has_semesters
    selected = [r for r in plan.rows if r.selected]
    assert sum(1 for r in selected if r.semester == 1) == 80
    assert sum(1 for r in selected if r.semester == 2) == 94
    assert all(r.topic and not r.topic_truncated for r in selected)
