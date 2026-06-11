"""Pydantic-схемы SoW-Architect (Sprint 6).

Две модели, осознанно разделённые:

  1. `LLMSowOutput` — то, что возвращает Claude Sonnet 4.5. Без цифр.
     LLM описывает архитектуру решения, этапы, риски — но не выводит
     ни одного значения суммы / срока в неделях / уровня SLA. Они
     берутся из `pricing.yaml` через `package_name` и `addon_codes`.

  2. `SowDraft` — финальная модель после инжекта цен runner'ом. То,
     что сохраняется в `sow_drafts` и рендерится в PDF.

Why такое разделение: Pydantic при `model_validate_json` отбросит
любое лишнее поле от LLM, если оно не объявлено в `LLMSowOutput`.
Это структурный запрет на «импровизацию с деньгами», который не
зависит от того, насколько хорошо мы написали промпт.

Связь с pricing.yaml:
  - `LLMSowOutput.package_name` ∈ keys `pricing.yaml::packages`
  - `LLMSowOutput.addon_codes[i]` ∈ codes `pricing.yaml::addons`

Связь с briefer:
  - `package_name` совпадает с константами PKG_* из briefer/runner.py
    (Авто-Сейлз / Авто-Юрист / Авто-Сервис / Авто-Пилорама).
"""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

# ─────────────────────────────────────────────────────────────────────
# Литералы — синхронизированы с briefer.runner.PKG_* и pricing.yaml.
# Если добавим новый пакет — правим тут И в pricing.yaml одновременно.
# ─────────────────────────────────────────────────────────────────────
PackageName = Literal[
    "Авто-Сейлз", "Авто-Юрист", "Авто-Сервис", "Авто-Пилорама",
    "Авто-Селлер", "Авто-Бухгалтер", "Авто-Помощник",
]

# Источник версии: LLM с нуля / human-правки без LLM / повторный прогон LLM.
# Влияет на cost-учёт и на оранжевый/серый бейдж версии в Inbox.
DraftSource = Literal["llm", "human_edit", "regenerated"]


# ═════════════════════════════════════════════════════════════════════
# Часть 1: то, что возвращает Claude (без цен и SLA-цифр)
# ═════════════════════════════════════════════════════════════════════


class AgentSpec(BaseModel):
    """Один AI-агент в решении (для секции «Архитектура» в ТЗ).

    LLM должна расписать каждого агента: что делает, что на входе,
    что на выходе, какие инструменты (MCP) использует.
    """
    name: str = Field(description="Короткое имя агента, например «Lead-Catcher»")
    role: str = Field(description="Что делает агент одной строкой")
    inputs: list[str] = Field(description="Источники данных на входе")
    outputs: list[str] = Field(description="Что производит на выходе")
    tools: list[str] = Field(
        default_factory=list,
        description="MCP-инструменты / внешние API, например «DaData», «UniSender Go»",
    )


class StageSpec(BaseModel):
    """Этап работ — для таблицы «Дорожная карта» в ТЗ.

    `duration_weeks` LLM не выводит — он берётся из `pricing.yaml`
    (`packages[pkg].duration_weeks`) и распределяется по этапам
    runner'ом. Здесь только относительные веса / последовательность.
    """
    name: str
    deliverables: list[str] = Field(description="Что сдаём по итогу этапа")
    deps: list[str] = Field(
        default_factory=list,
        description="Имена этапов, от которых зависит этот (для диаграммы Ганта)",
    )
    weight: int = Field(
        ge=1, le=10,
        description=(
            "Относительный вес этапа от 1 до 10. Runner превратит в "
            "duration_weeks через нормализацию к packages[pkg].duration_weeks."
        ),
    )


class IntegrationRef(BaseModel):
    """Ссылка на add-on из pricing.yaml через `code`.

    LLM возвращает только `code` (например `integration_1c`). Имя,
    цена и описание подтягиваются runner'ом из `pricing.yaml`.
    """
    code: str = Field(description="addon code из pricing.yaml::addons[i].code")
    rationale: str = Field(
        description="Почему этот add-on нужен этому клиенту (1-2 предложения)",
    )


class LLMSowOutput(BaseModel):
    """JSON-структура, которую возвращает Claude Sonnet 4.5.

    Структурный запрет на цифры денег и SLA: их полей здесь
    физически нет. Pydantic отбросит, если LLM попытается их
    подсунуть (`model_config.extra = "forbid"`).
    """
    model_config = ConfigDict(extra="forbid")

    # ── Мета — кто клиент и какая боль ──
    summary: str = Field(
        min_length=50,
        description=(
            "2-3 предложения о боли клиента и предлагаемом решении. "
            "Конкретно — с упоминанием названия компании и ключевой "
            "проблемы из briefer_answers."
        ),
    )

    # ── Выбор пакета и интеграций ──
    package_name: PackageName = Field(
        description="Имя пакета из pricing.yaml::packages",
    )
    addon_codes: list[IntegrationRef] = Field(
        default_factory=list,
        description=(
            "Код'ы add-on'ов из pricing.yaml::addons. LLM выбирает на "
            "основе briefer_answers + suggested_addons из enricher."
        ),
    )

    # ── Архитектура решения ──
    solution_architecture: list[AgentSpec] = Field(
        min_length=1,
        description="Список AI-агентов в решении. Минимум один.",
    )

    # ── Дорожная карта ──
    stages: list[StageSpec] = Field(
        min_length=2,
        description="Этапы внедрения — минимум 2 (MVP + финал)",
    )

    # ── Юридическая часть ──
    assumptions: list[str] = Field(
        default_factory=list,
        description=(
            "Допущения и предусловия проекта. Что клиент должен "
            "обеспечить (доступы, контактное лицо, данные)."
        ),
    )
    out_of_scope: list[str] = Field(
        default_factory=list,
        description=(
            "Что НЕ входит в проект. Защищает от scope creep — это "
            "юридически важная часть ТЗ."
        ),
    )
    next_steps: list[str] = Field(
        min_length=1,
        description="Конкретные шаги для клиента после подписания ТЗ",
    )

    # ── Самооценка LLM ──
    llm_self_confidence: float = Field(
        ge=0.0, le=1.0,
        description=(
            "От 0 до 1 — насколько LLM уверена в корректности предложенной "
            "архитектуры и подбора интеграций. Промпт явно требует это поле."
        ),
    )
    llm_self_critique: str = Field(
        default="",
        description=(
            "Если уверенность < 1.0 — короткое объяснение что вызывает "
            "сомнения (нехватка данных по клиенту, нестандартный кейс и т.д.)."
        ),
    )


# ═════════════════════════════════════════════════════════════════════
# Часть 2: финальная модель после инжекта цен (в БД и в PDF)
# ═════════════════════════════════════════════════════════════════════


class PaymentStageMaterialized(BaseModel):
    """Этап оплаты с подставленной из pricing.yaml суммой в ₽."""
    stage: str
    pct: int = Field(ge=0, le=100)
    amount_rub: int = Field(ge=0)


class AddonMaterialized(BaseModel):
    """Add-on с подставленной ценой и описанием из pricing.yaml."""
    code: str
    name: str
    price_rub: int = Field(ge=0)
    description: str
    rationale: str = Field(description="Из LLM — почему именно этот клиент")


class PricingMaterialized(BaseModel):
    """Финальные цены после инжекта из pricing.yaml.

    LLM никогда не видит эту модель — она собирается runner'ом и
    идёт в PDF.
    """
    package_name: str
    base_price_rub: int = Field(ge=0)
    addons: list[AddonMaterialized] = Field(default_factory=list)
    total_rub: int = Field(ge=0)
    payment_schedule: list[PaymentStageMaterialized]
    currency: str = "RUB"
    disclaimer: str
    pricing_config_version: str = Field(
        description="Версия pricing.yaml в момент рендеринга — для аудита",
    )


class SLAMaterialized(BaseModel):
    """SLA из pricing.yaml::packages[pkg].sla. LLM не задаёт."""
    response_h: int
    incidents_h: int
    uptime_pct: float


class StageMaterialized(BaseModel):
    """Этап с подставленной duration_weeks (через нормализацию weight)."""
    name: str
    deliverables: list[str]
    deps: list[str]
    duration_weeks: int = Field(ge=1)


class MetaBlock(BaseModel):
    """Шапка ТЗ. Все поля кроме `date` — из БД, не от LLM.

    Версии промптов:
      - `prompt_version` — значение `SOW_VERSION` из prompts.py на момент
        генерации. Также дублируется в колонку `sow_drafts.prompt_version`
        для быстрых SQL-запросов («все ТЗ на старом промпте»).
      - `validator_version` — `SOW_VALIDATOR_VERSION`. Дублирует не нужно
        — в БД фильтровать не будем, ищем через JSONB при необходимости.
    """
    company: str
    inn: str
    fio_director: str | None = None
    date: datetime
    prompt_version: str = Field(
        description="SOW_VERSION на момент генерации; ищется в БД через колонку",
    )
    validator_version: str = Field(
        description="SOW_VALIDATOR_VERSION на момент генерации",
    )
    pain_mapper_version: str | None = None
    briefer_version: str | None = None


class SowDraft(BaseModel):
    """Финальная модель ТЗ. Сохраняется в `sow_drafts.draft_json` и
    отдаётся renderer'у для построения HTML/PDF.

    Жизненный цикл:
      1. LLM вернул `LLMSowOutput` → runner валидирует.
      2. Runner подставил цены/сроки/SLA из pricing.yaml → собрал `SowDraft`.
      3. Runner посчитал computed_confidence_score через confidence.py.
      4. Сохранили в БД с version_number = max(existing) + 1.
      5. Рендерер взял этот SowDraft и нарисовал PDF.
    """
    # ── Идентификация версии (заполняется runner'ом, не LLM) ──
    version_number: int = Field(ge=1, description="Инкрементный номер версии для лида")
    source: DraftSource = Field(description="llm / human_edit / regenerated")
    created_at: datetime

    # ── Что от LLM ──
    meta: MetaBlock
    summary: str
    solution_architecture: list[AgentSpec]
    assumptions: list[str]
    out_of_scope: list[str]
    next_steps: list[str]
    llm_self_confidence: float = Field(ge=0.0, le=1.0)
    llm_self_critique: str = ""

    # ── Что инжектится из pricing.yaml ──
    pricing: PricingMaterialized
    sla: SLAMaterialized
    stages: list[StageMaterialized]

    # ── Что считает runner после сборки ──
    computed_confidence_score: float = Field(
        ge=0.0, le=1.0,
        description=(
            "Score из confidence.py: полнота (40%) + специфика (30%) + "
            "покрытие болей (30%). Не путать с llm_self_confidence."
        ),
    )
    requires_human_review: bool = Field(
        description=(
            "True, если выполнено ХОТЯ БЫ ОДНО:\n"
            " - computed_confidence_score < settings.sow_architect_min_confidence;\n"
            " - pricing.total_rub >= settings.sow_force_review_total_rub;\n"
            " - validator вернул valid=false после всех retry."
        ),
    )
    force_review_reason: str | None = Field(
        default=None,
        description=(
            "Причина установки requires_human_review=True. Виден в Inbox "
            "оператору. Возможные значения: 'low_confidence', 'high_total_rub', "
            "'validator_failed', либо комбинация через '+' "
            "(например 'low_confidence+high_total_rub'). None если "
            "requires_human_review=False."
        ),
    )

    # ── Runtime-метрики (для аналитики SLA генерации) ──
    runtime_stats: dict = Field(
        default_factory=dict,
        description=(
            "Метрики выполнения runner'а: "
            "{generation_duration_ms, llm_retries, validator_passed, "
            "llm_validator_rounds, sow_version, validator_version}. "
            "Не предполагается отдельная таблица agent_runs — анализ "
            "через SQL по sow_drafts.draft_json -> 'runtime_stats'."
        ),
    )

    # ── Биллинг-аудит и ошибки ──
    llm_model_used: str | None = Field(
        default=None,
        description="`openrouter/anthropic/claude-sonnet-4.5` или `human_edit`",
    )
    last_error_message: str | None = Field(
        default=None,
        description=(
            "Если LLM упал на retry / validator не прошёл — текст ошибки. "
            "Виден в Inbox оператору."
        ),
    )

    # ── Артефакт ──
    pdf_path: str | None = Field(
        default=None,
        description="Путь к сгенерированному PDF в outputs/sow/. None до рендеринга.",
    )
