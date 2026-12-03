"""Місце уроку в порядку журналу (семестр, position): де поставити новий урок і як звільнити номер.

Спільне для journal_service (створення, зміна уроку) і settings_service (урок перейшов в інший семестр).
"""
from datetime import date

from journal.models import Lesson
from journal.services.journal_types import AUTO, JournalError, _Auto


def slot(
    lessons: list[Lesson], semester: int, lesson_date: date | None, insert_after: int | None | _Auto
) -> Lesson | None:
    """Урок, після якого стане новий (None — на початок семестру). lessons — впорядковані (семестр, номер)."""
    in_semester = [x for x in lessons if x.semester == semester]
    if insert_after is AUTO:
        if lesson_date is None:
            return in_semester[-1] if in_semester else None
        earlier = [x for x in in_semester if x.lesson_date is not None and x.lesson_date <= lesson_date]
        return earlier[-1] if earlier else None
    if insert_after is None:
        return None
    anchor = next((x for x in in_semester if x.id == insert_after), None)
    if anchor is None:
        raise JournalError("Урок для вставки не знайдено в цьому семестрі")
    return anchor


def make_room(lessons: list[Lesson], semester: int, after: Lesson | None) -> int:
    """Номер (position) для нового місця; за потреби зсуває наступні уроки на +1.
    Унікальність (journal_id, position) перевіряється в кінці транзакції, тож порядок зсуву неважливий."""
    if after is not None:
        target = after.position + 1
    else:
        in_semester = [x for x in lessons if x.semester == semester]
        if in_semester:
            target = in_semester[0].position
        else:
            target = max((x.position for x in lessons if x.semester < semester), default=0) + 1
    if any(x.position == target for x in lessons):
        for x in lessons:
            if x.position >= target:
                x.position += 1
    return target
