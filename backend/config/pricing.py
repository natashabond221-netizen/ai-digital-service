"""Loader для backend/config/pricing.yaml.

Sprint 6 (SoW-Architect): LLM выбирает имя пакета и code'ы add-on'ов из
enricher'а, а сюда (Pydantic) идёт валидация и материализация цен. LLM
к этому файлу не имеет доступа — это намеренно: импровизация с деньгами
запрещена.

Использование:
    from backend.config.pricing import get_pricing

    pricing = get_pricing()
    pkg = pricing.get_package("Авто-Сейлз")
    addon = pricing.get_addon("integration_1c")

Кэш загрузки — на процесс (`functools.cache`). При правке YAML нужно
перезапустить процесс. Это сознательно: цены не должны меняться «на лету»
во время рендеринга PDF, иначе версии разъедутся.
"""
from __future__ import annotations

from functools import cache
from pathlib import Path

import yaml
from pydantic import BaseModel, Field

# Файл лежит рядом с loader'ом.
PRICING_PATH = Path(__file__).parent / "pricing.yaml"


class PaymentStage(BaseModel):
    stage: str
    pct: int = Field(ge=0, le=100)


class PackageSLA(BaseModel):
    response_h: int = Field(ge=0)
    incidents_h: int = Field(ge=0)
    uptime_pct: float = Field(ge=0, le=100)


class Package(BaseModel):
    """Один отраслевой пакет (Авто-Сейлз и т.д.).

    Имя приходит ключом словаря `packages`; сюда оно подставляется
    через `with_name()` в `Pricing.get_package()`.
    """
    name: str = ""
    code: str
    base_price: int = Field(ge=0)
    duration_weeks: int = Field(ge=1)
    short_description: str
    description: str
    sla: PackageSLA
    payment_schedule: list[PaymentStage]


class Addon(BaseModel):
    code: str
    name: str
    price: int = Field(ge=0)
    description: str
    triggers: list[str] = Field(default_factory=list)


class Pricing(BaseModel):
    version: str
    currency: str
    pricing_disclaimer: str
    packages: dict[str, Package]
    addons: list[Addon]

    def get_package(self, name: str) -> Package | None:
        """По имени из briefer (PKG_SALES/PKG_LEGAL/...) — Package или None.

        Имя проставляется в результат, чтобы шаблону PDF не приходилось
        искать ключ по словарю.
        """
        pkg = self.packages.get(name)
        if pkg is None:
            return None
        return pkg.model_copy(update={"name": name})

    def get_addon(self, code: str) -> Addon | None:
        for addon in self.addons:
            if addon.code == code:
                return addon
        return None


@cache
def get_pricing() -> Pricing:
    """Загружает pricing.yaml, валидирует и кэширует.

    Бросает `FileNotFoundError` / `pydantic.ValidationError` / `yaml.YAMLError`
    — все ошибки конфигурации должны падать на старте процесса, не во
    время генерации SoW клиенту.
    """
    with PRICING_PATH.open("r", encoding="utf-8") as f:
        raw = yaml.safe_load(f)
    return Pricing.model_validate(raw)
