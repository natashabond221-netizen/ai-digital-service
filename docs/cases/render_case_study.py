"""Рендерит docs/cases/templates/case_study.html в PDF через WeasyPrint.

Разовый скрипт для генерации кейс-документа AI Digital Service.
Не часть прод-пайплайна, не подключается к БД. Использует тот же
WeasyPrint + base_url паттерн, что и SoW-renderer.

Запуск:
    python docs/cases/render_case_study.py
"""
from datetime import datetime, timezone
from pathlib import Path

from weasyprint import HTML

TEMPLATES_DIR = Path(__file__).parent / "templates"
OUTPUT_DIR = Path(__file__).parent / "output"


def main() -> Path:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    html_path = TEMPLATES_DIR / "case_study.html"
    html_str = html_path.read_text(encoding="utf-8")

    ts = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    output_path = OUTPUT_DIR / f"AI_Digital_Service_cases_{ts}.pdf"

    HTML(
        string=html_str,
        base_url=str(TEMPLATES_DIR),
    ).write_pdf(target=str(output_path))

    print(f"PDF saved: {output_path} ({output_path.stat().st_size // 1024} KB)")
    return output_path


if __name__ == "__main__":
    main()
