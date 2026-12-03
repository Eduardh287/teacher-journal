# Stage 10, PR 2 — import of the teacher's lesson plan (.docx)

*Spec by the main session (Opus). Branch `feature/plan-import`, version 0.11.0. Builds on PR #33
(undated lessons, order by `(semester, position)`, notes). Author's decisions (Eduard with the
teacher, 03.12.2026) are quoted where they decide something.*

## Why
Teachers work by a calendar-thematic plan (КТП) in Word: a table «№ з/п | Дата проведення | Тема уроку |
Очікувані результати | Домашнє завдання | Примітки». The teacher wants the program to create all
lessons from it: «програма сама створювала ці уроки, тобто готувала тему, домашнє завдання … примітки».
«Викладачка сама завантажила файл в прогу, що хоче додати як уроки» — she chooses the file and the rows.

Reference file (author's Downloads, NOT committed — the repo is public): «5 кл. НУШ планування.docx».
Its structure (verified): title paragraphs, then one table of 178 rows:
- row 0 — header: «№ з/п | Дата проведення | Тема урок | Очікувані результати | Домашнє завдання | Примітки»;
- rows with one merged cell «І семестр» / «ІІ семестр» — semester separators (I: 80 lessons, II: 94);
- lesson rows: «№» and «Дата» empty; topic cell has several paragraphs, e.g.
  «Р. 1. Натуральні числа і дії з ними…» (section title) / «П/О. ГР1, ГР2, ГР3.» (marker) /
  «Натуральні числа. Число нуль. Цифри…» (the topic); homework cell paragraphs
  «Підручник,» / «с. 17-20» / «Виконати завдання:» / «№ 118, 121.»;
- last row «*Резервний урок».

## A. Parser — `src/journal/services/plan_import.py` (pure Python, no Qt, no DB)
`parse_plan(path) -> ParsedPlan`; `ParsedPlan(rows: list[PlanRow], has_semesters: bool, warnings: list[str])`;
`PlanRow(index, number: int | None, semester: int | None, lesson_date_text: str, topic: str,
homework: str, notes: str, lesson_type: str, selected: bool, topic_truncated: bool)`.

1. Reading: `.docx` = zip; read `word/document.xml` with stdlib `zipfile` + `xml.etree.ElementTree`
   (no new dependency). Safety: file ≤ 20 MB, `document.xml` ≤ 50 MB uncompressed, refuse XML that
   contains `<!DOCTYPE` (entity bombs). Errors → `PlanImportError` with a Ukrainian message:
   - `.doc` or not a zip → «Файл має бути у форматі .docx. Відкрийте його у Word і збережіть як .docx.»
   - no suitable table → «У файлі не знайдено таблиці з колонкою «Тема».»
2. Table: the first table whose header row has a cell containing «тема» (case-insensitive).
   Columns by header text (case-insensitive, substring): «№» → number, «дата» → date, «тема» → topic,
   «домашн» or «д/з» → homework, «примітк» → notes. Other columns (e.g. «Очікувані результати») ignored.
3. Semester separator: a row whose only non-empty text is «І семестр», «ІІ семестр», «I семестр»,
   «II семестр», «1 семестр», «2 семестр» (Cyrillic І and Latin I both). Following rows get that
   semester. `has_semesters = False` if the file has no separators (then the UI asks one semester for all).
4. Cell text = paragraphs joined with a single space, whitespace collapsed.
5. Topic cleanup — paragraphs dropped from the topic cell: those starting with «Р.» followed by a
   space or a digit (section titles: «Р. Повторюємо…», «Р.2. Подільність…»), and those starting with
   «П/О» (markers). If nothing is left, the whole cell text is used. Topic > 255 chars → cut to 255,
   `topic_truncated = True`.
6. Homework > 500 / notes > 500 → cut, warning.
7. Rows with an empty topic are skipped. Rows whose topic starts with «*» or contains «резервний урок»
   are kept but `selected = False`.
8. Type from topic text (case-insensitive): «самостійна робота» → independent; «контрольна робота» or
   «підсумкова робота» → test; «лабораторна робота» → lab; «проєкт»/«проект» → project; else regular.
9. Date cell: `дд.мм`, `дд.мм.рр`, `дд.мм.рррр` (also `/` or `-`); kept as text here, turned into a
   date by the service (it knows the school year). Anything else → ignored + warning
   «Рядок N: дату «…» не розпізнано, урок буде без дати».
10. Number column: kept only for display in the preview; the order is the order of rows in the file.

## B. Service
1. Migration: `lessons.from_plan BOOLEAN NOT NULL DEFAULT false` (marks lessons created by import).
2. `JournalService.plan_semesters_locked(teacher_id, journal_id) -> set[int]` — semesters that already
   have a `from_plan` lesson.
3. `JournalService.import_plan(teacher_id, journal_id, rows: list[PlanImportItem]) -> dict[int, int]`
   (`PlanImportItem(semester, lesson_date_text, topic, homework, notes, lesson_type)`; returns
   count per semester). One transaction — all or nothing.
   - Refused if any semester of the rows is locked: «У I семестрі вже є уроки з планування. Щоб
     імпортувати знову, видаліть їх.» Author: re-import into the same journal is forbidden for the
     semesters that were in the file; another journal — allowed (no links between journals).
     Author (1a): when all imported lessons of a semester are deleted by hand, import is possible again.
   - Lessons are appended **at the end of their semester in file order** (not by date), `from_plan=True`.
   - Date text → date using the journal's school year and semester boundaries (`дд.мм` gets the year
     of that month in the school year). A date that is in holidays, outside the school year or in the
     other semester than the row → `JournalError` naming the row, nothing is created.
4. Nits from the PR #33 review, fixed here:
   - `JournalApi.create_lesson` Protocol: `lesson_date: date | None`.
   - a test that runs `SET CONSTRAINTS ALL IMMEDIATE` after a shifting insert (proves the deferred
     unique constraint holds at commit).
   - `settings_service`: when changing semester boundaries moves a dated lesson into the other
     semester, it is placed at the AUTO place of that semester (by date), not by its old position.

## C. UI — `src/journal/ui/plan_import_dialog.py` + entry points
1. Entry: a toolbar button «Імпорт планування…» on the journal page, right before «Експорт в Excel…»
   (author, 03.12: «1б» — separate button on the main panel). Tooltip «Створити уроки з календарно-
   тематичного планування (.docx)».
2. File: `QFileDialog` filter «Документ Word (*.docx)». Parser errors → message box with the text.
3. Preview dialog (large, resizable): a table «☑ | № | Семестр | Тема | Тип | Д/з | Примітки | Дата».
   - checkbox per row; «Тема», «Д/з», «Примітки» editable in place (author «2а»); «Тип» a combo;
   - rows of locked semesters: disabled, unchecked, hint above the table
     «I семестр уже імпортовано — ці рядки пропущено»;
   - `topic_truncated` rows and parser warnings marked with the warning colour token + tooltip;
   - buttons «Вибрати все», «Зняти все», «Лише I семестр», «Лише II семестр»;
   - if `has_semesters` is False: combo «Семестр для всіх уроків: I / II» above the table;
   - summary line «Буде створено: I семестр — 80 уроків, II семестр — 94 уроки» (Ukrainian plural forms);
   - «Створити уроки» (primary) / «Скасувати». Nothing is written before «Створити уроки».
4. After import: the journal reloads, banner «Створено N уроків з планування». Service errors → banner/box
   with the message, nothing created.
5. Offscreen tests only; colours via `theme.py` tokens.

## D. Tests
- Parser: synthetic .docx files built in the test (zip + minimal `document.xml`), covering header
  detection, separators (Cyrillic/Latin), Р./П/О cleanup, multi-paragraph homework, reserve row,
  types, dates, truncation, no-separator file, `.doc`/garbage/DOCTYPE refusal. The real reference file
  is not committed; an optional test may use it if present at a path from env `PLAN_SAMPLE_DOCX`
  (skipped otherwise) and assert 80 + 94 rows.
- Service: import order (end of semester, file order, after existing lessons), dates, all-or-nothing,
  locks per semester, unlock after deleting all imported lessons, another journal allowed, migration.
- UI: preview with fake data, selection buttons, locked rows, no-semester combo, summary text, create call.

## Out of scope
Saving the plan separately from lessons, links between journals, «Очікувані результати», bulk delete.
