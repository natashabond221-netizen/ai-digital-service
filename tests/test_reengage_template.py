"""Re-engagement template — smoke. Логика будет в Task 3."""
from __future__ import annotations


def test_module_imports() -> None:
    from backend.agents.re_engagement import templates
    assert templates.REENGAGEMENT_VERSION == "v1"


def test_new_settings_defaults() -> None:
    from backend.core.settings import settings
    assert settings.unisender_webhook_header_name == "X-Sender-Signature"
    assert settings.reengagement_enabled is False
    assert settings.reengagement_hourly_limit == 50


def test_render_followup_with_fio() -> None:
    from backend.agents.re_engagement.templates import render_followup

    class _Lead:
        inn = "5904370029"
        fio_director = "Иванов Михаил Геннадьевич"  # DaData: Фамилия Имя Отчество

    subject, body = render_followup(_Lead(), "Как оптимизировать учёт материалов?")

    assert subject == "Re: Как оптимизировать учёт материалов?"
    # Приветствие — формат "Имя Отчество, добрый день." (см. feedback_pitch_greeting)
    assert body.startswith("Михаил Геннадьевич, добрый день.\n\n")  # parts[1]+parts[2]
    assert "Пишу уточнить — удалось посмотреть расчёт?" in body
    assert "не сейчас" in body
    assert body.endswith("\nМихаил\n") or body.endswith("\nМихаил")
    # Никаких эмодзи, никаких регалий, никаких PS-ссылок
    assert "https://" not in body
    assert "P.S." not in body and "PS:" not in body


def test_render_followup_without_fio() -> None:
    from backend.agents.re_engagement.templates import render_followup

    class _Lead:
        inn = "5904370029"
        fio_director = None

    subject, body = render_followup(_Lead(), "Тема")

    assert subject == "Re: Тема"
    assert body.startswith("Добрый день.\n\n")
    # НЕ должно быть "Уважаемый коллега" или "Здравствуйте, коллега"
    assert "коллега" not in body.lower()


def test_render_followup_strips_existing_re_prefix() -> None:
    from backend.agents.re_engagement.templates import render_followup

    class _Lead:
        inn = "5904370029"
        fio_director = "Иванов Иван Иванович"   # DaData: Фамилия Имя Отчество

    subject, _ = render_followup(_Lead(), "Re: Re: Тема")
    assert subject == "Re: Тема"


def test_render_followup_extracts_name_otchestvo_only() -> None:
    """Из ФИО берём только Имя Отчество (без фамилии)."""
    from backend.agents.re_engagement.templates import render_followup

    class _Lead:
        inn = "5904370029"
        fio_director = "Петров Пётр Петрович"  # стандартный порядок "Фамилия Имя Отчество"

    _, body = render_followup(_Lead(), "Тема")
    # Берём элементы 1 и 2 (Имя Отчество), не "Петров Пётр"
    assert body.startswith("Пётр Петрович, добрый день.")
