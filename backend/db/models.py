"""
ORM-модели.

Главная таблица Спринта 1 — `leads`. Hunter сохраняет сюда результаты
прогона DaData → ICP-фильтр → scorer.

Архитектурный принцип: в БД храним сырые признаки в `features` (JSONB),
score не материализуется (вычисляется на лету через scorer.compute_score).
В колонке `weights_version` сохраняется версия конфига скоринга при
сборе — чтобы при изменении весов было видно, что менялось.
"""
from __future__ import annotations

import uuid
from datetime import datetime, date
from enum import Enum
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Enum as SAEnum,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON as SAJson,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import INET, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, validates

from backend.db.session import Base


class LeadStage(str, Enum):
    """Стадия лида в воронке. Расширяется в Спринтах 2-5.

    Наследование `(str, Enum)` — совместимый с Python 3.10 идиом
    для строковых enum-ов (StrEnum появился в 3.11).
    """
    DISCOVERED = "discovered"          # Найден Hunter, прошёл ICP-фильтр
    DROPPED = "dropped"                # Sprint 15: контакт не найден — лид не сохраняем в воронку
    REJECTED_BY_ICP = "rejected_by_icp"  # Не прошёл ICP-фильтр (логируем для аналитики)
    LOW_CONTACT_QUALITY = "low_contact_quality"  # Naiden, no email musornyy (info@) - karantin
    PHONE_ONLY = "phone_only"          # Apify: email net, no est' telefon — rabotaem zvonkom
    REALITY_CHECK_FAILED = "reality_check_failed"  # Sprint 15: сайт не соответствует нише пресета — карантин
    ENRICHED = "enriched"              # Researcher собрал digital-следы
    QUALIFIED = "qualified"            # Pain-Mapper подтвердил пакет
    PITCHED = "pitched"                # Pitch-Composer написал draft
    APPROVED = "approved"              # Человек одобрил отправку
    SENT = "sent"                      # Outreach отправлен
    REPLIED_WARM = "replied_warm"      # Ответил «интересно»
    REPLIED_HOT = "replied_hot"        # Запросил расчёт окупаемости
    DEMO_VIEWED = "demo_viewed"        # Прошёл ROI-калькулятор
    MEETING_REQUESTED = "meeting_requested"  # Хочет встречу
    PENDING_REVIEW = "pending_review"  # Replies-агент не уверен (confidence<0.8) — человек подтверждает
    BRIEFED = "briefed"                # Прошёл Tilda-аудит, score ≥ порога → горячий лид, готов к КП
    UNDER_QUALIFIED = "under_qualified"  # Прошёл аудит, но score ниже порога → вежливый отказ + чек-лист
    SOW_GENERATED = "sow_generated"    # Sprint 6: SoW-Architect собрал ТЗ, ждёт human approve в Inbox
    WON = "won"                        # Закрыта сделка
    LOST = "lost"                      # Отказ
    UNSUBSCRIBED = "unsubscribed"      # 152-ФЗ: opt-out


class Lead(Base):
    """Один лид в воронке.

    Уникален по ИНН. При повторном обнаружении той же компании
    Hunter обновляет существующую запись, не создаёт новую.
    """
    __tablename__ = "leads"

    inn: Mapped[str] = mapped_column(String(12), primary_key=True)

    # --- Идентификация ---
    name: Mapped[str] = mapped_column(String(512), nullable=False)
    name_full: Mapped[str | None] = mapped_column(String(1024))
    ogrn: Mapped[str | None] = mapped_column(String(15))
    kpp: Mapped[str | None] = mapped_column(String(9))
    opf_short: Mapped[str | None] = mapped_column(String(32))  # ООО, ИП, АО

    # --- ОКВЭД ---
    okved_main: Mapped[str | None] = mapped_column(String(16), index=True)
    okveds_extra: Mapped[list[str] | None] = mapped_column(JSONB)

    # --- Финансы и штат (могут отсутствовать на бесплатном тарифе DaData) ---
    revenue_rub: Mapped[int | None] = mapped_column(BigInteger)
    employees: Mapped[int | None] = mapped_column(Integer)

    # --- Адрес и контакты ---
    region_kladr: Mapped[str | None] = mapped_column(String(13), index=True)
    region_name: Mapped[str | None] = mapped_column(String(255))
    city: Mapped[str | None] = mapped_column(String(255))
    address: Mapped[str | None] = mapped_column(Text)
    phone: Mapped[str | None] = mapped_column(String(64))
    email: Mapped[str | None] = mapped_column(String(255))
    website: Mapped[str | None] = mapped_column(String(512))

    # --- Регистрация и статус ---
    state_status: Mapped[str | None] = mapped_column(String(32))  # ACTIVE, LIQUIDATING, ...
    registration_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # --- Руководитель ---
    # ФИО в Title Case ("Иванов Иван Иванович"). Источник: DaData
    # data.management.name (юрлица) или data.fio (ИП). Парсинг
    # «Имя Отчество» для приветствия — на стороне Pain-Mapper.
    fio_director: Mapped[str | None] = mapped_column(String(255))

    # --- Скоринг ---
    # features — словарь {signal_key: bool}, см. scoring_config.SIGNALS_V1
    features: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    weights_version: Mapped[str] = mapped_column(String(16), nullable=False, default="v1")

    # enrichment — сырые digital-следы Researcher и кэш Pain-Mapper.
    # Имя НЕ `metadata` — оно зарезервировано в SQLAlchemy под `Base.metadata`.
    # Структура (ключи появляются по мере обогащения):
    #   {
    #     "http_probe": {...},     # ответ HTTP-пробы + найденные виджеты/формы
    #     "yandex_maps": {...},    # рубрики, телефоны, рейтинг
    #     "hh_ru": {...},          # активные вакансии «менеджер по продажам»
    #     "tenchat": {...},        # активность за 30 дней
    #     "pain_verdict": {        # кэш Pain-Mapper, см. researcher/runner.py
    #         "score", "pain", "pitch_template",
    #         "verdict_at", "digital_fingerprint_hash"
    #     }
    #   }
    enrichment: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)

    # --- Воронка ---
    # values_callable: SQLAlchemy по умолчанию шлёт LeadStage.DISCOVERED.name
    # ('DISCOVERED'), а в БД enum описан в lowercase ('discovered'). Заставляем
    # использовать `.value`, чтобы Python и Postgres говорили на одном языке.
    stage: Mapped[LeadStage] = mapped_column(
        SAEnum(
            LeadStage,
            name="lead_stage",
            values_callable=lambda enum_cls: [e.value for e in enum_cls],
        ),
        nullable=False,
        default=LeadStage.DISCOVERED,
        index=True,
    )

    # Реселлерская модель: для 73.11 ставим True (см. ICP §11)
    is_potential_reseller: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    # --- Source attribution ---
    # 'hunter:dadata' / 'akar' / 'permtpp' / 'manual'
    source: Mapped[str] = mapped_column(
        String(32), nullable=False, server_default="manual"
    )
    # FK на hunter_jobs.id; SET NULL при удалении job.
    source_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("hunter_jobs.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    # --- Outreach-таймстемп ---
    # Заполняется Outreach-узлом при УСПЕШНОЙ отправке. Не путать с
    # `enrichment.outreach_log[*].sent_at` — там история всех событий, тут
    # денормализованный «последний успех» для быстрых запросов в Inbox.
    last_outreach_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )

    # --- Аудит ---
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    __table_args__ = (
        Index("ix_leads_stage_okved", "stage", "okved_main"),
    )

    def __repr__(self) -> str:
        return f"<Lead {self.inn} {self.name!r} stage={self.stage.value}>"


class OutreachAttempt(Base):
    """Одна попытка outreach-отправки. Idempotency-сторож по tx_id.

    Используется ad-hoc send-скриптами через
    `backend.services.outreach_sender.safe_send_email`. Запись со
    `status='pending'` создаётся ДО вызова UniSender API; повторный
    запуск скрипта с тем же `tx_id` сразу видит `status='sent'` и
    выходит без API-вызова.

    `tx_id` — единственный ключ идемпотентности. Рекомендуемый формат:
    `f"{lead_inn}:{template_version}:{batch_id}"`, например
    `5904370029:v9.4:pilot-asoik-original`. Но safe_send_email
    принимает любую уникальную строку.

    История отправок остаётся даже если лид удалён (FK SET NULL),
    потому что аналитика «куда мы слали» важнее ссылочной целостности.
    """
    __tablename__ = "outreach_attempts"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.gen_random_uuid(),
    )
    lead_inn: Mapped[str | None] = mapped_column(
        String(12),
        ForeignKey("leads.inn", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    tx_id: Mapped[str] = mapped_column(
        String(128), unique=True, nullable=False
    )
    channel: Mapped[str] = mapped_column(String(32), nullable=False)
    template_version: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    provider_job_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    recipient_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    subject: Mapped[str | None] = mapped_column(String(512), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    sent_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    is_reengagement: Mapped[bool] = mapped_column(
        Boolean,
        server_default=text("false"),
        nullable=False,
    )

    __table_args__ = (
        Index("ix_outreach_attempts_lead_status", "lead_inn", "status"),
        Index(
            "ix_outreach_attempts_lead_reengagement",
            "lead_inn",
            "is_reengagement",
            postgresql_where=text("is_reengagement = true"),
        ),
    )


class SowDraft(Base):
    """Версия технического ТЗ (Scope of Work) под конкретного лида.

    Sprint 6. Все версии хранятся, не перезаписываются — оператор в
    Inbox должен видеть «Историю версий». Уникальность по
    (lead_inn, version_number); runner ставит max+1 при сохранении.

    `draft_json` — сериализованный Pydantic-объект
    backend.agents.sow_architect.schema.SowDraft.

    `source` хранит происхождение версии: `llm` (Claude сгенерил),
    `human_edit` (точечная правка через json_override без LLM),
    `regenerated` (повторный LLM-прогон).

    Имя `SowDraft` совпадает с Pydantic-моделью — это сознательно,
    они описывают одно и то же. Импорт без коллизий — Pydantic-модель
    лежит в `backend.agents.sow_architect.schema`, ORM-модель здесь.
    """
    __tablename__ = "sow_drafts"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)

    lead_inn: Mapped[str] = mapped_column(
        String(12),
        ForeignKey("leads.inn", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)

    # llm / human_edit / regenerated. Не делаем второй enum в БД —
    # значений мало, варьируются редко, StrEnum в Pydantic-схеме
    # достаточно.
    source: Mapped[str] = mapped_column(String(16), nullable=False)

    draft_json: Mapped[dict] = mapped_column(JSONB, nullable=False)

    # Версия SOW_VERSION (prompts.py) на момент генерации. Дублируется
    # из draft_json.meta.prompt_version для быстрых SQL-запросов:
    # «найти все SoW, сгенерированные старым промптом v1». Без этой
    # колонки пришлось бы фильтровать через draft_json->>... — медленнее
    # и требует JSONB-индекса. Для human_edit-версий — `null` или
    # значение из base-версии (runner копирует при edit_draft).
    prompt_version: Mapped[str | None] = mapped_column(String(16), nullable=True)

    pdf_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    llm_model_used: Mapped[str | None] = mapped_column(String(128), nullable=True)

    computed_confidence_score: Mapped[float] = mapped_column(
        Float, nullable=False, server_default="0.0",
    )
    requires_human_review: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="true",
    )

    approved_by_human: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false",
    )
    approved_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True,
    )

    last_error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False,
    )

    __table_args__ = (
        UniqueConstraint("lead_inn", "version_number", name="uq_sow_drafts_lead_version"),
        # Inbox-очередь: «требующие ревью, не одобренные, по дате».
        Index(
            "ix_sow_drafts_review_queue",
            "requires_human_review", "approved_by_human", "created_at",
        ),
    )

    def __repr__(self) -> str:
        return (
            f"<SowDraft inn={self.lead_inn} v{self.version_number} "
            f"source={self.source} approved={self.approved_by_human}>"
        )


class NicheRoutingDecision(Base):
    """Журнал решений niche-routing'а — для дообучения правил.

    Sprint 10. Каждый вызов `okved_to_package(okved, name, inn=…)` пишет
    сюда строку: какой ОКВЭД пришёл, какое имя, какой пакет выбрали и
    через какую ветку (EXACT / CLASS / KEYWORD / FALLBACK).

    `routing_path` — один из:
        `exact_70_22_legal`, `exact_70_22_holding`,
        `exact_69_10_legal`, `exact_69_20_accountant`,
        `class`, `keyword`, `fallback`.

    `keyword_matched` — какое слово в name сработало на шаге KEYWORD.
    Для остальных шагов — None.

    Запись best-effort: ошибка SQL не валит Pain-Mapper, логируется
    через `logger.error`. См. `backend.services.niche_router`.
    """

    __tablename__ = "niche_routing_decisions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    inn: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    okved_main: Mapped[str | None] = mapped_column(String(20), nullable=True)
    company_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    chosen_package: Mapped[str] = mapped_column(String(50), nullable=False)
    routing_path: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    keyword_matched: Mapped[str | None] = mapped_column(String(50), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
        index=True,
    )

    def __repr__(self) -> str:
        return (
            f"<NicheRoutingDecision inn={self.inn} package={self.chosen_package!r} "
            f"path={self.routing_path!r}>"
        )


class ShortLink(Base):
    """Короткая ссылка на подписанный Tilda-URL (Sprint 11).

    Длинный URL вида
      https://start-nascent-ram.tilda.ws?utm_inn=...&exp=...&sig=...
    воспринимается в холодном письме как трекерная ссылка и снижает
    click-rate. Заменяем на /r/{slug}, который делает 302 редирект на
    оригинал. HMAC-подпись Tilda-URL остаётся в `target_url` — webhook
    /webhooks/audit-tilda продолжает работать без изменений.

    Слаг — 8-символьный base62 (без 0/O/l/I, первый — буква). См.
    `backend.services.link_shortener.generate_slug`.
    """

    __tablename__ = "short_links"

    slug: Mapped[str] = mapped_column(String(16), primary_key=True)
    inn: Mapped[str] = mapped_column(String(12), nullable=False, index=True)
    target_url: Mapped[str] = mapped_column(Text, nullable=False)
    pain_mapper_version: Mapped[str | None] = mapped_column(String(16), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
        index=True,
    )

    def __repr__(self) -> str:
        return f"<ShortLink slug={self.slug!r} inn={self.inn}>"


class LinkClick(Base):
    """Один клик по короткой ссылке (Sprint 11).

    Записывается в `redirect_short_link` endpoint'е, ЕСЛИ user-agent не
    выглядит как email-preview бот (Outlook SafeLinks, YandexBot,
    WhatsApp/Telegram link preview и т.п.). Это даёт чистую воронку:
    sent → human-clicked → audit_started → briefed.

    `slug` денормализован вместо FK на short_links, потому что
    short_link никогда не удаляется. `inn` тоже денормализован для
    быстрых join'ов с `leads` без второго JOIN'а через short_links.
    """

    __tablename__ = "link_clicks"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.gen_random_uuid(),
    )
    slug: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    inn: Mapped[str] = mapped_column(String(12), nullable=False, index=True)
    ip: Mapped[str | None] = mapped_column(INET, nullable=True)
    user_agent: Mapped[str | None] = mapped_column(Text, nullable=True)
    clicked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
        index=True,
    )

    def __repr__(self) -> str:
        return f"<LinkClick slug={self.slug!r} inn={self.inn} at={self.clicked_at}>"


class EmailEvent(Base):
    """Событие UniSender Go (delivered/opened/clicked/bounced/...).

    Sprint 12. Источник — webhook POST /webhooks/unisender-event.
    Идемпотентность — через event_id (PK), на конфликтах
    INSERT ... ON CONFLICT DO NOTHING.

    На bounce/spam_complaint webhook может поменять lead.stage → LOST,
    но ТОЛЬКО для лидов в ранних стадиях (sent/discovered/pitched).
    Re-engagement Agent читает email_events чтобы:
      1) фильтровать "мёртвые" адреса (hard_bounced/spam_complaint/
         unsubscribed) — таких НЕ дожимаем;
      2) для телеметрии заносить trigger_event в reengagement_log.
    """
    __tablename__ = "email_events"

    event_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    inn: Mapped[str] = mapped_column(
        String(12),
        ForeignKey("leads.inn", ondelete="CASCADE"),
        nullable=False,
    )
    provider_message_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    event_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    payload: Mapped[dict[str, Any]] = mapped_column(
        SAJson().with_variant(JSONB, "postgresql"),
        server_default=text("'{}'::jsonb"),
        nullable=False,
    )

    __table_args__ = (
        CheckConstraint(
            "event_type IN ("
            "'delivered','opened','clicked','bounced',"
            "'unsubscribed','spam_complaint','soft_bounced','hard_bounced'"
            ")",
            name="email_events_event_type_check",
        ),
        Index("ix_email_events_inn_event_at", "inn", text("event_at DESC")),
        Index("ix_email_events_type_at", "event_type", text("event_at DESC")),
    )

    def __repr__(self) -> str:
        return f"<EmailEvent event_id={self.event_id!r} inn={self.inn} type={self.event_type!r}>"


class HunterJob(Base):
    """Один запуск Hunter — параметры, статистика, heartbeat.

    Лиды, найденные в этом запуске, ссылаются через
    `leads.source_run_id`. При удалении job — `source_run_id` SET NULL,
    сами лиды остаются.

    `last_seen_at` обновляется на каждом flush прогресса
    (см. `backend.agents.hunter.jobs.make_flush_callback`). Используется
    sanation на старте FastAPI: если `running` job не дёргался
    более 2 минут — он считается мёртвым.
    """
    __tablename__ = "hunter_jobs"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    # 'running' / 'done' / 'failed'

    params: Mapped[dict] = mapped_column(JSONB, nullable=False)
    # {okveds:[...], region_kladr:"...", count_per_okved:int, enrich:bool}

    stats: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    # {fetched, accepted, rejected_by_icp, errors, enriched,
    #  already_contacted_skipped, rejection_reasons:{bucket:count}}

    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    error_msg: Mapped[str | None] = mapped_column(String(512), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "status IN ('running','done','failed')",
            name="hunter_jobs_status_check",
        ),
    )

    def __repr__(self) -> str:
        return f"<HunterJob {self.id} status={self.status}>"


class ProduceJob(Base):
    """Один запуск produce контент-фабрики — статус, статистика, heartbeat.

    Зеркалит HunterJob. `last_seen_at` обновляется работником в узловых
    точках; sanation на старте FastAPI закрывает зависшие running-job'ы.
    """

    __tablename__ = "produce_jobs"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    # 'running' / 'awaiting' / 'done' / 'done_partial' / 'failed'
    # awaiting — раскадровка готова, дальше платно: ждём человека
    script_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("content_scripts.id", ondelete="SET NULL"),
        nullable=True,
    )
    stats: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    # {scenes_total, scenes_ok, scenes_failed:[idx], storyboard_id}
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    error_msg: Mapped[str | None] = mapped_column(String(512), nullable=True)
    final_video_path: Mapped[str | None] = mapped_column(String(512), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "status IN ('running', 'awaiting', 'done', 'done_partial', 'failed')",
            name="ck_produce_jobs_status",
        ),
    )


class Region(Base):
    """Справочник субъектов РФ для dropdown в Hunter UI."""
    __tablename__ = "regions"

    kladr_id: Mapped[str] = mapped_column(String(13), primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    federal_district: Mapped[str | None] = mapped_column(String(64))


class InboundStatus(str, Enum):
    """Статусы холодной заявки до квалификации в leads."""

    NEW = "new"
    QUALIFIED = "qualified"
    SPAM = "spam"


class InboundLead(Base):
    """Холодная заявка с сайта-витрины (ветка B — без ИНН).

    Живёт отдельно от leads: inn там PRIMARY KEY, у холодного лида ИНН нет.
    После квалификации (узнали ИНН) переносится в leads, status=qualified.
    """

    __tablename__ = "inbound_leads"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    email: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    phone: Mapped[str | None] = mapped_column(String(64))
    name: Mapped[str | None] = mapped_column(String(512))
    niche_type: Mapped[str | None] = mapped_column(String(32))
    roi_answers: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    computed_roi_rub: Mapped[int | None] = mapped_column(BigInteger)
    utm: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    status: Mapped[InboundStatus] = mapped_column(
        SAEnum(
            InboundStatus,
            name="inbound_status",
            values_callable=lambda enum_cls: [e.value for e in enum_cls],
        ),
        nullable=False,
        default=InboundStatus.NEW,
        index=True,
    )
    qualified_lead_inn: Mapped[str | None] = mapped_column(String(12), index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_activity_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    def __repr__(self) -> str:  # pragma: no cover
        return f"<InboundLead {self.id} {self.email!r} status={self.status.value}>"


class ProspectStatus(str, Enum):
    """Стадия разбора заказчика (скилл /b2b-kp → Inbox → письмо)."""

    QUEUED = "queued"          # найден Hunter'ом на картах, ждёт разбора скиллом
    RESEARCHED = "researched"  # разбор готов, ждёт выбора зацепок Михаилом
    CHOSEN = "chosen"          # зацепки и заход выбраны — писать письмо и КП
    DRAFTED = "drafted"        # письмо и КП готовы, ждут «Отправить»
    APPROVED = "approved"      # отправка одобрена
    SENT = "sent"
    REPLIED = "replied"
    SKIPPED = "skipped"        # «не писать»


class Prospect(Base):
    """Разбор заказчика, найденного в 2ГИС/Яндексе или на сайте.

    Живёт отдельно от leads: там ключ — ИНН, а в карточках 2ГИС ИНН нет.
    Ключ — источник + id карточки; повторный разбор обновляет строку.
    Схема: docs/superpowers/specs/2026-10-30-prospects-inbox-design.md.
    """

    __tablename__ = "prospects"
    __table_args__ = (UniqueConstraint("source", "source_id", name="uq_prospects_source"),)

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    source_id: Mapped[str] = mapped_column(String(128), nullable=False)
    name: Mapped[str] = mapped_column(String(512), nullable=False)
    city: Mapped[str | None] = mapped_column(String(255))
    website: Mapped[str | None] = mapped_column(String(512))
    email: Mapped[str | None] = mapped_column(String(255))
    phone: Mapped[str | None] = mapped_column(String(64))
    inn: Mapped[str | None] = mapped_column(String(12))
    status: Mapped[ProspectStatus] = mapped_column(
        SAEnum(
            ProspectStatus,
            name="prospect_status",
            values_callable=lambda enum_cls: [e.value for e in enum_cls],
        ),
        nullable=False,
        default=ProspectStatus.RESEARCHED,
        index=True,
    )
    summary: Mapped[str | None] = mapped_column(Text)
    razbor: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    razbor_md: Mapped[str | None] = mapped_column(Text)
    choice: Mapped[dict | None] = mapped_column(JSONB)
    letters: Mapped[dict | None] = mapped_column(JSONB)
    # Метка письма в ссылках /t/o/<token>.gif и /t/c/<token>/<n> (трекинг, 05.11).
    track_token: Mapped[str | None] = mapped_column(String(32), unique=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Prospect {self.source}:{self.source_id} {self.name!r} {self.status.value}>"


class ProspectEvent(Base):
    """Что стало с письмом по разбору: sent, opened, clicked, replied, bounced.

    opened — по картинке 1×1, примерно: почтовики грузят картинки сами или не грузят вовсе.
    """

    __tablename__ = "prospect_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    prospect_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("prospects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    detail: Mapped[dict | None] = mapped_column(JSONB)


class AssistantJob(Base):
    """Один запуск исполнителя очереди (скилл /b2b-kp без интерфейса на VPS).

    kind: research — разбор карточки из очереди Hunter; letters — письмо и КП по выбору
    Михаила; niches — анализ ниш по команде Михаила (16.11: без карточки, args — города и
    фокус, result — список ниш). status: (queued →) running → done | failed. Строка нужна и как журнал (цена, токены,
    хвост вывода), и как замок: пока есть running, вторую задачу исполнитель не берёт.
    Спека: docs/superpowers/specs/2026-11-13-assistant-design.md, §3–§3а.
    """

    __tablename__ = "assistant_jobs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    prospect_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("prospects.id", ondelete="CASCADE"), nullable=True, index=True
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="running", index=True)
    args: Mapped[dict | None] = mapped_column(JSONB)
    result: Mapped[dict | None] = mapped_column(JSONB)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False,
                                                 server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)
    cost_usd: Mapped[float | None] = mapped_column(Float)
    usage: Mapped[dict | None] = mapped_column(JSONB)
    log: Mapped[str | None] = mapped_column(Text)


class AssistantTask(Base):
    """Команда Михаила ассистенту (голос или текст в админ-чате бота), этап 2.

    status: new → clarifying | waiting_approval → running → done | failed | cancelled.
    plan — шаги с ценой. «Утверждаю» засчитывается только кнопкой под сообщением плана или
    ответом (reply) на него — сообщение несёт метку «задача <8 знаков id>». Спека 2026-11-13 §3, §5.
    """

    __tablename__ = "assistant_tasks"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False,
                                                 server_default=func.now())
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    raw_text: Mapped[str] = mapped_column(Text, nullable=False)
    intent: Mapped[str | None] = mapped_column(String(32))
    params: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    plan: Mapped[list | None] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="new", index=True)
    reply: Mapped[str | None] = mapped_column(Text)
    cost_usd: Mapped[float | None] = mapped_column(Float)


class IgPost(Base):
    """Пост Instagram на публикацию по кнопке Михаила (спека 2026-11-18).

    status: draft → approved (кнопка «Опубликовать») → publishing → published | failed; cancelled.
    media — слайды по порядку [{url, type: video|image}] — публичные ссылки, Instagram скачивает сам.
    steps — журнал вызовов Graph API (вход → вызов → результат), принцип обсервации.
    """

    __tablename__ = "ig_posts"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False,
                                                 server_default=func.now())
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    caption: Mapped[str] = mapped_column(Text, nullable=False, default="")
    media: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    cover_url: Mapped[str | None] = mapped_column(Text)
    collaborators: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft", index=True)
    ig_media_id: Mapped[str | None] = mapped_column(String(64))
    permalink: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    steps: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class IgDmThread(Base):
    """Переписка в директе Instagram (спека 2026-11-19): этап воронки и ТЗ по боли клиента.

    stage: new → greeted (приветствие на «АССИСТЕНТ») → answered (ТЗ готово) → call_booked.
    last_seen_id — последнее обработанное сообщение (новые считаются после него).
    """

    __tablename__ = "ig_dm_threads"

    conversation_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    igsid: Mapped[str] = mapped_column(String(64), nullable=False)
    username: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    stage: Mapped[str] = mapped_column(String(16), nullable=False, default="new")
    we_wrote: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    greeted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_seen_id: Mapped[str | None] = mapped_column(String(255))
    tz: Mapped[dict | None] = mapped_column(JSONB)
    call_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    call_reminded: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # КП по ТЗ после созвона (спека 2026-11-19-instagram-kp-design.md): поля шаблона, правки
    # Михаила, токен публичной ссылки api…/kp/<токен>.
    kp_token: Mapped[str | None] = mapped_column(String(32), unique=True)
    kp: Mapped[dict | None] = mapped_column(JSONB)
    kp_notes: Mapped[str | None] = mapped_column(Text)
    kp_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False,
                                                 server_default=func.now())


class IgDmDraft(Base):
    """Черновик ответа в директ на кнопку Михаила (спека 2026-11-19).

    status: draft → approved (кнопка «Отправить») → sending → sent | failed;
    skipped (Михаил ответил сам / «Пропустить»), superseded (клиент дописал), expired (окно 24 ч).
    last_in_id unique — один черновик на одно сообщение клиента. steps — вход → модель → проверка → вызов.
    """

    __tablename__ = "ig_dm_drafts"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False,
                                                 server_default=func.now())
    conversation_id: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    last_in_id: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    last_in_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    incoming: Mapped[str] = mapped_column(Text, nullable=False, default="")
    draft: Mapped[str] = mapped_column(Text, nullable=False, default="")
    check: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft", index=True)
    edited: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    error: Mapped[str | None] = mapped_column(Text)
    steps: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ig_message_id: Mapped[str | None] = mapped_column(String(255))


class TgTopic(Base):
    """Тема группы-форума бота Михаила: ключ (exchange/cold/instagram/assistant) → message_thread_id."""

    __tablename__ = "tg_topics"

    chat_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    key: Mapped[str] = mapped_column(String(16), primary_key=True)
    thread_id: Mapped[int] = mapped_column(BigInteger, nullable=False)


class IgDmCursor(Base):
    """Отметка опроса директа: переписки, обновлённые позже, — новые. Одна строка (id=1)."""

    __tablename__ = "ig_dm_cursor"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    since: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class AssistantStep(Base):
    """Шаг графа ассистента: Input → Reasoning → Tool Call → Output (принцип обсервации)."""

    __tablename__ = "assistant_steps"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    task_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("assistant_tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    n: Mapped[int] = mapped_column(Integer, nullable=False)
    node: Mapped[str] = mapped_column(String(32), nullable=False)
    input: Mapped[dict | None] = mapped_column(JSONB)
    reasoning: Mapped[str | None] = mapped_column(Text)
    tool_call: Mapped[dict | None] = mapped_column(JSONB)
    output: Mapped[dict | None] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(Text)
    ms: Mapped[int | None] = mapped_column(Integer)
    cost_usd: Mapped[float | None] = mapped_column(Float)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class AssistantSetting(Base):
    """Настройка ассистента «ключ → значение» (этап 4): пока только `voice_replies` — {"on": bool}.

    Меняется командой Михаила боту («отвечай голосом / текстом»), поэтому в БД, а не в .env.
    """

    __tablename__ = "assistant_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False,
                                                 server_default=func.now(), onupdate=func.now())


class ExchangeOrder(Base):
    """Заказ с биржи (FL.ru, Kwork), подошедший под наши фильтры — этап 3 ассистента.

    Перенос `~/fl-watch` (16.11): заказы приходят Михаилу ботом Студии с оценкой Haiku
    «брать / пропустить»; черновик отклика — по его кнопке. На биржу ничего не отправляется.
    """

    __tablename__ = "exchange_orders"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)   # номер FL или «kw<номер>»
    platform: Mapped[str] = mapped_column(String(16), nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    link: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    category: Mapped[str | None] = mapped_column(String(200))
    label: Mapped[str | None] = mapped_column(String(32))     # Вакансия / Конкурс / Kwork
    budget: Mapped[str | None] = mapped_column(String(80))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    notified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    verdict: Mapped[str | None] = mapped_column(String(8))   # take | skip
    verdict_reason: Mapped[str | None] = mapped_column(Text)
    draft: Mapped[str | None] = mapped_column(Text)
    hints: Mapped[str | None] = mapped_column(Text)
    draft_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ChatSession(Base):
    """Сессия диалога с AI-Консультантом."""

    __tablename__ = "chat_sessions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[str] = mapped_column(String(64), nullable=False, default="ai_digital_service")
    lead_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("inbound_leads.id"), nullable=True, index=True
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
    message_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ChatMessage(Base):
    """Одно сообщение в диалоге (user/assistant)."""

    __tablename__ = "chat_messages"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("chat_sessions.id"), nullable=False, index=True
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    intent: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ContentDraft(Base):
    """Черновик Instagram-контента на ручное ревью (human-in-the-loop)."""

    __tablename__ = "content_drafts"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.gen_random_uuid(),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)
    rubric: Mapped[str] = mapped_column(String(64), nullable=False)
    niche: Mapped[str] = mapped_column(String(64), nullable=False)
    post_text: Mapped[str] = mapped_column(Text, nullable=False)
    image_path: Mapped[str | None] = mapped_column(Text)
    video_path: Mapped[str | None] = mapped_column(Text)
    video_status: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="review")
    errors: Mapped[list | None] = mapped_column(JSONB)
    kie_task_ids: Mapped[dict | None] = mapped_column(JSONB)


class ContentHero(Base):
    """Сквозной герой ниши — переиспользуется во всех роликах ниши."""

    __tablename__ = "content_heroes"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True,
        default=uuid.uuid4, server_default=func.gen_random_uuid())
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)
    niche: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    appearance: Mapped[str] = mapped_column(Text, nullable=False)
    voice_desc: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[str] = mapped_column(String(64), nullable=False, server_default="")
    ref_image_path: Mapped[str | None] = mapped_column(Text)
    gender: Mapped[str] = mapped_column(String(16), nullable=False, server_default="")
    age: Mapped[str] = mapped_column(String(16), nullable=False, server_default="adult")
    voice_id: Mapped[str] = mapped_column(String(64), nullable=False, server_default="")


class PromptLibrary(Base):
    """Проверенные промпты по провайдеру/типу сцены с рейтингом (петля обучения)."""

    __tablename__ = "prompt_library"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True,
        default=uuid.uuid4, server_default=func.gen_random_uuid())
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    scene_type: Mapped[str] = mapped_column(String(64), nullable=False)
    prompt_template: Mapped[str] = mapped_column(Text, nullable=False)
    rating: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    example_result: Mapped[str | None] = mapped_column(Text)


class ContentPlan(Base):
    """План недели: темы (рутины ниши) со статусом производства."""

    __tablename__ = "content_plan"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True,
        default=uuid.uuid4, server_default=func.gen_random_uuid())
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)
    niche: Mapped[str] = mapped_column(String(64), nullable=False)
    topic: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="planned")
    scheduled_date: Mapped[date | None] = mapped_column(Date)


class ContentFeedback(Base):
    """Обратная связь по снятому ролику — топливо петли обучения."""

    __tablename__ = "content_feedback"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True,
        default=uuid.uuid4, server_default=func.gen_random_uuid())
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)
    draft_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    niche: Mapped[str] = mapped_column(String(64), nullable=False)
    topic: Mapped[str] = mapped_column(Text, nullable=False)
    views: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    likes: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    comments: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    saves: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    watch_time: Mapped[float] = mapped_column(Float, nullable=False, server_default="0")
    verdict: Mapped[str | None] = mapped_column(String(16))
    linked_hero_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    linked_prompt_ids: Mapped[list | None] = mapped_column(JSONB)


class Storyboard(Base):
    """Мост B1 → человек → B2: утверждаемая раскадровка перед дорогой генерацией."""

    __tablename__ = "storyboards"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True,
        default=uuid.uuid4, server_default=func.gen_random_uuid())
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)
    niche: Mapped[str] = mapped_column(String(64), nullable=False)
    topic: Mapped[str] = mapped_column(Text, nullable=False)
    plan_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    video_provider: Mapped[str] = mapped_column(String(64), nullable=False)
    subtitles_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false")
    image_provider: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="kie")
    video_provider_platform: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="kie")
    audio_provider: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="kie")
    video_model: Mapped[str] = mapped_column(
        String(32), nullable=False, server_default="wan-2.6")
    brief: Mapped[dict] = mapped_column(JSONB, nullable=False)
    scene_prompts: Mapped[list] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="draft")
    draft_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))


class ContentScript(Base):
    """Мост Сценарист → человек → Режиссёр: варианты сценария с human-gate."""

    __tablename__ = "content_scripts"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True,
        default=uuid.uuid4, server_default=func.gen_random_uuid())
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)
    mode: Mapped[str] = mapped_column(String(32), nullable=False)
    topic: Mapped[str] = mapped_column(Text, nullable=False)
    script: Mapped[dict] = mapped_column(JSONB, nullable=False)
    script_edited: Mapped[dict | None] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="draft")
    variant_group: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    lyrics_final: Mapped[str | None] = mapped_column(Text)
    track_url: Mapped[str | None] = mapped_column(Text)
    storyboard_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    image_provider: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="kie")
    video_provider_platform: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="kie")
    audio_provider: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="kie")
    video_model: Mapped[str] = mapped_column(
        String(32), nullable=False, server_default="wan-2.6")


class Subscriber(Base):
    """Подписчик Studio — персональный код доступа с личной квотой.

    Полноценной авторизации в проекте нет: ни `users`, ни сессий, вход в
    Studio закрыт basic-auth, а клип — общим инвайт-кодом. Пока лимит был
    ОДИН НА ВЕСЬ СЕРВИС, любой пришедший тратил чужую квоту: пять клипов
    в сутки на всех означало, что один тамада в субботу оставлял остальных
    без генераций. Тарифы (docs/product/CLAUDE_CODE_HANDOFF.md, раздел 5)
    без учёта на человека не существуют.

    Код доступа здесь — и есть личность: одна строка = один подписчик =
    одна квота. Коды выдаются вручную, ровно как обещает лендинг («после
    регистрации активируем доступ вручную»), поэтому регистрация, пароли
    и восстановление доступа не нужны. Когда появится настоящая авторизация,
    эта таблица станет её основой: добавятся поля входа, а связи
    `clip_jobs.subscriber_id` и `song_drafts.subscriber_id` останутся.

    Расход НЕ хранится счётчиком в колонке: он считается запросом по
    `clip_jobs`/`song_drafts` за текущий период. Счётчик рано или поздно
    разъезжается с фактом (упавшая задача, откат, ручная правка в БД), а
    пересчёт по фактическим записям врать не умеет.
    """

    __tablename__ = "subscribers"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True,
        default=uuid.uuid4, server_default=func.gen_random_uuid())
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)
    # Код чувствителен к регистру и пробелам — нормализуется при сверке.
    invite_code: Mapped[str] = mapped_column(String(64), nullable=False,
                                             unique=True, index=True)
    # Человеческое имя: кому выдан код. Нужно, чтобы понимать, кого
    # отключать и кому продлевать; в API наружу не отдаётся.
    name: Mapped[str] = mapped_column(String(128), nullable=False,
                                      server_default="")
    tariff: Mapped[str] = mapped_column(String(16), nullable=False,
                                        server_default="start")
    # Лимиты в ШТУКАХ за период. Держим на подписчике, а не берём из
    # константы тарифа: цена ошибки — деньги, а разовые исключения
    # («докупил два клипа») должны решаться правкой строки, не кода.
    clips_limit: Mapped[int] = mapped_column(Integer, nullable=False,
                                             server_default="0")
    songs_limit: Mapped[int] = mapped_column(Integer, nullable=False,
                                             server_default="0")
    # Начало отсчёта периода. Квота обновляется через месяц ОТ ЭТОЙ ДАТЫ,
    # а не 1-го числа: иначе купивший 28-го получает месячную квоту на два
    # дня и сразу следующую.
    activated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)
    # Конец подписки. NULL — бессрочно (для своих и тестовых кодов).
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False,
                                            server_default=text("true"))
    note: Mapped[str] = mapped_column(Text, nullable=False, server_default="")


class UsageEvent(Base):
    """Один вызов LLM-ручки (или внешнего API) — для суточных потолков.

    Счёт в БД, а не в памяти: воркеров uvicorn четыре, и словарь у каждого
    свой, а после рестарта он пуст (аудит 02.10.2026). Строка крошечная;
    потолки смотрят только последние сутки.
    """

    __tablename__ = "usage_events"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # Что вызвано: lyrics / portrait / stt / contest_ask / webhook_*.
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    # Кто. NULL — вход по общему коду или анонимный вебхук.
    subscriber_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("subscribers.id", ondelete="CASCADE"),
        nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)

    __table_args__ = (
        Index("ix_usage_events_kind_created", "kind", "created_at"),
        Index("ix_usage_events_sub_created", "subscriber_id", "created_at"),
    )


class SongDraft(Base):
    """Черновик песни Studio — источник истины для дашборда клипа."""

    __tablename__ = "song_drafts"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True,
        default=uuid.uuid4, server_default=func.gen_random_uuid())
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)
    event: Mapped[str] = mapped_column(String(64), nullable=False)
    genre: Mapped[str] = mapped_column(String(32), nullable=False)
    theme: Mapped[str | None] = mapped_column(Text)
    theme_audio_path: Mapped[str | None] = mapped_column(Text)
    heroes: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    guests: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    lyrics: Mapped[str | None] = mapped_column(Text)
    track_path: Mapped[str | None] = mapped_column(Text)
    track_path_2: Mapped[str | None] = mapped_column(Text)      # второй вариант Suno
    # Идентификаторы Suno ИМЕННО того трека, что лёг в track_path: по ним
    # клип забирает пословные таймкоды и кладёт субтитры по вокалу. У задачи
    # два трека разной длины — id от чужого дало бы разъезжающиеся субтитры.
    suno_task_id: Mapped[str | None] = mapped_column(String(64))
    suno_audio_id: Mapped[str | None] = mapped_column(String(64))
    title: Mapped[str | None] = mapped_column(String(80))       # название песни (LLM/фолбэк)
    # Обложка релиза для дистрибуции. В БД, а не только на диске: она стоит
    # кредитов, и человек, закрывший вкладку, иначе заказал бы вторую.
    cover_path: Mapped[str | None] = mapped_column(Text)
    # Заявка на обложку: кто первым поставил время, тот и платит KIE. Два
    # параллельных заказа без неё покупали обе (аудит 02.10.2026).
    # Снимается при сбое модели; зависшая старше `COVER_CLAIM_TTL` в
    # backend/api/studio.py считается брошенной.
    cover_claimed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    vocal_gender: Mapped[str | None] = mapped_column(String(8)) # m/f/mixed
    vocal_timbre: Mapped[str | None] = mapped_column(String(16))# normal/deep/raspy/smooth
    mood: Mapped[str | None] = mapped_column(Text)              # ветка «души»: настроение
    about: Mapped[str | None] = mapped_column(Text)             # ветка «души»: о чём песня
    special: Mapped[str | None] = mapped_column(Text)           # ветка «души»: что особенного
    # Ручки «Звучание»: tempo/bass/energy/festive/instruments. NULL — черновик
    # до 02.10.2026 или человек ничего не трогал: звучит как раньше.
    sound: Mapped[dict | None] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="draft")
    # Кто заказал. NULL — записи, созданные до ввода подписчиков, и общий
    # код доступа: их квота не считается, они живут под глобальным потолком.
    subscriber_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("subscribers.id", ondelete="SET NULL"),
        nullable=True, index=True)


class SongJob(Base):
    """Один запуск Suno-генерации песни — статус, стадия, heartbeat.

    Зеркалит ProduceJob. stage обновляется работником для SSE-прогресса;
    sanation на старте FastAPI закрывает зависшие running-job'ы.
    """

    __tablename__ = "song_jobs"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    status: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    draft_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("song_drafts.id", ondelete="SET NULL"),
        nullable=True)
    stage: Mapped[str | None] = mapped_column(String(32))
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    error_msg: Mapped[str | None] = mapped_column(String(512))
    track_path: Mapped[str | None] = mapped_column(String(512))

    __table_args__ = (
        # Одна ЖИВАЯ задача на черновик — как `uq_clip_jobs_live_draft`:
        # проверка «нет ли уже задачи» в generate_track гонку не держит,
        # и два параллельных нажатия оплачивали Suno дважды.
        Index(
            "uq_song_jobs_live_draft",
            "draft_id",
            unique=True,
            postgresql_where=text("status in ('running', 'done')"),
            sqlite_where=text("status in ('running', 'done')"),
        ),
    )


class ClipJob(Base):
    """Один запуск сборки клипа по готовой песне.

    Зеркалит SongJob: status/stage/heartbeat для SSE-прогресса, sanation
    на старте FastAPI закрывает задачи, не пережившие рестарт.
    """

    __tablename__ = "clip_jobs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True,
                                          default=uuid.uuid4)
    status: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    draft_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("song_drafts.id", ondelete="SET NULL"),
        nullable=True)
    stage: Mapped[str | None] = mapped_column(String(32))
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    error_msg: Mapped[str | None] = mapped_column(String(512))
    clip_path: Mapped[str | None] = mapped_column(String(512))
    contact: Mapped[str | None] = mapped_column(String(255))
    contact_kind: Mapped[str | None] = mapped_column(String(16))
    # Чат заказчика в Telegram. Заполняется, когда человек нажал deep link
    # `t.me/<бот>?start=<токен>` и бот получил его chat_id: адресовать
    # сообщение по @username Telegram не даёт, нужен именно chat_id, а
    # отдать его может только сам человек, написав боту первым.
    tg_chat_id: Mapped[str | None] = mapped_column(String(32))
    # Хеш токена deep link (`clip_signing.new_tg_token`). С 02.10.2026 в
    # ссылке лежит этот токен, а не job_id: id задачи виден в адресах
    # Studio, и по нему чужой перехватывал доставку.
    tg_token_hash: Mapped[str | None] = mapped_column(String(64), index=True)
    consent_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    # legacy: одно фото героя. Оставлено ради существующих записей прода;
    # новые задачи держат фото в clip_photos (герой + гости).
    photo_path: Mapped[str | None] = mapped_column(String(512))
    scenes_total: Mapped[int] = mapped_column(Integer, nullable=False,
                                              server_default="0")
    scenes_done: Mapped[int] = mapped_column(Integer, nullable=False,
                                             server_default="0")
    # Кто заказал — по нему считается личная квота клипов за период.
    subscriber_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("subscribers.id", ondelete="SET NULL"),
        nullable=True, index=True)

    __table_args__ = (
        # Одна ЖИВАЯ задача на черновик — защита от двойной оплаты.
        # Прод 13.08.2026: два одновременных запроса прошли проверку
        # «нет ли уже задачи» оба (между проверкой и вставкой код пишет
        # фото на диск — окно в сотни мс), клип сгенерился дважды и сжёг
        # весь баланс. Проверкой в коде это не лечится: гонку закрывает
        # только БД. Индекс частичный — failed-задачи не мешают повтору.
        Index(
            "uq_clip_jobs_live_draft",
            "draft_id",
            unique=True,
            postgresql_where=text("status in ('running', 'done')"),
            sqlite_where=text("status in ('running', 'done')"),
        ),
    )


class ClipPhoto(Base):
    """Одно фото для клипа: герой, гость, совместный кадр или место.

    Отдельная таблица, а не массив в ClipJob: у фото есть роль и порядок,
    и путь стирается по одному по мере уборки за прогоном.

    `place` — фото БЕЗ людей (вид, стоянка, дорога): в кадре сохраняется
    узнаваемость обстановки, а не лицо. Роль, а не отдельная таблица:
    загрузка, проверка согласия и уборка идут теми же путями, отличается
    только промпт сборки кадра. Миграция не нужна — роль хранится как
    String(16) без enum и CHECK, словарь проверяется валидатором ниже.
    """

    __tablename__ = "clip_photos"

    ROLES = ("hero", "guest", "together", "place")

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True,
                                          default=uuid.uuid4)
    job_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("clip_jobs.id", ondelete="CASCADE"),
        nullable=False, index=True)
    # None после уборки: копия стёрта, а строка нужна для истории задачи.
    path: Mapped[str | None] = mapped_column(String(512))
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    ord: Mapped[int] = mapped_column(Integer, nullable=False,
                                     server_default="0", default=0)
    # Идентификатор карточки человека в черновике песни. NULL у задач,
    # созданных до появления фото в карточках: для них ключ раскадровки
    # по-прежнему строится по `ord`.
    card_id: Mapped[str | None] = mapped_column(String(64))

    @validates("role")
    def _check_role(self, _key: str, value: str) -> str:
        """Отбивает роль вне словаря до записи в БД.

        Args:
            _key: имя поля (требование SQLAlchemy).
            value: проверяемая роль.

        Returns:
            Ту же роль, если она допустима.

        Raises:
            ValueError: роль не из ROLES.
        """
        if value not in self.ROLES:
            raise ValueError(
                f"недопустимая роль фото {value!r}; можно: {', '.join(self.ROLES)}")
        return value


class User(Base):
    """Человек, купивший доступ. Личность = адрес почты.

    Появляется ТОЛЬКО из оплаты: регистрации «просто так» нет, потому что
    вход в продукт платный, а каждый аккаунт без оплаты — это возможность
    жечь кредиты за наш счёт. Спека: docs/superpowers/specs/
    2026-09-18-access-after-payment-design.md

    Паролей здесь нет намеренно. Вход — по одноразовой ссылке из письма
    (`LoginToken`), и это снимает сразу хранение паролей, восстановление,
    подтверждение адреса и защиту от перебора. Адрес подтверждён самим
    фактом того, что человек получил письмо и перешёл по ссылке.

    Связь с `Subscriber` — nullable: квота может кончиться или истечь, но
    человек остаётся тем же человеком. При следующей оплате продлевается
    его подписчик, а не заводится второй.
    """

    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True,
        default=uuid.uuid4, server_default=func.gen_random_uuid())
    # Адрес хранится в нижнем регистре: почта регистронезависима, а два
    # аккаунта на «Ivan@» и «ivan@» — это две оплаченные квоты у одного
    # человека и его вопрос «куда делись мои песни».
    email: Mapped[str] = mapped_column(String(255), nullable=False,
                                       unique=True, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False,
                                      server_default="")
    subscriber_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("subscribers.id", ondelete="SET NULL"),
        nullable=True, index=True)
    # Аккаунт ВКонтакте из VK ID — ключ «одна бесплатная песня на
    # человека» (06.10.2026). Отдельной колонкой, а не в почте: почту
    # человек потом меняет на свою, а аккаунт ВК остаётся тем же.
    vk_user_id: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True, unique=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)

    # --- Согласия по 152-ФЗ ---
    # Три ОТДЕЛЬНЫХ согласия, а не одна галочка «принимаю условия»: с
    # 01.09.2025 закон требует согласие на обработку ПД отдельно от
    # прочих условий, одной галочкой на всё его брать нельзя.
    # Хранится момент времени, а не булев флаг: доказывать придётся
    # «когда», а не только «да».
    consent_oferta_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    consent_pd_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    consent_cross_border_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    # С какого адреса и какую редакцию документов принял. Без версии
    # невозможно доказать, ЧТО именно человек согласился: тексты оферты и
    # политики со временем меняются.
    consent_ip: Mapped[str] = mapped_column(String(45), nullable=False,
                                            server_default="")
    consent_docs_version: Mapped[str] = mapped_column(String(32),
                                                      nullable=False,
                                                      server_default="")

    def __repr__(self) -> str:  # pragma: no cover
        return f"<User {self.email!r}>"


class LoginToken(Base):
    """Одноразовый ключ входа из письма.

    Хранится ХЕШ, а не сам токен: утечка дампа базы иначе означала бы вход
    в любой кабинет. Токен здесь не пароль, но ведёт себя как он — и
    защищается так же. Стоит одной строки кода.

    Одноразовость (`used_at`) нужна против пересылки: ссылку могут кинуть
    в общий чат. Первый перешедший её гасит.
    """

    __tablename__ = "login_tokens"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True,
        default=uuid.uuid4, server_default=func.gen_random_uuid())
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False,
                                            unique=True, index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False, index=True)
    # Семь дней: письмо открывают не сразу, а ссылка в почте живёт долго.
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)


class Session(Base):
    """Сессия в браузере: cookie после перехода по ссылке из письма.

    Тоже хранится хешем — по той же причине, что и `LoginToken`.
    """

    __tablename__ = "sessions"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True,
        default=uuid.uuid4, server_default=func.gen_random_uuid())
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False,
                                            unique=True, index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False, index=True)
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)


class Payment(Base):
    """Платёж, о котором сообщил Продамус.

    В отличие от схемы Робокассы, счёт здесь НЕ заводится заранее: форму
    создаёт Продамус на своей стороне, номер заказа приходит вместе с
    уведомлением. Поэтому строка появляется в момент уведомления, а
    защитой от двойного зачисления служит уникальность `order_id`.

    `amount` строкой, как прислана: подпись считается от строки, и
    «3490» с «3490.00» — разные подписи. Деньги во float — отдельная
    беда с её 0.1 + 0.2.

    `status`: `paid` — доступ открыт; `failed` — платёж не состоялся
    (order_canceled, order_denied); `manual` — деньги пришли, но сумма
    не совпала ни с одним тарифом, разбирать руками.
    """

    __tablename__ = "payments"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True,
        default=uuid.uuid4, server_default=func.gen_random_uuid())
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)
    # Идентификатор заказа у Продамуса. Уникальность — единственное, что
    # не даёт начислить один платёж дважды, когда уведомление повторяют
    # (политику повторов Продамус не раскрывает).
    order_id: Mapped[str] = mapped_column(String(128), nullable=False,
                                          unique=True, index=True)
    amount: Mapped[str] = mapped_column(String(32), nullable=False)
    email: Mapped[str] = mapped_column(String(255), nullable=False,
                                       server_default="")
    tariff: Mapped[str] = mapped_column(String(32), nullable=False,
                                        server_default="")
    status: Mapped[str] = mapped_column(String(16), nullable=False,
                                        server_default="pending")
    paid_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    # Уведомление целиком — чтобы разобрать спорный платёж, не поднимая
    # логи. ⚠ Содержит почту и телефон: персональные данные.
    raw_result: Mapped[dict[str, Any]] = mapped_column(
        SAJson().with_variant(JSONB, "postgresql"),
        server_default=text("'{}'::jsonb"), nullable=False)

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Payment {self.order_id!r} {self.amount} {self.status}>"


class ContestProgramRow(Base):
    """Блок конкурсов, собранный ведущему под конкретный вечер.

    Зачем хранить, а не отдавать и забывать: ведущий готовит праздник не в
    один присест. Он собирает программу за неделю, показывает заказчику,
    возвращается правкой за день до вечера и открывает её с телефона в
    зале. Программа, живущая только во вкладке браузера, теряется на первом
    же закрытии — вместе с доверием к продукту.

    `brief` лежит рядом с результатом намеренно: по нему видно, из чего
    собран блок, и можно пересобрать похожий вечер, не заполняя бриф
    заново. ⚠ В брифе факты о живых людях — персональные данные, срок
    хранения тот же, что у остальных материалов Studio.

    `errors` — непрошедшие претензии валидатора. Пустой список = блок
    чистый; непустой означает, что модель трижды не выправила брак и
    ведущему показаны пометки «проверь это сам». Хранится, чтобы разобрать
    жалобу «конкурсы так себе», не поднимая логи.
    """

    __tablename__ = "contest_programs"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True,
        default=uuid.uuid4, server_default=func.gen_random_uuid())
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)
    event: Mapped[str] = mapped_column(String(32), nullable=False)
    # Бриф вечера целиком. ⚠ Содержит имена и факты о живых людях.
    brief: Mapped[dict[str, Any]] = mapped_column(
        SAJson().with_variant(JSONB, "postgresql"),
        server_default=text("'{}'::jsonb"), nullable=False)
    # Готовый блок программы (ContestProgram). NULL — собрать не удалось.
    program: Mapped[dict[str, Any] | None] = mapped_column(
        SAJson().with_variant(JSONB, "postgresql"), nullable=True)
    errors: Mapped[list[Any]] = mapped_column(
        SAJson().with_variant(JSONB, "postgresql"),
        server_default=text("'[]'::jsonb"), nullable=False)
    # Блок поздравлений (ToastBlock) того же вечера. Рядом с конкурсами, а
    # не в своей таблице: это один праздник и один бриф, и ведущий хочет
    # открыть их вместе. NULL — поздравления не заказывали.
    toasts: Mapped[dict[str, Any] | None] = mapped_column(
        SAJson().with_variant(JSONB, "postgresql"), nullable=True)
    toast_errors: Mapped[list[Any]] = mapped_column(
        SAJson().with_variant(JSONB, "postgresql"),
        server_default=text("'[]'::jsonb"), nullable=False)
    # Кто заказал. NULL — вход по общему коду: его расход не считается,
    # такого гостя держит глобальный суточный потолок.
    subscriber_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("subscribers.id", ondelete="SET NULL"),
        nullable=True, index=True)

    def __repr__(self) -> str:  # pragma: no cover
        return f"<ContestProgram {self.event!r} {self.created_at}>"
