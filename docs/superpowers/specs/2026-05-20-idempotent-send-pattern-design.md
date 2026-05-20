# Idempotent Send Pattern для ad-hoc outreach

**Дата:** 2026-05-20
**Автор:** Михаил + Claude
**Связано с инцидентом:** [project_asoik_triple_send_incident_20260520](../../../.claude/projects/-Users-mihailgorbunov-Desktop-Project-AI-gigital-service/memory/project_asoik_triple_send_incident_20260520.md)

## Контекст

2026-05-20, при отправке pilot pitch на `prm@asoik.com` через ad-hoc Python-скрипт случился triple-send: 3 одинаковых письма ушли за 10 секунд. Причина: SQL-ошибка в SQLAlchemy `text()` после успешного UniSender API-вызова, плюс внешний `for i in 1 2 3; do ssh ... && break; done` retry-loop запускал скрипт повторно.

Перед batch-прогоном на 38 пермских лидов нужна защита от подобных инцидентов на уровне самого send-сервиса, а не на уровне дисциплины разработчика.

## Goal

Любая последовательность «отправить email через UniSender → обновить БД» становится идемпотентной по уникальному ключу `tx_id`. Повторный запуск send-скрипта с тем же `tx_id` НЕ приводит к дублирующей отправке — он распознаёт, что письмо уже было послано (`status='sent'`), и выходит без действия.

## Scope

**В scope:**
- Новая таблица `outreach_attempts` в Postgres + Alembic-миграция
- Новый helper-модуль `backend/services/outreach_sender.py` с функцией `safe_send_email(...)`
- Обновление ad-hoc-скриптов (типа `send_pilot_asoik.py`, будущих `send_batch_perm.py`) — все идут через `safe_send_email`
- Бакфилл записи в `outreach_attempts` для АСОИК с реальными 3 job_ids (чтобы система знала: работа по этому лиду закрыта)

**ВНЕ scope:**
- `backend/agents/briefer/runner._send_briefer_email` — оставляем как есть. Briefer вызывается из webhook-обработчика без внешней shell-обёртки, retry-loop там невозможен. Его собственный `briefer_email_log` достаточен. Если в будущем найдём дублирование — мигрируем.
- `backend/agents/outreach/*` — Outreach-узел графа сейчас не активен (outreach_channel='manual'). При активации интегрируем тогда.
- UniSender API idempotency-key — нативной поддержки в UniSender Go нет (проверено в docs); используем нашу таблицу как single source of truth.

## Архитектура

### Таблица `outreach_attempts`

Одна строка = одна **попытка** отправки. Запись создаётся ДО вызова UniSender API. Уникальность по `tx_id` гарантирует, что повторный запуск с тем же `tx_id` не создаст дубль и не вызовет API повторно.

```python
class OutreachAttempt(Base):
    __tablename__ = "outreach_attempts"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )

    # FK к лиду. Не CASCADE — даже если лид удалён,
    # история отправок остаётся для аудита.
    lead_inn: Mapped[str] = mapped_column(
        String(12),
        ForeignKey("leads.inn", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    # Уникальный ключ для одной "логической" попытки. Формат:
    # f"{lead_inn}:{template_version}:{batch_id}"
    # batch_id = "pilot" для одиночных, "perm-20260520" для батча.
    tx_id: Mapped[str] = mapped_column(
        String(128), unique=True, nullable=False, index=True
    )

    # Канал и шаблон — для аналитики и отладки
    channel: Mapped[str] = mapped_column(String(32), nullable=False)  # "email_unisender"
    template_version: Mapped[str] = mapped_column(String(16), nullable=False)  # "v9.4"

    # Статус машинного состояния
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    # Допустимые значения: 'pending' | 'sent' | 'failed' | 'permanent_failure'

    # job_id от UniSender (заполняется ПОСЛЕ успешного API-вызова)
    provider_job_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # Текст ошибки, если status='failed' или 'permanent_failure'
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Денормализация для аудита и Streamlit Inbox
    recipient_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    subject: Mapped[str | None] = mapped_column(String(512), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    sent_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    __table_args__ = (
        Index("ix_outreach_attempts_lead_status", "lead_inn", "status"),
    )
```

### State machine

```
        ┌──────────────────────────────────────┐
        ▼                                      │
   [не существует] ──new tx_id──► [pending] ──API success──► [sent]
                                     │
                                     ├──API 4xx──► [permanent_failure]
                                     │
                                     └──API 5xx/network──► [failed]
```

- `pending` — запись создана, API ещё не вызван (либо упал между шагами).
- `sent` — UniSender вернул `SendStatus.SENT`, `provider_job_id` заполнен.
- `failed` — UniSender вернул `RETRY` или сетевая ошибка. Можно повторить запуск (с тем же `tx_id` — он переведёт строку из failed обратно в pending → API).
- `permanent_failure` — UniSender вернул `PERMANENT_FAILURE` (4xx, invalid recipient). НЕ повторяем — лид должен быть откорректирован вручную.

### Алгоритм `safe_send_email(...)`

```python
async def safe_send_email(
    lead_inn: str,
    tx_id: str,
    subject: str,
    body: str,
    recipient_email: str,
    fio_director: str | None,
    template_version: str,
    db_session: AsyncSession,
) -> OutreachAttempt:
    """Идемпотентная отправка одного письма.

    Гарантии:
    - При двух одновременных вызовах с одинаковым tx_id ровно один из них
      доходит до UniSender API; второй получает Already in progress и
      возвращает существующую запись.
    - Если запись уже в status='sent' → возвращаем её, API НЕ вызываем.
    - Если запись в 'pending' и время старше 60 секунд — считаем что
      предыдущая попытка повисла (например процесс убит), переводим
      в 'failed' и продолжаем как новый attempt.
    """

    # Шаг 1: попытка вставить с status='pending'.
    # При коллизии по unique(tx_id) → IntegrityError → читаем существующую.
    new_attempt = OutreachAttempt(
        lead_inn=lead_inn,
        tx_id=tx_id,
        channel="email_unisender",
        template_version=template_version,
        status="pending",
        recipient_email=recipient_email,
        subject=subject,
    )
    try:
        async with db_session.begin():
            db_session.add(new_attempt)
        attempt = new_attempt
    except IntegrityError:
        # Уже существует — читаем
        attempt = await db_session.scalar(
            select(OutreachAttempt).where(OutreachAttempt.tx_id == tx_id)
        )
        if attempt.status == "sent":
            logger.info(f"safe_send_email: {tx_id} already sent (job_id={attempt.provider_job_id}), skipping")
            return attempt
        if attempt.status == "permanent_failure":
            logger.warning(f"safe_send_email: {tx_id} permanent_failure ({attempt.error}), skipping")
            return attempt
        if attempt.status == "pending":
            # Если прошло >60 сек — считаем оборванной попыткой
            age = (datetime.now(timezone.utc) - attempt.created_at).total_seconds()
            if age < 60:
                logger.warning(f"safe_send_email: {tx_id} in flight (age={age:.1f}s), skipping")
                return attempt
            # >60 сек — была оборвана, переводим в failed и продолжаем
            async with db_session.begin():
                attempt.status = "failed"
                attempt.error = "previous_attempt_timeout"
        # status == "failed" или только что переведено — продолжаем как новая попытка
        async with db_session.begin():
            attempt.status = "pending"
            attempt.error = None

    # Шаг 2: вызов UniSender API
    ch = EmailUnisenderChannel()
    result = await ch.send(
        ChannelRecipient(
            inn=lead_inn,
            name=...,  # из lead.name, передаётся аргументом
            email=recipient_email,
            fio_director=fio_director,
        ),
        subject=subject,
        body=body,
    )

    # Шаг 3: фиксируем результат
    async with db_session.begin():
        if result.status == SendStatus.SENT:
            attempt.status = "sent"
            attempt.provider_job_id = result.provider_message_id
            attempt.sent_at = func.now()
        elif result.status == SendStatus.PERMANENT_FAILURE:
            attempt.status = "permanent_failure"
            attempt.error = result.error
        else:  # RETRY
            attempt.status = "failed"
            attempt.error = result.error

    return attempt
```

### Контракт для вызывающего кода (ad-hoc скрипты)

```python
# Новый шаблон send-скрипта (вместо send_pilot_asoik.py):

import asyncio
from backend.services.outreach_sender import safe_send_email
from backend.db.session import get_session

async def main():
    INN = "5904370029"
    TEMPLATE_VERSION = "v9.4"
    BATCH_ID = "pilot"  # или "perm-20260520"
    tx_id = f"{INN}:{TEMPLATE_VERSION}:{BATCH_ID}"

    async with get_session() as db:
        # 1. Берём лид + pitch из pain_verdict
        lead = await db.get(Lead, INN)
        pv = (lead.enrichment or {}).get("pain_verdict") or {}
        subject = pv["pitch_subject"]
        body = pv["pitch_body"]

        # 2. Идемпотентная отправка
        attempt = await safe_send_email(
            lead_inn=INN,
            tx_id=tx_id,
            subject=subject,
            body=body,
            recipient_email=lead.email,
            fio_director=lead.fio_director,
            template_version=TEMPLATE_VERSION,
            db_session=db,
        )

        print(f"Status: {attempt.status}, job_id: {attempt.provider_job_id}")

        # 3. Если sent — обновляем lead (отдельной транзакцией, не в safe_send_email,
        #    чтобы оставить выбор вызывающему: одиночный pilot или batch)
        if attempt.status == "sent" and lead.stage != "sent":
            async with db.begin():
                lead.stage = "sent"
                lead.last_outreach_at = func.now()

asyncio.run(main())
```

### Бакфилл АСОИК

После выкатки миграции нужна разовая запись в `outreach_attempts` для уже-отправленного АСОИК — чтобы при ЛЮБОМ будущем запуске send-скрипта по 5904370029 он не отправил 4-е письмо.

```sql
INSERT INTO outreach_attempts (id, lead_inn, tx_id, channel, template_version, status,
                                provider_job_id, recipient_email, subject, created_at, sent_at)
VALUES
  (gen_random_uuid(), '5904370029', '5904370029:v9.4:pilot-asoik-original',
   'email_unisender', 'v9.4', 'sent', '1wPc6y-000mCR-CG1b',
   'prm@asoik.com', 'Михаил Геннадьевич, как оптимизировать учёт материалов?',
   '2026-05-20 08:17:04+00', '2026-05-20 08:17:04+00');
```

Один tx_id `5904370029:v9.4:pilot-asoik-original` фиксирует, что pilot уже отправлен. Если кто-то запустит скрипт с этим же tx_id — получит `status='sent'` и выйдет.

Дополнительные 2 копии (job_ids `1wPc72`, `1wPc77`) не нужны как отдельные записи — это часть инцидента, зафиксирована в `leads.enrichment.incidents`.

## Тестирование (минимальный набор)

Тестов в проекте сейчас нет (CLAUDE.md §4 «Goal-driven execution»). Минимальный smoke-test после деплоя:

1. **Запустить новый send-скрипт для АСОИК дважды подряд** → второй запуск должен вернуть `status='sent'` без вызова UniSender.
2. **Запустить с новым tx_id (например `5904370029:v9.4:test-rerun`) на ящик `m.gorbunov@aidigitalservice.ru`** → должен отправиться один раз, в БД 1 строка `status='sent'`.

## Trade-offs и решения

| Trade-off | Решение | Обоснование |
|---|---|---|
| Сделать таблицу universal для всех каналов, или только email? | Universal (`channel` колонка) | Не больше кода, готовы к TenChat / WhatsApp в будущем. YAGNI не нарушаем. |
| Хранить body в БД? | Нет, только subject | Body большой, дублируется с `pain_verdict.pitch_body`. Если нужен — берём из лида. Subject полезен для Streamlit Inbox. |
| Locking через row-level lock vs unique tx_id? | Только unique tx_id | Простота. Race condition при двух процессах решается IntegrityError. SELECT FOR UPDATE усложнил бы код без выигрыша. |
| Что делать если lead удалён (FK SET NULL)? | Запись остаётся, lead_inn=NULL | История отправок для аудита важнее ссылочной целостности. Аналитика «куда мы слали» работает по recipient_email/created_at. |
| 60-секундный лимит на pending — почему 60? | Compromise | Меньше — могут отвергать легитимные ре-tries после network timeout. Больше — окно для дублей увеличивается. 60s покрывает реальный UniSender HTTP timeout (15s) + запас. |

## Что НЕ будем делать

- НЕ переписываем `briefer/runner._send_briefer_email` (не в scope, нет инцидента, риски рефакторинга)
- НЕ создаём admin UI для outreach_attempts в Streamlit (можно SELECT'ом из psql если нужно)
- НЕ добавляем поле idempotency_key в UniSender API-вызов (UniSender Go не поддерживает; наша таблица — single source of truth)
- НЕ оборачиваем send в graph-узел LangGraph (это для будущей активации Outreach-узла)

## Definition of Done

- [x] Spec написана и закоммичена
- [ ] Alembic-миграция `20260520_xxxx_outreach_attempts.py` создана
- [ ] `backend/db/models.py` — добавлена модель `OutreachAttempt`
- [ ] `backend/services/__init__.py` + `backend/services/outreach_sender.py` — создан helper с `safe_send_email`
- [ ] Бакфилл-миграция для АСОИК выполнена (один tx_id `5904370029:v9.4:pilot-asoik-original`)
- [ ] Smoke-test: повторный запуск send-скрипта для АСОИК возвращает `status='sent'` без вызова UniSender
- [ ] Documentation: short note в `docs/sprint9_outreach_safety.md` для будущих send-скриптов

## Связанные документы

- `.claude/projects/-Users-mihailgorbunov-Desktop-Project-AI-gigital-service/memory/feedback_idempotent_send_pattern.md` — общее правило-урок
- `.claude/projects/-Users-mihailgorbunov-Desktop-Project-AI-gigital-service/memory/project_asoik_triple_send_incident_20260520.md` — детали инцидента
