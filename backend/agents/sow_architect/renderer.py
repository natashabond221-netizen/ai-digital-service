"""WeasyPrint-рендерер ТЗ (Sprint 6).

Принимает финальный `SowDraft`, прогоняет через Jinja2-шаблон
`templates/sow.html` + `templates/sow.css` и сохраняет PDF на диск
в `outputs/sow/{inn}_v{version}_{ts}.pdf`. Возвращает путь.

Why file-mode (не bytes):
  В sow_drafts.pdf_path хранится путь. Если клиенту через неделю
  потребуется повторная отправка ТЗ (или Outreach-агенту нужно
  переслать как attachment) — берём готовый PDF, не перегенерируем.

Why atomic write (.tmp → rename):
  WeasyPrint может упасть в середине write_pdf() (например, OOM или
  битый шрифт). Атомарный rename гарантирует: либо в outputs/sow/
  лежит ПОЛНЫЙ файл, либо его там нет совсем. Не бывает «полусырых».

Jinja2 — отдельный модуль-уровневый Environment (создаётся один раз,
кэширует скомпилированные шаблоны).
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

from jinja2 import Environment, FileSystemLoader, select_autoescape
from loguru import logger
from weasyprint import HTML

from backend.core.settings import settings

if TYPE_CHECKING:
    from backend.agents.sow_architect.schema import SowDraft


# Папка с Jinja2-шаблонами. `base_url` для WeasyPrint указывает сюда,
# чтобы `<link rel="stylesheet" href="sow.css">` резолвился правильно.
TEMPLATES_DIR = Path(__file__).parent / "templates"

# Папка для готовых PDF. Создаётся при первом вызове. Под git'ом не
# должна быть (см. .gitignore — outputs/ уже игнорируется).
# Путь относительный — берётся от CWD процесса (обычно — корень проекта).
OUTPUTS_DIR = Path("outputs") / "sow"


# Jinja2 — модульный singleton. autoescape=html критично: данные в
# `draft` содержат пользовательский ввод (название компании, ответы
# на аудит). Без autoescape в HTML могут попасть `<script>`-теги.
_jinja_env = Environment(
    loader=FileSystemLoader(str(TEMPLATES_DIR)),
    autoescape=select_autoescape(["html", "htm", "xml"]),
    trim_blocks=True,
    lstrip_blocks=True,
)


# ════════════════════════════════════════════════════════════════════
# Helpers
# ════════════════════════════════════════════════════════════════════


def _output_filename(inn: str, version: int) -> str:
    """Возвращает имя файла: `{inn}_v{version}_{YYYYMMDDhhmmss}.pdf`.

    Timestamp в UTC: одинаковая сортировка независимо от часового
    пояса хост-машины. Это важно — Docker-контейнер обычно в UTC,
    dev на macOS в локальном времени.
    """
    ts = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    return f"{inn}_v{version}_{ts}.pdf"


def _render_html(draft_data: dict) -> str:
    """Прогоняет SowDraft.model_dump() через Jinja2-шаблон.

    Args:
        draft_data: результат `draft.model_dump()` — словарь с
            сериализованными полями SowDraft. Передаём именно dict,
            а не Pydantic-объект, чтобы шаблон не зависел от наличия
            методов на объекте (тестируется проще).

    Returns:
        HTML-строка, готовая для WeasyPrint.
    """
    template = _jinja_env.get_template("sow.html")
    return template.render(
        draft=draft_data,
        sender_name=settings.sender_name,
        sender_role=settings.sender_role,
        public_offer_url=settings.public_offer_url,
    )


def _ensure_output_dir() -> Path:
    """Создаёт outputs/sow/ если ещё нет. Возвращает абсолютный путь.

    `mkdir(parents=True, exist_ok=True)` — идемпотентно.
    """
    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    return OUTPUTS_DIR


# ════════════════════════════════════════════════════════════════════
# Публичные функции
# ════════════════════════════════════════════════════════════════════


def render_pdf(draft: "SowDraft") -> Path:
    """Рендерит SowDraft → PDF, сохраняет в `outputs/sow/`, возвращает Path.

    Атомарный write: пишем сначала в `.tmp`, потом `rename()`. Если
    WeasyPrint упал — `.tmp`-файл остаётся «осиротевшим», но финальный
    PDF либо целый, либо отсутствует.

    Args:
        draft: финальный SowDraft (со всеми инжектами).

    Returns:
        Path к сохранённому PDF (относительно cwd).

    Raises:
        OSError, weasyprint-specific exceptions при ошибках I/O или
        рендеринга. Runner ловит и пишет в last_error_message.
    """
    _ensure_output_dir()

    filename = _output_filename(draft.meta.inn, draft.version_number)
    final_path = OUTPUTS_DIR / filename
    tmp_path = final_path.with_suffix(".pdf.tmp")

    html_str = _render_html(draft.model_dump(mode="json"))

    # base_url = TEMPLATES_DIR — чтобы относительный href в HTML
    # (sow.css, иконки) резолвился корректно. WeasyPrint без этого
    # будет искать sow.css от CWD и не найдёт.
    logger.info(
        "SoW render PDF: inn={} v{} → {} ({} bytes html)",
        draft.meta.inn, draft.version_number, filename, len(html_str),
    )

    HTML(
        string=html_str,
        base_url=str(TEMPLATES_DIR),
    ).write_pdf(target=str(tmp_path))

    # Атомарный rename. На POSIX — гарантированно атомарно для
    # того же FS. На Windows — Path.replace() тоже работает атомарно.
    tmp_path.replace(final_path)

    size_kb = final_path.stat().st_size // 1024
    logger.info(
        "SoW PDF saved: {} ({} KB)",
        final_path, size_kb,
    )
    return final_path


def render_html_only(draft: "SowDraft") -> str:
    """Возвращает только HTML — без рендеринга в PDF.

    Используется для preview в Inbox («показать без скачивания PDF»)
    и в тестах. PDF-рендеринг через WeasyPrint дорогой (500ms-2s),
    HTML — мгновенно.
    """
    return _render_html(draft.model_dump(mode="json"))
