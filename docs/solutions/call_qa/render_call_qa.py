"""Рендерит docs/solutions/call_qa/templates/call_qa.html в PDF через WeasyPrint.

Разовый скрипт: предложение Салавату по записи и расшифровке звонков
менеджеров (контроль качества). Не часть прод-пайплайна, не подключается
к БД. Тот же WeasyPrint + base_url паттерн, что и render_salavat / SoW.

Запуск:
    python docs/solutions/call_qa/render_call_qa.py
"""
from datetime import datetime, timezone
from pathlib import Path

from weasyprint import HTML

TEMPLATES_DIR = Path(__file__).parent / "templates"
OUTPUT_DIR = Path(__file__).parent / "output"


def main() -> Path:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    html_path = TEMPLATES_DIR / "call_qa.html"
    html_str = html_path.read_text(encoding="utf-8")

    ts = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    output_path = OUTPUT_DIR / f"AI_Digital_Service_call_qa_{ts}.pdf"

    HTML(string=html_str, base_url=str(TEMPLATES_DIR)).write_pdf(
        target=str(output_path)
    )

    print(f"PDF saved: {output_path} ({output_path.stat().st_size // 1024} KB)")
    return output_path


if __name__ == "__main__":
    main()
