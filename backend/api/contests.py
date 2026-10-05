"""API раздела «Конкурсы» Studio: бриф вечера → блок программы.

Отдельный роутер, а не ручки внутри studio.py: раздел самостоятельный —
ведущий приходит за конкурсами, не покупая песню, и его бриф не имеет
ничего общего с брифом песни.

Генерация синхронная, без фоновой задачи и SSE (в отличие от песни и
клипа): здесь только текст, ответ приходит за десятки секунд, а не минуты.
Фоновая задача с опросом статуса добавила бы таблицу job'ов и поток
событий ради экономии, которой нет.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, Cookie, Depends, HTTPException
from fastapi.responses import Response
from loguru import logger
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.agents.contest.advisor import ask_node
from backend.agents.contest.graph import run as run_contest_graph
from backend.agents.contest.toast_nodes import build_toasts_node
from backend.agents.contest.renderer import (pdf_filename,
                                            render_program_pdf)
from backend.core.llm_router import (LLMChainExhaustedError,
                                     router as default_router)
from backend.db import session as _session_module
from backend.db.models import ContestProgramRow, Subscriber

from backend.api.studio import потолок_llm, требуется_доступ

router = APIRouter(prefix="/studio/contests", tags=["contests"])

# Суточный потолок по всему сервису. Смысл не в экономии — блок конкурсов
# стоит около рубля против 334 ₽ за клип, и личной квоты у конкурсов нет
# намеренно (решение 28.09: внутри доступа они бесплатны). Потолок здесь
# против скрипта-перебора: кто-то с общим кодом в цикле сожжёт токены и
# упрётся в лимиты провайдера, а тогда встанут ПЛАТНЫЕ ручки — песня и
# портрет. Считается по БД, а не в памяти: словарь умирает при рестарте.
DAILY_LIMIT = 200

# Сколько конкурсов можно просить за один прогон. Верх — потолок
# валидатора (MAX_SLOTS): больше гости за вечер не выдержат.
MIN_COUNT, MAX_COUNT = 3, 8

EVENTS = ("wedding", "birthday", "corporate", "friends", "anniversary")
VENUES = ("banquet_long_table", "banquet_round_tables", "small_cafe",
          "outdoor", "restaurant_with_stage")


def get_db() -> Session:
    """FastAPI-зависимость: открывает сессию на запрос, закрывает по выходу."""
    db = _session_module.SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _check_rate(db: Session) -> None:
    """Ограничивает число сборок блока за сутки по всему сервису.

    Args:
        db: сессия БД.

    Raises:
        HTTPException: суточный потолок исчерпан (429).
    """
    since = datetime.now(timezone.utc) - timedelta(days=1)
    made = db.execute(
        select(func.count()).select_from(ContestProgramRow)
        .where(ContestProgramRow.created_at >= since)).scalar_one()
    if made >= DAILY_LIMIT:
        logger.warning("конкурсы: суточный потолок {} исчерпан", DAILY_LIMIT)
        raise HTTPException(status_code=429,
                            detail="лимит сборок на сегодня исчерпан")


# Кому открыт раздел. Решение Михаила 02.10.2026: конкурсы входят только в
# пакет для ведущих (и в доступ владельца). Покупатель песни, клипа или
# связки получает 403 — никаких «попробовать».
CONTEST_TARIFFS = ("host", "owner")


def требуется_ведущий(
        sub: Subscriber | None = Depends(требуется_доступ)) -> Subscriber | None:
    """Зависимость FastAPI: пускает в конкурсы только тарифы ведущих.

    Поверх `требуется_доступ`, а не вместо: сперва «кто ты» (401), затем
    «что ты купил» (403). Зависимостью, а не проверкой в теле: отказ
    обязан случиться до разбора тела запроса (прод 24.09.2026).

    Вход по общему коду (`sub is None`) — свои и демо, пускается.

    Истёкший пакет сюда не доходит: срок проверяет `требуется_доступ`
    (403 «Срок пакета истёк») — одно место для всех платных ручек.

    Args:
        sub: подписчик из `требуется_доступ` или None (общий код).

    Returns:
        Тот же подписчик или None.

    Raises:
        HTTPException: тариф не ведущего (403).
    """
    if sub is None:
        return None
    if sub.tariff not in CONTEST_TARIFFS:
        raise HTTPException(status_code=403,
                            detail="Конкурсы входят в пакет для ведущих")
    return sub


class GuestIn(BaseModel):
    """Карточка гостя: кого ведущий может позвать поимённо.

    До неё конкурсы звали «добровольца от стола» — гости оставались
    безликими, и половина ценности персонализации терялась. Имя и роль
    позволяют модели строить конкурс вокруг конкретного человека, а
    хобби — придумать ему задание, которое он точно вытянет.

    ⚠ Персональные данные живых людей.
    """

    name: str = Field(max_length=80)
    role: str = Field(default="", max_length=80)    # сын, коллега, сватья
    about: str = Field(default="", max_length=200)  # хобби, чем известен


class BriefIn(BaseModel):
    """Бриф вечера — короткий, отдельный от брифа песни.

    Только то, что меняет ВЫБОР конкурса: повод задаёт запретные темы,
    площадка — физику, возраст гостей — кого можно поднимать со стула,
    факты — чем конкурс отличается от найденного в интернете.
    """

    event: Literal[EVENTS]
    venue: Literal[VENUES] | None = None
    guests_count: int | None = Field(default=None, ge=1, le=1000)
    hours: int | None = Field(default=None, ge=1, le=24)
    heroes: str = Field(default="", max_length=200)
    ages: str = Field(default="", max_length=200)
    style: str = Field(default="", max_length=200)
    # Факты о героях и гостях — то, из чего рождается персональный конкурс.
    # ⚠ Персональные данные живых людей.
    facts: list[Annotated[str, Field(max_length=300)]] = Field(
        default=[], max_length=12)
    # Гости поимённо — кого можно звать в конкурс лично. Потолок 20:
    # больше ведущий не держит в голове, а промпт раздувается.
    guests: list[GuestIn] = Field(default=[], max_length=20)
    # Что заказчик запретил трогать (развод, болезнь, бывшие, увольнения).
    taboo: str = Field(default="", max_length=500)
    count: int = Field(default=5, ge=MIN_COUNT, le=MAX_COUNT)


class ProgramOut(BaseModel):
    """Готовый блок или пометки, почему он собрался не полностью.

    Attributes:
        program_id: идентификатор для возврата к программе позже.
        program: блок программы; None — собрать не удалось.
        warnings: претензии валидатора, которые модель не выправила. Не
            прячем: ведущему важнее знать, что конкурс 3 сомнителен, чем
            получить гладкий блок с провалом в зале.
        toasts: блок поздравлений того же вечера; None — не заказывали.
        toast_warnings: претензии валидатора к поздравлениям.
    """

    program_id: str
    program: dict | None
    warnings: list[str] = []
    toasts: dict | None = None
    toast_warnings: list[str] = []


@router.post("", response_model=ProgramOut)
async def create_program(body: BriefIn,
                         sub: Subscriber | None = Depends(требуется_ведущий),
                         db: Session = Depends(get_db)) -> ProgramOut:
    """Собирает блок конкурсов под конкретный вечер.

    Квоты не проверяются намеренно: внутри доступа конкурсы бесплатны
    (решение 28.09) — себестоимость прогона около рубля, а раздел работает
    крючком к платным песне и клипу. От перебора защищает суточный потолок.

    Args:
        body: бриф вечера.
        sub: подписчик или None (вход по общему коду).
        db: сессия БД.

    Returns:
        Блок программы с идентификатором для возврата к нему позже.

    Raises:
        HTTPException: 429 — суточный потолок; 503 — LLM недоступен.
    """
    _check_rate(db)
    brief = body.model_dump(exclude={"count"})
    try:
        state = await run_contest_graph(brief=brief, count=body.count)
    except LLMChainExhaustedError as e:
        logger.warning("конкурсы: LLM недоступен: {}", e)
        raise HTTPException(status_code=503,
                            detail="LLM недоступен, попробуйте позже")

    row = ContestProgramRow(
        event=body.event, brief=brief, program=state.get("program"),
        errors=state.get("errors") or [],
        subscriber_id=sub.id if sub is not None else None)
    db.add(row)
    db.commit()
    logger.info("конкурсы: блок {} собран, повод={}, попыток={}",
                row.id, body.event, state.get("attempts"))
    return ProgramOut(program_id=str(row.id), program=row.program,
                      warnings=list(row.errors or []))


# Суммарный потолок переписки с помощником (знаков).
ASK_MAX_CHARS = 20000


class Message(BaseModel):
    """Одна реплика переписки."""

    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=4000)


class AskIn(BaseModel):
    """Вопрос ведущего помощнику.

    История приходит от клиента и на сервере НЕ хранится: разговор живёт в
    рамках подготовки к одному вечеру, после праздника не нужен, а несёт те
    же персональные данные, что бриф. Хранить — значит заводить ещё один
    носитель ПДн со своим сроком уборки.
    """

    messages: list[Message] = Field(min_length=1, max_length=40)
    # Программа, если она уже собрана: помощник увидит конкурсы и бриф и
    # сможет править конкретный номер. Пусто — общие вопросы ремесла.
    program_id: str = Field(default="", max_length=64)

    @model_validator(mode="after")
    def _total_size(self) -> "AskIn":
        # 40 реплик по 4000 знаков — 160 тысяч знаков в один вызов LLM.
        # Переписка у одного вечера короткая; потолок суммы — против
        # раздутого запроса, который сжигает токены за раз.
        total = sum(len(m.content) for m in self.messages)
        if total > ASK_MAX_CHARS:
            raise ValueError(f"переписка длиннее {ASK_MAX_CHARS} знаков — "
                             f"начните новый разговор")
        return self


class AskOut(BaseModel):
    """Ответ помощника."""

    reply: str


@router.post("/ask", response_model=AskOut)
async def ask_advisor(body: AskIn,
                      sub: Subscriber | None = Depends(требуется_ведущий),
                      db: Session = Depends(get_db)) -> AskOut:
    """Отвечает на вопрос ведущего — с программой на руках или без неё.

    Ведущему нужен не только готовый блок, но и живой ответ в моменте: за
    неделю до праздника или прямо в зале с телефона. Если указан
    `program_id`, помощник видит бриф и все конкурсы и может править
    конкретный номер.

    Args:
        body: переписка и, возможно, идентификатор программы.
        sub: подписчик или None (вход по общему коду).
        db: сессия БД.

    Returns:
        Ответ помощника.

    Raises:
        HTTPException: 404 — программа чужая или не найдена; 503 — LLM
            недоступен.
    """
    program = brief = None
    if body.program_id:
        row = _свой_блок(db, body.program_id, sub)
        program, brief = row.program, row.brief
    потолок_llm(db, "contest_ask", sub)

    try:
        reply = await ask_node([m.model_dump() for m in body.messages],
                               router=default_router,
                               program=program, brief=brief)
    except LLMChainExhaustedError as e:
        logger.warning("советник: LLM недоступен: {}", e)
        raise HTTPException(status_code=503,
                            detail="LLM недоступен, попробуйте позже")
    return AskOut(reply=reply)


def _свой_блок(db: Session, program_id: str,
               sub: Subscriber | None) -> ContestProgramRow:
    """Находит блок и убеждается, что он принадлежит пришедшему.

    Чужую программу не отдаём: в брифе имена и факты о живых людях.
    Вошедший по общему коду (sub is None) видит только «бесхозные» блоки —
    те, что собраны тем же общим кодом.

    Args:
        db: сессия БД.
        program_id: идентификатор блока.
        sub: подписчик или None (вход по общему коду).

    Returns:
        Строку блока.

    Raises:
        HTTPException: 404 — блока нет, идентификатор битый или блок чужой.
    """
    try:
        pid = uuid.UUID(program_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Программа не найдена")

    row = db.get(ContestProgramRow, pid)
    if row is None or row.subscriber_id != (sub.id if sub else None):
        raise HTTPException(status_code=404, detail="Программа не найдена")
    return row


@router.get("/{program_id}", response_model=ProgramOut)
def get_program(program_id: str,
                sub: Subscriber | None = Depends(требуется_ведущий),
                db: Session = Depends(get_db)) -> ProgramOut:
    """Отдаёт ранее собранный блок конкурсов.

    Args:
        program_id: идентификатор блока.
        sub: подписчик или None (вход по общему коду).
        db: сессия БД.

    Returns:
        Блок программы.

    Raises:
        HTTPException: 404 — блока нет или он чужой.
    """
    row = _свой_блок(db, program_id, sub)
    return ProgramOut(program_id=str(row.id), program=row.program,
                      warnings=list(row.errors or []),
                      toasts=row.toasts,
                      toast_warnings=list(row.toast_errors or []))


@router.get("/{program_id}/pdf")
def get_program_pdf(program_id: str,
                    sub: Subscriber | None = Depends(требуется_ведущий),
                    db: Session = Depends(get_db)) -> Response:
    """Отдаёт печатный лист программы — ведущий ведёт праздник с бумаги.

    Телефон гаснет, руки заняты микрофоном, а в полумраке зала лист
    читается надёжнее. Поэтому PDF — не «экспорт ради экспорта», а
    основной рабочий носитель: один конкурс на страницу, подводка крупно,
    место под пометки от руки.

    Файл не хранится на диске: его скачивают один раз и печатают, а лишняя
    копия брифа с персональными данными означала бы лишний носитель, за
    которым нужно следить по сроку хранения.

    Args:
        program_id: идентификатор блока.
        sub: подписчик или None (вход по общему коду).
        db: сессия БД.

    Returns:
        PDF как вложение.

    Raises:
        HTTPException: 404 — блока нет, он чужой или программа не собралась;
            500 — сбой рендеринга (нет системных шрифтов/библиотек).
    """
    row = _свой_блок(db, program_id, sub)
    if not row.program:
        # Печатать нечего: блок не собрался. 404, а не пустой PDF —
        # пустой файл ведущий примет за поломку принтера.
        raise HTTPException(status_code=404,
                            detail="Программа не собралась — печатать нечего")
    try:
        pdf = render_program_pdf(row.program, warnings=list(row.errors or []),
                                 toasts=row.toasts)
    except Exception as e:  # noqa: BLE001 — WeasyPrint/шрифты/IO разные
        logger.exception("конкурсы: PDF не собрался для {}", row.id)
        raise HTTPException(status_code=500,
                            detail="Не удалось собрать PDF") from e

    имя = pdf_filename(row.program)
    return Response(
        content=pdf, media_type="application/pdf",
        headers={
            # filename* с UTF-8: имя русское, и без этой формы браузер
            # сохранит файл кракозябрами (RFC 6266).
            "Content-Disposition":
                "attachment; filename*=UTF-8''" + quote(имя),
        })


class ToastsIn(BaseModel):
    """Запрос блока поздравлений к уже собранному вечеру."""

    count: int = Field(default=8, ge=3, le=12)


class ToastsOut(BaseModel):
    """Блок поздравлений или пометки, почему он собрался не полностью."""

    toasts: dict | None
    warnings: list[str] = []


@router.post("/{program_id}/toasts", response_model=ToastsOut)
async def create_toasts(program_id: str, body: ToastsIn,
                        sub: Subscriber | None = Depends(требуется_ведущий),
                        db: Session = Depends(get_db)) -> ToastsOut:
    """Собирает блок поздравлений к тому же вечеру.

    Бриф берётся от программы конкурсов: это один праздник, и заполнять
    факты о героях второй раз ведущий не должен.

    Args:
        program_id: идентификатор программы вечера.
        body: сколько поздравлений просить.
        sub: подписчик или None (вход по общему коду).
        db: сессия БД.

    Returns:
        Блок поздравлений.

    Raises:
        HTTPException: 404 — программа чужая или не найдена; 429 —
            суточный потолок; 503 — LLM недоступен.
    """
    row = _свой_блок(db, program_id, sub)
    _check_rate(db)
    try:
        state = await build_toasts_node(row.brief or {},
                                        router=default_router,
                                        count=body.count)
    except LLMChainExhaustedError as e:
        logger.warning("поздравления: LLM недоступен: {}", e)
        raise HTTPException(status_code=503,
                            detail="LLM недоступен, попробуйте позже")

    row.toasts = state.get("block")
    row.toast_errors = state.get("errors") or []
    db.commit()
    logger.info("поздравления: блок для {} собран, попыток={}",
                row.id, state.get("attempts"))
    return ToastsOut(toasts=row.toasts, warnings=list(row.toast_errors or []))
