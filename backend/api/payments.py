"""Приём оплаты через Продамус.

POST /payments/prodamus/result — сюда платёжка сообщает об оплате.
Эндпоинт публичен: адрес знает Продамус, но послать на него POST может
кто угодно, поэтому единственная преграда между «оплатил» и «получил
доступ даром» — подпись секретным ключом.

Порядок проверок важен и ни одну нельзя опустить:

1. **Ключ настроен.** Ненастроенный сервис обязан отказать, а не
   принимать всё подряд.
2. **Подпись.** Считается от ВСЕХ присланных полей, включая сумму, —
   поэтому подмена суммы в пути ломает подпись и отдельная сверка с
   выставленным счётом не нужна (в отличие от схемы Робокассы, где сумму
   считала сама платёжка).
3. **Идемпотентность.** Политику повторов Продамус не раскрывает
   («не раскрывается в открытых источниках»), поэтому защита от двойного
   начисления обязательна независимо от их поведения.

Ответ всегда HTTP 200, если уведомление подлинное, — даже когда платёж
отменён или сумма не совпала с тарифом. Иначе Продамус будет слать его
повторно, а разбирать всё равно человеку.
"""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from loguru import logger
from sqlalchemy.orm import Session

from backend.api.leads import get_db
from backend.core import access
from backend.core.access_email import send_access_email
from backend.core.settings import settings
from backend.db.models import Payment
from backend.services import prodamus

router = APIRouter(prefix="/payments", tags=["payments"])

# Сумма платежа → тариф. Источник истины — блок тарифов на лендинге
# (frontend/landing/index.html): 490 / 1490 / 3490 / 7900.
#
# ⚠ При смене цен править ЗДЕСЬ и на лендинге одновременно. Платёж на
# сумму, которой тут нет, доступа не открывает — он помечается `manual`
# и ждёт разбора руками. Это намеренно: молча начислить «что-то
# похожее» нельзя, цена ошибки — деньги.
ТАРИФ_ПО_СУММЕ: dict[int, str] = {
    490: "song",
    1490: "clip",
    3490: "bundle",
    7900: "host",
}

# Продамус сообщает об успехе только этим значением; остальные
# (`order_canceled`, `order_denied`) — отказ.
УСПЕХ = "success"

# Редакция оферты и политики, действующая на момент согласия. Пишется в
# `users.consent_docs_version`: без неё невозможно доказать, ЧТО именно
# человек принял — тексты со временем меняются.
#
# ⚠ Менять при КАЖДОЙ правке оферты или политики, затрагивающей права
# заказчика или состав передаваемых данных.
DOCS_VERSION = "2026-09-24"


def _тариф_по_сумме(сумма: str) -> str | None:
    """Сопоставляет оплаченную сумму с тарифом.

    Дробная часть отбрасывается: Продамус может прислать «3490.00», а
    тариф тот же.

    Args:
        сумма: строка суммы, как прислана.

    Returns:
        Ключ тарифа или None, если сумма не совпала ни с одним.
    """
    try:
        рубли = int(float(str(сумма).replace(",", ".").strip()))
    except (TypeError, ValueError):
        return None
    return ТАРИФ_ПО_СУММЕ.get(рубли)


@router.post("/prodamus/result")
async def prodamus_result(request: Request,
                          db: Session = Depends(get_db)) -> dict:
    """Принимает уведомление об оплате и открывает доступ.

    Args:
        request: запрос целиком — нужны и form-поля, и заголовок `Sign`.
        db: сессия БД.

    Returns:
        `{"status": "ok"}` с кодом 200 — Продамус считает уведомление
        принятым и не повторяет его.

    Raises:
        HTTPException: 503 — приём оплаты не настроен; 403 — подпись
            неверна или отсутствует.
    """
    if not settings.has_prodamus:
        logger.error("продамус: секретный ключ не задан, уведомление отклонено")
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail="payments_not_configured")

    плоские = dict((await request.form()).items())
    подпись = request.headers.get("Sign", "")
    данные = prodamus.распаковать(плоские)

    if not prodamus.verify(данные, settings.prodamus_secret_key, подпись):
        # Ни присланную подпись, ни тем более ключ в лог не пишем.
        logger.warning("продамус: неверная подпись, заказ {}",
                       плоские.get("order_id", "?"))
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="bad_signature")

    order_id = str(плоские.get("order_id") or "").strip()
    if not order_id:
        logger.error("продамус: уведомление без order_id")
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="no_order_id")

    # Повтор уведомления. Отвечаем успехом — иначе повторы продолжатся, —
    # но ничего не начисляем заново.
    существующий = db.query(Payment).filter_by(order_id=order_id).one_or_none()
    if существующий is not None:
        logger.info("продамус: повторное уведомление по заказу {}, "
                    "статус {}", order_id, существующий.status)
        return {"status": "ok"}

    сумма = str(плоские.get("sum") or "")
    почта = str(плоские.get("customer_email") or "").strip().lower()
    статус_платежа = str(плоские.get("payment_status") or "")

    платёж = Payment(order_id=order_id, amount=сумма, email=почта,
                     raw_result=плоские)
    db.add(платёж)

    if статус_платежа != УСПЕХ:
        платёж.status = "failed"
        db.commit()
        logger.info("продамус: заказ {} не оплачен ({})",
                    order_id, статус_платежа)
        return {"status": "ok"}

    тариф = _тариф_по_сумме(сумма)
    if тариф is None or not почта:
        # Деньги пришли, но начислить нечего: либо сумма не из тарифов
        # (скидка, частичная оплата), либо нет адреса, куда слать доступ.
        платёж.status = "manual"
        платёж.paid_at = datetime.now(timezone.utc)
        db.commit()
        logger.error("продамус: заказ {} оплачен на {}, но доступ НЕ выдан "
                     "(тариф {}, почта {!r}) — разобрать руками",
                     order_id, сумма, тариф, почта)
        return {"status": "ok"}

    # Согласия человек отмечает на странице оплаты ДО платежа: там две
    # галочки — обработка персональных данных и оферта магазина. Раз
    # платёж состоялся, обе были проставлены: без них Продамус не даёт
    # перейти к оплате.
    #
    # ⚠ Согласия на трансграничную передачу отдельной галочкой НЕТ:
    # Продамус не позволяет добавить свою (проверено 24.09.2026).
    # Поэтому оно взято ТЕКСТОМ ОФЕРТЫ — пункт 8.2, выделенный отдельным
    # блоком. Менять этот пункт нельзя, не поменяв здесь: связь между
    # согласием и тем, где оно получено, должна быть прослеживаемой.
    user, токен = access.grant_access(
        db, email=почта, name=str(плоские.get("customer_extra") or ""),
        tariff=тариф,
        consents={"oferta": True, "pd": True, "cross_border": True},
        ip="", docs_version=DOCS_VERSION)

    платёж.status = "paid"
    платёж.tariff = тариф
    платёж.paid_at = datetime.now(timezone.utc)
    db.commit()
    logger.info("продамус: заказ {} оплачен на {}, доступ открыт для {}",
                order_id, сумма, почта)

    ссылка = f"{settings.api_base_url}/auth/enter?token={токен}"
    # Письмо шлём ПОСЛЕ коммита: доступ уже открыт, и сбой почты его не
    # отменяет — человек напишет, мы вышлем ссылку заново.
    await send_access_email(email=почта, name=user.name, link=ссылка,
                            tariff=тариф)
    return {"status": "ok"}
