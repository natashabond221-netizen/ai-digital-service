from __future__ import annotations

from backend.agents.pain_mapper.prompts import PACKAGE_TO_TYPE
from backend.services.niche_router import VALID_PACKAGES
from backend.services.okved_niche_bridge import okved_to_niche


def test_legal_okved_maps_to_legal():
    assert okved_to_niche("69.10", name="Юрбюро", inn="7700000000") == "legal"


def test_accountant_okved_maps_to_accountant():
    assert okved_to_niche("69.20", name="Бухучёт", inn="7700000000") == "accountant"


def test_seller_okved_maps_to_seller():
    assert okved_to_niche("47.91.2", name="ИП Иванов", inn="7700000000") == "seller"


def test_fallback_okved_maps_to_assistant():
    assert okved_to_niche(None, name="Нечто", inn="7700000000") == "assistant"


def test_bridge_completeness_bijection():
    # Каждый пакет из VALID_PACKAGES имеет niche_type, и наоборот.
    assert set(PACKAGE_TO_TYPE.keys()) == set(VALID_PACKAGES)
    # niche_type уникальны (биекция пакет↔niche)
    assert len(set(PACKAGE_TO_TYPE.values())) == len(VALID_PACKAGES)
