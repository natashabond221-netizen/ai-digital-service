"""Печатный лист блока конкурсов: программа → HTML → PDF (WeasyPrint).

Ведущий ведёт праздник с листа, а не с телефона: телефон гаснет, руки
заняты микрофоном, а в полумраке зала бумага читается надёжнее. Поэтому
PDF — не «экспорт ради экспорта», а основной рабочий носитель.

Почему байты, а не файл на диске (в отличие от ТЗ в sow_architect, где
PDF хранится): программу скачивают один раз и печатают. Хранить нечего, а
в брифе лежат имена и факты о живых людях — лишняя копия на диске это
лишний носитель персональных данных, который придётся убирать по сроку.

Рендер в поток занимает сотни миллисекунд, поэтому отдаётся синхронно.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape
from loguru import logger
from weasyprint import HTML

TEMPLATES_DIR = Path(__file__).parent / "templates"

def _плюрал(n: int, один: str, два: str, много: str) -> str:
    """Склоняет существительное при числе: 1 слово, 2 слова, 5 слов.

    В печатном листе «2 слов» бросается в глаза как небрежность, а лист
    ведущий показывает заказчику.

    Args:
        n: число.
        один: форма для 1 (поздравление).
        два: форма для 2-4 (поздравления).
        много: форма для 5+ и 11-14 (поздравлений).

    Returns:
        Нужную форму слова.
    """
    n = abs(int(n))
    if n % 100 in range(11, 15):
        return много
    остаток = n % 10
    if остаток == 1:
        return один
    if остаток in (2, 3, 4):
        return два
    return много


# autoescape обязателен: в бриф и в программу попадает пользовательский
# ввод (имена, факты, запретные темы). Без экранирования кавычка в факте
# «болеет за "Зенит"» сломала бы разметку, а угловая скобка пустила бы в
# документ произвольный HTML.
_jinja_env = Environment(
    loader=FileSystemLoader(str(TEMPLATES_DIR)),
    autoescape=select_autoescape(["html", "htm", "xml"]),
    trim_blocks=True,
    lstrip_blocks=True,
)
_jinja_env.filters["плюрал"] = _плюрал

# Имя файла собирается из названия события, поэтому из него вычищается
# всё, что ломает загрузку: разделители путей, кавычки, управляющие
# символы. Остаются буквы (в т.ч. кириллица), цифры, пробел, дефис.
_UNSAFE = re.compile(r"[^\w \-]", re.UNICODE)




def render_program_html(program: dict, *, warnings: list[str] | None = None,
                        generated_at: str | None = None,
                        toasts: dict | None = None) -> str:
    """Собирает HTML печатного листа.

    Вынесено отдельно от PDF: рендер HTML мгновенный, и тесты проверяют
    содержимое по нему, не поднимая WeasyPrint (он требует системных
    библиотек pango/cairo и на голой машине недоступен).

    Args:
        program: блок программы (ContestProgram как dict).
        warnings: непрошедшие претензии валидатора — печатаются на титуле.
        generated_at: дата сборки для титула; None — сегодняшняя.
        toasts: блок поздравлений того же вечера; None — не печатать.

    Returns:
        HTML-строку для WeasyPrint.
    """
    if generated_at is None:
        generated_at = datetime.now(timezone.utc).strftime("%d.%m.%Y")
    template = _jinja_env.get_template("program.html")
    # Короткая строка для колонтитула: полное описание события занимает
    # три строки и в шапку страницы не помещается.
    краткое = (program.get("event_summary") or "Программа вечера")
    краткое = краткое.split(" — ")[0].split(",")[0].strip()[:60]
    return template.render(program=program, warnings=warnings or [],
                           generated_at=generated_at, short_title=краткое,
                           toasts=toasts)


def render_program_pdf(program: dict, *,
                       warnings: list[str] | None = None,
                       toasts: dict | None = None) -> bytes:
    """Рендерит блок конкурсов в PDF и отдаёт байтами.

    Args:
        program: блок программы (ContestProgram как dict).
        warnings: непрошедшие претензии валидатора.
        toasts: блок поздравлений того же вечера.

    Returns:
        Содержимое PDF.

    Raises:
        OSError и исключения WeasyPrint при сбое рендеринга или шрифтов —
        ловит вызывающий код в API и отдаёт внятную ошибку.
    """
    html_str = render_program_html(program, warnings=warnings,
                                   toasts=toasts)
    # base_url — папка шаблонов, иначе относительный href="program.css"
    # ищется от рабочего каталога процесса и не находится.
    pdf: bytes = HTML(string=html_str,
                      base_url=str(TEMPLATES_DIR)).write_pdf()
    logger.info("конкурсы: PDF собран, {} конкурсов, {} КБ",
                len(program.get("slots") or []), len(pdf) // 1024)
    return pdf


def pdf_filename(program: dict) -> str:
    """Собирает имя файла для загрузки.

    Имя осмысленное, а не «program.pdf»: у ведущего в папке «Загрузки»
    лежат программы с нескольких праздников, и различать их по дате
    скачивания неудобно.

    Args:
        program: блок программы.

    Returns:
        Имя файла с расширением .pdf.
    """
    основа = _UNSAFE.sub("", (program.get("event_summary") or "").strip())
    основа = re.sub(r"\s+", " ", основа)[:60].strip()
    return f"Конкурсы — {основа}.pdf" if основа else "Конкурсы.pdf"
