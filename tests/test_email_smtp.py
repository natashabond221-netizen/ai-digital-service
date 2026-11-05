"""Отправка писем через SMTP своего ящика.

Второй канал рядом с UniSender: ключа UniSender на проде нет, а домен
`aidigitalservice.ru` обслуживается Mail.ru для бизнеса, и SPF уже
разрешает отправку через него — письма пройдут проверку подлинности.

Живой отправки в тестах нет: сервер подменён. Иначе прогон слал бы
письма на выдуманные адреса и жёг лимит ящика.
"""
import asyncio
import smtplib
from unittest.mock import MagicMock, patch

from backend.channels.base import ChannelRecipient, SendStatus
from backend.channels.email_smtp import EmailSmtpChannel


def _канал(monkeypatch, **правки):
    """Канал с настроенным ящиком (значения выдуманные)."""
    from backend.core.settings import settings
    значения = {
        "smtp_host": "smtp.mail.ru", "smtp_port": 465,
        "smtp_user": "m.gorbunov@aidigitalservice.ru",
        "smtp_password": "пароль-приложения",
        "email_from": "m.gorbunov@aidigitalservice.ru",
        "email_from_name": "Studio Digital",
    }
    значения.update(правки)
    for имя, значение in значения.items():
        monkeypatch.setattr(settings, имя, значение, raising=False)
    return EmailSmtpChannel()


def test_письмо_уходит_и_несёт_текст(monkeypatch):
    """Успешная отправка: письмо собрано и передано серверу."""
    канал = _канал(monkeypatch)
    сервер = MagicMock()
    with patch("smtplib.SMTP_SSL") as smtp:
        smtp.return_value.__enter__.return_value = сервер
        итог = asyncio.run(канал.send(
            ChannelRecipient(email="klient@mail.ru", name="Иван"),
            "Ваша студия открыта", "Здравствуйте.\n\nВот вход: https://x/y"))

    assert итог.status == SendStatus.SENT
    сервер.login.assert_called_once()
    письмо = сервер.send_message.call_args.args[0]
    assert письмо["To"] == "klient@mail.ru"
    assert письмо["Subject"] == "Ваша студия открыта"
    assert "https://x/y" in письмо.get_body(("plain",)).get_content()


def test_письмо_идёт_и_текстом_и_html(monkeypatch):
    """Почтовики по-разному показывают письма — шлём обе версии.

    HTML нужен, чтобы ссылка была кликабельной: голый URL некоторые
    клиенты не подсвечивают и рвут при переносе строки.
    """
    канал = _канал(monkeypatch)
    сервер = MagicMock()
    with patch("smtplib.SMTP_SSL") as smtp:
        smtp.return_value.__enter__.return_value = сервер
        asyncio.run(канал.send(ChannelRecipient(email="a@b.ru"), "Тема",
                               "Ссылка: https://studio.example.ru/вход"))

    письмо = сервер.send_message.call_args.args[0]
    типы = {ч.get_content_type() for ч in письмо.walk()}
    assert "text/plain" in типы and "text/html" in типы
    html = письмо.get_body(("html",)).get_content()
    assert '<a href="https://studio.example.ru/вход">' in html


def test_отправитель_подписан_именем(monkeypatch):
    """В поле «От кого» человек видит название, а не голый адрес."""
    канал = _канал(monkeypatch)
    сервер = MagicMock()
    with patch("smtplib.SMTP_SSL") as smtp:
        smtp.return_value.__enter__.return_value = сервер
        asyncio.run(канал.send(ChannelRecipient(email="a@b.ru"), "Т", "Т"))

    письмо = сервер.send_message.call_args.args[0]
    assert "Studio Digital" in письмо["From"]
    assert "m.gorbunov@aidigitalservice.ru" in письмо["From"]


def test_ненастроенный_ящик_отказывает(monkeypatch):
    """Без пароля канал обязан отказать, а не делать вид, что отправил."""
    канал = _канал(monkeypatch, smtp_password=None)
    итог = asyncio.run(канал.send(ChannelRecipient(email="a@b.ru"), "Т", "Т"))
    assert итог.status == SendStatus.RETRY
    assert "not_configured" in (итог.error or "")


def test_получатель_без_адреса_отбивается(monkeypatch):
    """Слать некуда — повторять бессмысленно."""
    канал = _канал(monkeypatch)
    итог = asyncio.run(канал.send(ChannelRecipient(email=None), "Т", "Т"))
    assert итог.status == SendStatus.PERMANENT_FAILURE


def test_неверный_пароль_не_роняет_сервис(monkeypatch):
    """Ошибка входа — это конфиг, а не получатель: RETRY, не отказ."""
    канал = _канал(monkeypatch)
    with patch("smtplib.SMTP_SSL") as smtp:
        smtp.return_value.__enter__.return_value.login.side_effect = (
            smtplib.SMTPAuthenticationError(535, b"bad password"))
        итог = asyncio.run(канал.send(ChannelRecipient(email="a@b.ru"), "Т", "Т"))

    assert итог.status == SendStatus.RETRY
    assert "auth" in (итог.error or "").lower()


def test_несуществующий_адрес_помечается_навсегда(monkeypatch):
    """Сервер отверг получателя — ретраить бессмысленно."""
    канал = _канал(monkeypatch)
    with patch("smtplib.SMTP_SSL") as smtp:
        smtp.return_value.__enter__.return_value.send_message.side_effect = (
            smtplib.SMTPRecipientsRefused({"нет@нигде.ру": (550, b"no such user")}))
        итог = asyncio.run(канал.send(ChannelRecipient(email="нет@нигде.ру"),
                                      "Т", "Т"))

    assert итог.status == SendStatus.PERMANENT_FAILURE


def test_сеть_отвалилась_попробуем_ещё(monkeypatch):
    """Временная беда — не повод терять письмо."""
    канал = _канал(monkeypatch)
    with patch("smtplib.SMTP_SSL", side_effect=OSError("сеть недоступна")):
        итог = asyncio.run(канал.send(ChannelRecipient(email="a@b.ru"), "Т", "Т"))

    assert итог.status == SendStatus.RETRY


def test_порт_587_идёт_через_starttls(monkeypatch):
    """465 — сразу TLS, 587 — обычное соединение с переходом на TLS.

    Перепутать нельзя: на 587 SMTP_SSL просто зависает до таймаута.
    """
    канал = _канал(monkeypatch, smtp_port=587)
    сервер = MagicMock()
    with patch("smtplib.SMTP") as smtp, patch("smtplib.SMTP_SSL") as ssl_smtp:
        smtp.return_value.__enter__.return_value = сервер
        asyncio.run(канал.send(ChannelRecipient(email="a@b.ru"), "Т", "Т"))

    assert not ssl_smtp.called, "на 587 нельзя SMTP_SSL"
    сервер.starttls.assert_called_once()


def test_своё_html_и_чистая_копия_себе(monkeypatch):
    """Письмо заказчику — с пикселем; копия себе — отдельным письмом без него.

    Обычная BCC — та же копия с пикселем: Михаил открыл бы свою копию,
    и письмо засчиталось бы «открытым».
    """
    канал = _канал(monkeypatch)
    сервер = MagicMock()
    with patch("smtplib.SMTP_SSL") as smtp:
        smtp.return_value.__enter__.return_value = сервер
        итог = asyncio.run(канал.send(
            ChannelRecipient(email="klient@mail.ru"), "Тема", "Смотрите https://x.ru",
            html_body='<p>трек</p><img src="https://api/t/o/t.gif">', copy_to="me@x.ru"))

    assert итог.status == SendStatus.SENT
    (основное, _), (копия, kw) = [(c.args[0], c.kwargs) for c in сервер.send_message.call_args_list]
    assert "t/o/t.gif" in основное.get_body(("html",)).get_content()
    assert kw == {"to_addrs": ["me@x.ru"]} and копия["To"] == "klient@mail.ru"
    html_копии = копия.get_body(("html",)).get_content()
    assert "t/o/" not in html_копии and '<a href="https://x.ru">' in html_копии


def test_сбой_копии_не_делает_письмо_неотправленным(monkeypatch):
    """Заказчику ушло — копия упала: это всё равно «отправлено», иначе повторная кнопка = дубль."""
    канал = _канал(monkeypatch)
    сервер = MagicMock()
    сервер.send_message.side_effect = [None, smtplib.SMTPException("limit")]
    with patch("smtplib.SMTP_SSL") as smtp:
        smtp.return_value.__enter__.return_value = сервер
        итог = asyncio.run(канал.send(ChannelRecipient(email="k@mail.ru"), "Т", "Т", copy_to="me@x.ru"))
    assert итог.status == SendStatus.SENT
