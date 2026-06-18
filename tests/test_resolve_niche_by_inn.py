from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

from backend.services.okved_niche_bridge import resolve_niche_by_inn


def test_resolve_uses_dadata_okved_not_name():
    # DaData отдаёт ОКВЭД 69.20 → accountant, ДАЖЕ если name намекает на другое
    fake = AsyncMock(return_value={"okved": "69.20"})
    with patch("backend.services.okved_niche_bridge.find_party_by_inn", fake):
        niche, okved = asyncio.run(resolve_niche_by_inn("7700000000", name="ООО Ромашка"))
    assert okved == "69.20"
    assert niche == "accountant"


def test_resolve_fail_soft_on_dadata_error():
    # DaData упала → fail-soft: okved=None, ниша по name (явный fallback)
    with patch(
        "backend.services.okved_niche_bridge.find_party_by_inn",
        AsyncMock(side_effect=Exception("dadata down")),
    ):
        niche, okved = asyncio.run(resolve_niche_by_inn("7700000000", name="Юрбюро Право"))
    assert okved is None
    assert niche == "legal"  # по keyword из name (явный деградированный путь)


def test_resolve_none_from_dadata_fail_soft():
    with patch(
        "backend.services.okved_niche_bridge.find_party_by_inn",
        AsyncMock(return_value=None),
    ):
        niche, okved = asyncio.run(resolve_niche_by_inn("7700000000", name="Нечто"))
    assert okved is None
    assert niche == "assistant"  # fallback
