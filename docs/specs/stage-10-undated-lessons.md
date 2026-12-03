# Stage 10, PR 1 — undated lessons, lesson order by number, notes

*Spec by the main session (Opus). Branch `feature/undated-lessons`, version 0.10.0.
Author's decisions (Eduard, after talking to the teacher, 03.12.2026) are quoted where they decide something.
PR 2 (import of the teacher's lesson plan from .docx) builds on this and is NOT part of this PR.*

## Why
The teacher plans the year in a Word table (number, date, topic, homework, notes). Dates are empty
in the plan: «Дату виставляє сам викладач». So a lesson must be able to exist **without a date**, and
the order of lessons must come from the **sequence number**, not from the date:
«порядковий номер … береться за основу … урок номер 1 без дати … урок номер 2 вже з датою, але він
буде стояти другим». A free-text **notes** field is added («лишнім не буде»).

Everything else in the journal stays as it is («працює — не чіпай»): a journal with only dated
lessons must look and behave exactly like 0.9.1.

## A. Database (one Alembic migration, with downgrade)
1. `lessons.lesson_date` → `NULL` allowed.
2. `lessons.position INTEGER NOT NULL` — sequence number inside the journal, unique per journal:
   `UNIQUE (journal_id, position) DEFERRABLE INITIALLY DEFERRED` (shifting positions inside one
   transaction must not trip the constraint). Backfill: `row_number() OVER (PARTITION BY journal_id
   ORDER BY semester, lesson_date, id)` — so every existing journal keeps its current order.
3. `lessons.notes TEXT NULL` (service limit 500 chars, like homework; `MAX_NOTES = 500`).
4. `extra_columns.after_date` → `NULL` allowed (a «Тематична»/«Зошит» anchored to an undated lesson
   has no date).
5. Index `ix_lessons_journal_semester_date` is replaced by one on `(journal_id, semester, position)`.
6. Downgrade: refuses with a clear error if any lesson has `lesson_date IS NULL` or any extra column
   has `after_date IS NULL`; otherwise drops `position`, `notes`, restores NOT NULL and the old index.
7. Migration test like `tests/test_migration_row_color.py`: upgrade keeps order of existing lessons,
   downgrade works on dated data and refuses on undated data.

## B. Order of lessons and columns (services)
1. Single ordering key everywhere: lesson → `(semester, position)`. Replace every `(lesson_date, id)`
   ordering (`_numbers`, `_lesson_key`, repository `order_by`, export, settings).
2. Lesson number shown to the teacher (panel «№», tooltips, export) = rank in the school year by
   that key, starting at 1 (same meaning as today's `_numbers`, only the key changes).
3. Extra columns: anchored → `(anchor.semester, anchor.position, 1, column.id)`; unanchored
   (`after_lesson_id IS NULL`, i.e. the anchor was the first lesson of the semester and got deleted)
   → `(column.semester, 0, 1, column.id)` = start of its semester. `after_date` is still kept in sync
   with the anchor's date (may now be NULL) because export filters columns by it.
4. Query-count tests (`tests/test_query_counts.py`) must not grow.

## C. Service API (`JournalService`)
`LessonInfo` gets `notes: str | None`, `lesson_date: date | None`. New constant `AUTO` (sentinel).

1. `create_lesson(teacher_id, journal_id, lesson_date: date | None, lesson_type="regular",
   topic=None, homework=None, notes=None, semester: int | None = None, insert_after=AUTO)`
   - With a date: semester comes from the date (existing checks: holidays, school year). If
     `semester` is also passed and differs → `JournalError`.
   - Without a date: `semester` (1 or 2) is required, else `JournalError("Оберіть семестр")`.
   - `insert_after`: `AUTO` — dated lesson goes right after the last lesson of its semester whose
     date is ≤ the new date (undated lessons in between are skipped over, i.e. it lands after the
     last such dated one; none → start of the semester); undated lesson goes to the end of its
     semester. `None` — start of the semester. `int` — right after that lesson (must be in the same
     journal and the same semester, else `JournalError`).
   - Positions of the following lessons are shifted by +1 in the same transaction.
   - Behaviour for a journal with only dated lessons and `AUTO` = exactly today's (order by date).
2. `update_lesson(teacher_id, lesson_id, lesson_date: date | None, lesson_type, topic, homework,
   notes=None, semester: int | None = None, reposition: bool = False)`
   - Changing the date does **not** move the lesson (order is by number).
   - If the new date belongs to the other semester, the lesson moves to that semester at the `AUTO`
     place (same as 0.9.1, where the date decided the place).
   - `reposition=True` moves the lesson to the `AUTO` place for its (new) date
     (used by «Поставити за датою» in the warning, see E.4).
   - Undated lesson: `semester` may change it (lesson goes to the end of the new semester); columns
     anchored to the lesson follow it (date + semester), as today.
3. `date_order_warning(teacher_id, journal_id, lesson_date, lesson_id=None, insert_after=AUTO)
   -> str | None` — text for the UI if the lesson with this date would stand before an earlier-dated
   or after a later-dated lesson (nearest dated neighbours in order), e.g.
   «Урок № 3 (05.09) стоятиме після уроку № 2 з пізнішою датою (10.09).» `None` if in order.
   Author: «дозволити, але показати попередження».
4. `next_undated_lesson(teacher_id, journal_id, semester) -> LessonInfo | None` — first lesson
   without a date in that semester (by order).
5. `set_cell` keeps working for undated lessons (author: marks and «н» allowed, the UI warns).
6. `set_homework` unchanged; there is no quick inline edit for notes (author: «через редагування»).
7. `delete_lesson`: positions are NOT renumbered (gaps are fine, the shown number is a rank).

## D. Other services
1. `settings_service` (semester boundaries): undated lessons and columns with `after_date IS NULL`
   are skipped by the conflict check and keep their semester.
2. `export_service` / `xlsx_writer`: new option `include_undated: bool` (default `False`).
   - `False`: undated lessons (and columns with `after_date IS NULL`) are left out.
   - `True`: an undated lesson is exported if its semester's date range overlaps the chosen period;
     its date cell is empty, header date line is empty.
   - The lessons list sheet gets a «Примітки» column after «Д/з».
3. `rollover_service` and anything else that reads `lesson_date` must cope with `None`.

## E. UI
1. **Lesson dialog** (`journal_dialogs.py`): checkbox «Без дати» next to the date (checked → date
   disabled, «СЕМЕСТР» combo I/II shown); «ПРИМІТКИ» multiline field (≤500) under «Д/з». In create
   mode a «МІСЦЕ» combo: «За датою (автоматично)» (default) / «На початку семестру» /
   «Після уроку № N · дд.мм · тема» for each lesson of the chosen semester.
2. **Lesson panel** (`lesson_panel.py`): columns «№ · Дата · Тема · Д/з · Примітки»; undated → «—»;
   tooltip «Урок № N · без дати».
3. **Journal grid** (`journal_grid.py`): undated lesson header shows «—» on the date line; tooltip
   «Урок № N · без дати · тип». First mark or «н» put into an undated lesson → question
   «Урок № N ще без дати. Поставити все одно?» [Так] [Ні]; after «Так» no more questions for that
   lesson until the app is closed (author: «один раз на урок», kept in memory only).
4. **Date order warning**: when saving a lesson (dialog) and `date_order_warning` returns text →
   message with buttons [Зберегти так] [Поставити за датою] [Скасувати]. «Поставити за датою»
   saves with `reposition=True` (create: `insert_after=AUTO`).
5. **New lesson / Ctrl+N** (`journals_page.py`): if `next_undated_lesson` exists for the semester
   (dialog: the semester shown in the journal; Ctrl+N: today's semester) → question
   «Взяти наступну тему з плану? Урок № 7: <тема>» [Так, поставити дату] [Ні, новий урок] [Скасувати].
   - «Так» + Ctrl+N: that lesson gets today's date (date-order warning applies).
   - «Так» + button: the edit dialog of that lesson opens with today's date prefilled.
   - «Ні»: today's flow (dialog / quick lesson); the dialog's «МІСЦЕ» lets her choose the place.
   Without undated lessons nothing changes compared with 0.9.1.
6. Delete confirmation: «Видалити урок № N?» when the lesson has no date.
7. **Export dialog**: «Уроки без дати: ○ пропускати ○ показувати з порожньою датою» (default
   «пропускати»); shown always (simple and predictable).
8. Colours only via `theme.py` tokens; UI checks offscreen only.

## F. Tests
- Services: ordering by position incl. mixed dated/undated; create with AUTO/None/after-id;
  semester rules; update w/o move, cross-semester move, reposition; warning texts; next_undated;
  extra columns anchored to undated lessons; settings conflict check skips undated; export both
  options + «Примітки» column; notes limit.
- UI (offscreen): dialog checkbox/semester/notes/place; panel columns; grid «—» header and the
  one-per-lesson question; Ctrl+N question; export option.
- Whole `pytest` green; existing tests changed only where the order key/columns changed — every such
  change explained in the PR.

## Out of scope
Import from .docx (PR 2), bulk delete, renumbering, any other change.
