"""Проверка сайта кодом (16.11, шаг 1): факты для зацепки «что усилить на сайте» — без модели и сети."""
from __future__ import annotations

import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "site_check", Path(__file__).parents[1] / ".claude/skills/b2b-kp/scripts/site_check.py")
sc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sc)

OLD = """<html><head><title>Главная</title><meta name="generator" content="WordPress 5.2"></head>
<body><h1>Добро пожаловать</h1><h1>Услуги</h1>
<p>Индивидуальный подход и команда профессионалов. Широкий спектр услуг по доступным ценам.</p>
<p>Lorem ipsum dolor sit amet.</p><p>Звоните: +7 (495) 123-45-67</p>
<form><input name="name"><input name="phone"><input name="email"><input name="car"><input name="date"><textarea name="msg"></textarea></form>
<a href="/a">a</a><footer>© 2019 Все права защищены</footer></body></html>"""

GOOD = """<html><head><title>СВ-детейлинг — детейлинг в Москве, ЮАО</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="description" content="Мойка, полировка, керамика за 1 день"></head>
<body><h1>Детейлинг в ЮАО</h1><a href="tel:+74951234567">+7 495 123-45-67</a>
<a href="https://wa.me/7495">WhatsApp</a><a href="https://n1.yclients.com/x">Записаться онлайн</a>
<form><input name="phone"></form><script src="//code.jivo.ru/widget/x"></script><footer>© 2026</footer></body></html>"""


def test_слабый_сайт_все_находки():
    f = sc.check(OLD, url="http://old.ru", year=2026, seconds=6.5, size=3_100_000, https=False)
    text = "\n".join(f)
    assert "нет настройки под телефон" in text and "© 2019" in text and "Lorem ipsum" in text
    assert "индивидуальный подход" in text and "команда профессионалов" in text
    assert "не нажимается" in text          # телефон без tel:
    assert "6 полей" in text and "2 заголовка H1" in text and "нет описания" in text
    assert "WordPress" in text and "без HTTPS" in text and "6.5 с" in text and "замер грубый" in text and "3.1 МБ" in text
    assert "нет кнопок мессенджеров" in text and "нет онлайн-записи" in text


def test_хороший_сайт_без_замечаний():
    f = sc.check(GOOD, url="https://sv.ru", year=2026, seconds=0.8, size=80_000, https=True)
    assert f == ["замечаний кодом нет"]


def test_вывод_для_разбора():
    out = sc.render(["нет настройки под телефон (viewport)"], url="http://old.ru")
    assert out.startswith("== Проверка сайта (код) http://old.ru") and "• нет настройки" in out



def test_три_секунды_не_замечание():
    """Замер с сервера в Малайзии: 3 с — расстояние, а не медленный сайт."""
    f = sc.check(GOOD, url="https://sv.ru", year=2026, seconds=3.3, size=80_000, https=True)
    assert not any("открывал" in x for x in f)
