"""Отправка писем через SMTP собственного ящика.

Второй канал рядом с `email_unisender`. Появился 24.09.2026: ключа
UniSender на проде нет, а продавать надо — без письма со ссылкой
покупатель остаётся с оплатой и без доступа.

Домен `aidigitalservice.ru` обслуживается Mail.ru для бизнеса, и его
SPF уже разрешает отправку (`include:_spf.mail.ru`), поэтому письма
проходят проверку подлинности и не выглядят подделкой.

⚠ Чем этот путь хуже UniSender, если придётся возвращаться:
- лимит ящика (у Mail.ru обычно сотни писем в сутки);
- об отказах узнаём только из ответа сервера в момент отправки —
  отложенный bounce приходит письмом в сам ящик, а не в код;
- репутация отправителя своя, а не провайдерская.

Сам `smtplib` синхронный, поэтому отправка уходит в отдельный поток:
иначе она заблокировала бы обработчик вебхука на время разговора с
почтовым сервером.
"""
from __future__ import annotations

import asyncio
import html
import re
import smtplib
import ssl
from collections.abc import Callable
from email.headerregistry import Address
from email.message import EmailMessage

from loguru import logger

from backend.channels.base import ChannelRecipient, SendResult, SendStatus
from backend.core.settings import settings

# Больше ждать бессмысленно: вебхук платёжки не должен висеть.
SMTP_TIMEOUT_S = 30.0

# URL до первого пробела. Финальную пунктуацию отсекаем отдельно, чтобы
# «смотрите http://x/abc.» не утащило точку внутрь ссылки.
_URL = re.compile(r"(https?://\S+)")
_ХВОСТ = ".,;:!?)"


def _в_html(текст: str, ссылка: Callable[[str], str] | None = None) -> str:
    """Превращает простой текст письма в лёгкий HTML.

    Без inline-стилей и таблиц: почтовые клиенты лучше принимают простую
    разметку, а у нас письмо в несколько строк со ссылкой.

    Ссылку оборачиваем сами: голый URL некоторые клиенты не делают
    кликабельным и рвут при переносе строки — человек не сможет войти.

    Args:
        текст: тело письма в простом виде.
        ссылка: куда на самом деле ведёт адрес (трекинг-редирект); текст ссылки
            остаётся исходным.

    Returns:
        HTML-версия того же текста.
    """
    куски: list[str] = []
    конец = 0
    for m in _URL.finditer(текст):
        куски.append(html.escape(текст[конец:m.start()]))
        адрес = m.group(1)
        хвост = ""
        while адрес and адрес[-1] in _ХВОСТ:
            хвост = адрес[-1] + хвост
            адрес = адрес[:-1]
        href = ссылка(адрес) if ссылка else адрес
        куски.append(f'<a href="{href}">{адрес}</a>{хвост}')
        конец = m.end()
    куски.append(html.escape(текст[конец:]))

    абзацы = "".join(куски).strip().split("\n\n")
    return "\n".join(f"<p>{а.strip().replace(chr(10), '<br>')}</p>"
                     for а in абзацы)


def _собрать(получатель: str, имя: str, тема: str, тело: str,
             ответ_на: str | None = None, html: str | None = None,
             от_кого: str | None = None) -> EmailMessage:
    """Собирает письмо: простой текст плюс HTML.

    Обе версии нужны: почтовики показывают ту, которую умеют, а часть
    клиентов вообще не отображает HTML.

    Args:
        получатель: адрес.
        имя: как обращаться (идёт в заголовок «Кому»).
        тема: тема письма.
        тело: текст в простом виде.
        ответ_на: Reply-To для этого письма (иначе — общий из настроек).
        html: готовая HTML-версия (иначе — из текста).
        от_кого: имя отправителя (иначе — общее из настроек).

    Returns:
        Готовое письмо.
    """
    письмо = EmailMessage()
    письмо["Subject"] = тема
    адрес, домен = settings.email_from.split("@", 1)
    письмо["From"] = Address(от_кого or settings.email_from_name or "", адрес, домен)
    письмо["To"] = получатель
    if ответ_на or settings.email_reply_to:
        письмо["Reply-To"] = ответ_на or settings.email_reply_to
    письмо.set_content(тело)
    письмо.add_alternative(html or _в_html(тело), subtype="html")
    return письмо


def _отправить(письмо: EmailMessage, копия: EmailMessage | None = None,
               копия_на: str | None = None) -> None:
    """Отдаёт письмо почтовому серверу. Блокирующая операция.

    Копия себе уходит вторым письмом в том же соединении; её сбой только
    пишется в лог — заказчику письмо уже ушло, повтор кнопки дал бы дубль.

    Порт 465 — соединение сразу зашифровано (SMTP_SSL). Порт 587 —
    обычное соединение с переходом на шифрование (STARTTLS). Перепутать
    нельзя: `SMTP_SSL` на 587 просто виснет до таймаута.

    Args:
        письмо: собранное письмо.
        копия: письмо-копия (без трекинга) — уходит только на `копия_на`.
        копия_на: адрес копии.

    Raises:
        smtplib.SMTPException: ошибки протокола и авторизации.
        OSError: сетевые сбои.
    """
    контекст = ssl.create_default_context()
    if settings.smtp_port == 465:
        with smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port,
                              context=контекст,
                              timeout=SMTP_TIMEOUT_S) as сервер:
            сервер.login(settings.smtp_user, settings.smtp_password)
            сервер.send_message(письмо)
            _копия(сервер, копия, копия_на)
        return

    with smtplib.SMTP(settings.smtp_host, settings.smtp_port,
                      timeout=SMTP_TIMEOUT_S) as сервер:
        сервер.starttls(context=контекст)
        сервер.login(settings.smtp_user, settings.smtp_password)
        сервер.send_message(письмо)
        _копия(сервер, копия, копия_на)


def _копия(сервер: smtplib.SMTP, копия: EmailMessage | None, копия_на: str | None) -> None:
    """Отправляет копию себе; сбой не пробрасывает (письмо заказчику уже ушло)."""
    if копия is None or not копия_на:
        return
    try:
        сервер.send_message(копия, to_addrs=[копия_на])
    except (smtplib.SMTPException, OSError) as e:
        logger.warning("smtp: копия себе не ушла: {}: {}", type(e).__name__, e)


class EmailSmtpChannel:
    """Канал отправки писем через свой почтовый ящик.

    Реализует тот же контракт, что `EmailUnisenderChannel`, поэтому
    подменяется без правок вызывающего кода.
    """

    name = "smtp"

    async def send(self, recipient: ChannelRecipient, subject: str,
                   body: str, reply_to: str | None = None, html_body: str | None = None,
                   copy_to: str | None = None, from_name: str | None = None) -> SendResult:
        """Отправляет письмо.

        Args:
            recipient: получатель.
            subject: тема.
            body: текст письма.
            reply_to: куда отвечать на это письмо (письма по разборам — в ящик
                агента ответов, чтобы ответ заказчика дошёл до Telegram).
            html_body: своя HTML-версия (с трекингом); иначе — из текста.
            copy_to: адрес копии себе. Копия — отдельное письмо без трекинга:
                обычная BCC несла бы пиксель, и чтение копии сошло бы за «открыто».
            from_name: имя отправителя для этого письма (иначе — общее из настроек).

        Returns:
            Исход попытки. Исключения наружу не пробрасываются: сбой
            почты не должен ронять вызывающий код (доступ к этому моменту
            уже открыт, деньги списаны).
        """
        if not settings.has_smtp:
            # Ненастроенный канал отказывает явно, а не молча «успешно».
            logger.error("smtp: ящик не настроен, письмо не отправлено")
            return SendResult(status=SendStatus.RETRY,
                              error="smtp_not_configured")
        if not recipient.email:
            return SendResult(status=SendStatus.PERMANENT_FAILURE,
                              error="recipient_has_no_email")

        письмо = _собрать(recipient.email, recipient.name, subject, body, reply_to, html_body, from_name)
        копия = (_собрать(recipient.email, recipient.name, subject, body, reply_to, от_кого=from_name)
                 if copy_to else None)
        try:
            # smtplib синхронный: уводим в поток, чтобы разговор с почтовым
            # сервером не блокировал обработчик вебхука.
            await asyncio.to_thread(_отправить, письмо, копия, copy_to)
        except smtplib.SMTPAuthenticationError as e:
            # Это конфиг, а не получатель: RETRY, чтобы сбой был заметен
            # как сбой сервиса, а не как «плохой адрес».
            logger.error("smtp: не приняли пароль — проверь SMTP_PASSWORD: {}", e)
            return SendResult(status=SendStatus.RETRY, error=f"auth_failed: {e}")
        except smtplib.SMTPRecipientsRefused as e:
            logger.warning("smtp: адрес {} отвергнут сервером: {}",
                           recipient.email, e)
            return SendResult(status=SendStatus.PERMANENT_FAILURE,
                              error=f"recipient_refused: {e}")
        except (smtplib.SMTPException, OSError) as e:
            logger.warning("smtp: письмо на {} не ушло: {}: {}",
                           recipient.email, type(e).__name__, e)
            return SendResult(status=SendStatus.RETRY,
                              error=f"{type(e).__name__}: {e}")

        logger.info("smtp: письмо отправлено на {}", recipient.email)
        return SendResult(status=SendStatus.SENT)


_singleton: EmailSmtpChannel | None = None


def get_smtp_channel() -> EmailSmtpChannel:
    """Синглтон. Канал без состояния, плодить незачем."""
    global _singleton
    if _singleton is None:
        _singleton = EmailSmtpChannel()
    return _singleton
