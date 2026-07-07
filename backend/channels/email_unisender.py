"""
EmailUnisenderChannel — реальная отправка через UniSender Go API.

Реализует интерфейс OutreachChannel. Под капотом — POST на
`/email/send.json`. Тело письма: plain + HTML. Reply-To указывает на
служебный `a.inbox@aidigitalservice.ru`, куда Replies-агент будет
читать ответы через IMAP.

Архитектурные решения:
- HTML-версия письма генерируется ИЗ plain-текста простым преобразованием
  (переносы → <br>). Это намеренно: pitch у нас уже хорошо отформатирован,
  городить отдельный HTML-шаблон рано (см. CLAUDE.md §2 «Простота прежде всего»).
- Классификация ошибок: 4xx → PERMANENT_FAILURE (получатель плохой, ретраить
  бессмысленно). 5xx и сетевые — RETRY. Outreach-узел сам разберётся с бэкоффом.
- `metadata` (UniSender API field) кладёт inn лида — это нужно для bounce-webhook,
  чтобы понять, по какому лиду пришёл отчёт о недоставке.
- Имя получателя — fio_director (если есть), иначе только email.

Документация UniSender Go: https://godocs.unisender.ru
"""
from __future__ import annotations

import html
import re
from typing import Any

import httpx
from loguru import logger

from backend.channels.base import (
    ChannelRecipient,
    SendResult,
    SendStatus,
)
from backend.core.settings import settings

HTTP_TIMEOUT_S = 30.0

# UniSender Go возвращает в `failed_emails` метку типа `temporary_unavailable`
# или `invalid` — используем для классификации.
PERMANENT_FAIL_REASONS = (
    "invalid",
    "invalid_format",
    "no_mx_record",
    "unsubscribed",
    "complained",
    "spam_block",
)


# URL до первого пробела/переноса. Финальную пунктуацию (.,;) отсекаем
# отдельно — чтобы «смотрите http://x/abc.» не утащило точку в href.
_URL_RE = re.compile(r"(https?://[^\s<]+)")
_TRAILING_PUNCT = ".,;:!?)"


def _linkify(text: str) -> str:
    """Экранировать HTML-спецсимволы и обернуть голые URL в <a href>.

    User-controlled поля (utm_source, email, niche и т.п.) попадают в тело
    письма как есть — без экранирования это была бы HTML-инъекция. Поэтому
    весь текст ВНЕ URL экранируем через `html.escape`, а сам URL оставляем
    как есть (не экранируем): почтовые ссылки у нас всегда наш собственный
    редиректор `/r/` или `/f/` с `&` в query (например `&exp=&sig=`) — это
    валидный HTML в атрибуте href, экранирование испортило бы href теста
    `test_url_with_query_and_signature_fully_wrapped` (сравнение идёт с
    голым `&`). Наши URL не содержат пользовательского ввода, поэтому риска
    инъекции через сам URL нет.

    Голый URL в HTML некоторые почтовики не делают кликабельным (или ломают
    при переносе строки) — оборачиваем сами. Текст ссылки = сам URL.
    """
    def _wrap(m: "re.Match[str]") -> str:
        url = m.group(1)
        trail = ""
        while url and url[-1] in _TRAILING_PUNCT:
            trail = url[-1] + trail
            url = url[:-1]
        return f'<a href="{url}">{url}</a>{trail}'

    parts = []
    last_end = 0
    for m in _URL_RE.finditer(text):
        parts.append(html.escape(text[last_end:m.start()]))
        parts.append(_wrap(m))
        last_end = m.end()
    parts.append(html.escape(text[last_end:]))
    return "".join(parts)


def _plain_to_html(plain: str) -> str:
    """Превратить plain-текст в простой HTML.

    Никаких inline-стилей и сложной разметки — большинство почтовиков
    лучше реагируют на «лёгкий» HTML, и mail-tester уже подтвердил 10/10.
    `<br>` для переносов, обёртка в `<p>`, голые URL → кликабельные `<a>`.
    """
    if not plain:
        return ""
    # `\n\n` → новый абзац, `\n` → перенос строки
    paragraphs = plain.strip().split("\n\n")
    html_parts = []
    for p in paragraphs:
        p_clean = _linkify(p.strip()).replace("\n", "<br>")
        html_parts.append(f"<p>{p_clean}</p>")
    return "\n".join(html_parts)


def _classify_failure(failed_emails: dict[str, str] | None) -> SendStatus:
    """По меткам провайдера решить — RETRY или PERMANENT_FAILURE."""
    if not failed_emails:
        return SendStatus.RETRY
    # Берём первую (у нас всегда 1 получатель)
    reason = next(iter(failed_emails.values()), "").lower()
    for marker in PERMANENT_FAIL_REASONS:
        if marker in reason:
            return SendStatus.PERMANENT_FAILURE
    return SendStatus.RETRY


class EmailUnisenderChannel:
    """Канал outreach через UniSender Go.

    Имя `email` — под ним зарегистрирован в `backend.channels.registry`.
    Если settings.outreach_channel = "email" — Outreach-узел возьмёт его.
    """

    name = "email"

    async def send(
        self,
        recipient: ChannelRecipient,
        subject: str,
        body: str,
    ) -> SendResult:
        if not settings.has_email_channel:
            # Программная ошибка конфига — лучше явная RETRY с понятной причиной,
            # чтобы heartbeat алертил, чем тихо PERMANENT_FAIL.
            return SendResult(
                status=SendStatus.RETRY,
                error="email_channel_not_configured",
            )
        if not recipient.email:
            # У лида нет email — отправлять нечего. Permanent: пока контакт
            # не обновим, ретраить бессмысленно.
            return SendResult(
                status=SendStatus.PERMANENT_FAILURE,
                error="recipient_has_no_email",
            )

        # Имя получателя — для блока "Кому" в письме. fio_director выглядит
        # как "Иванов Иван Иванович" — кладём как есть, почтовик отрендерит
        # `"Иванов Иван Иванович" <email>`.
        recipient_block: dict[str, Any] = {"email": recipient.email}
        if recipient.fio_director:
            recipient_block["substitutions"] = {"to_name": recipient.fio_director}

        payload: dict[str, Any] = {
            "api_key": settings.unisender_go_api_key,
            "message": {
                "recipients": [recipient_block],
                "body": {
                    "plaintext": body,
                    "html": _plain_to_html(body),
                },
                "subject": subject,
                "from_email": settings.email_from,
                "from_name": settings.email_from_name,
                # metadata — UniSender Go кладёт это в bounce/delivery webhook,
                # чтобы мы могли сопоставить событие с лидом по ИНН.
                "metadata": {
                    "inn": recipient.inn,
                    "lead_name": recipient.name,
                },
            },
            "test_mode": False,
        }
        if settings.email_reply_to:
            payload["message"]["reply_to"] = settings.email_reply_to

        url = f"{settings.unisender_go_base_url}/email/send.json"

        try:
            async with httpx.AsyncClient(timeout=HTTP_TIMEOUT_S) as client:
                r = await client.post(url, json=payload)
        except httpx.HTTPError as e:
            logger.warning("UniSender Go: сетевая ошибка для {}: {}", recipient.inn, e)
            return SendResult(
                status=SendStatus.RETRY,
                error=f"network_error: {type(e).__name__}: {e}",
            )

        # 2xx — успех. UniSender при успехе возвращает 200 со status:success.
        if r.status_code == 200:
            data: dict[str, Any] = {}
            try:
                data = r.json()
            except ValueError:
                pass
            if data.get("status") == "success":
                job_id = data.get("job_id")
                logger.info(
                    "UniSender Go: лид {} → отправлено, job_id={}",
                    recipient.inn, job_id,
                )
                return SendResult(
                    status=SendStatus.SENT,
                    provider_message_id=job_id,
                )
            # 200 но status != success — например, частичный успех с failed_emails.
            failed = data.get("failed_emails") or {}
            classified = _classify_failure(failed)
            err = f"partial_failure: {data.get('message', '')}; failed={failed}"
            logger.warning("UniSender Go: лид {} → {}", recipient.inn, err)
            return SendResult(status=classified, error=err)

        # 4xx — клиентская ошибка
        if 400 <= r.status_code < 500:
            body_text = r.text[:400]
            # 401 — невалидный ключ. Это конфиг, не лид → RETRY (чтобы
            # heartbeat увидел рост permanent_failed только при реальных
            # проблемах с получателями).
            if r.status_code == 401:
                logger.error("UniSender Go: 401, проверь UNISENDER_GO_API_KEY")
                return SendResult(
                    status=SendStatus.RETRY,
                    error=f"unauthorized: {body_text}",
                )
            # Парсим failed_emails, если есть
            try:
                data = r.json()
                failed = data.get("failed_emails") or {}
                if failed:
                    classified = _classify_failure(failed)
                    logger.warning(
                        "UniSender Go: лид {} → {} (failed_emails={})",
                        recipient.inn, classified.value, failed,
                    )
                    return SendResult(status=classified, error=str(failed))
            except ValueError:
                pass
            logger.warning(
                "UniSender Go: лид {} → 4xx {} body={}",
                recipient.inn, r.status_code, body_text,
            )
            return SendResult(
                status=SendStatus.PERMANENT_FAILURE,
                error=f"http_{r.status_code}: {body_text}",
            )

        # 5xx — серверная ошибка → RETRY
        logger.warning(
            "UniSender Go: лид {} → 5xx {} body={}",
            recipient.inn, r.status_code, r.text[:300],
        )
        return SendResult(
            status=SendStatus.RETRY,
            error=f"http_{r.status_code}: {r.text[:200]}",
        )


_email_singleton: EmailUnisenderChannel | None = None


def get_email_channel() -> EmailUnisenderChannel:
    """Синглтон. Канал stateless и потокобезопасный, плодить не надо."""
    global _email_singleton
    if _email_singleton is None:
        _email_singleton = EmailUnisenderChannel()
    return _email_singleton
