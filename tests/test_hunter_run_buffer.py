"""Task 5 spec §5.4 — burfer pending v run_hunter: nakoplenie i sliv.

Otdel'no ot test_hunter_apify_phase (tam faza i marshrutizatsiya): zdes'
proveryaetsya sam tsikl run_hunter — chto lid ne teryaetsya i chto batch
sobiraetsya po apify_batch_size, a khvost slivaetsya v kontse progona.
"""
from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

from backend.agents.hunter import runner
from backend.agents.hunter.contact_finder import ContactSearchResult
from backend.db.models import LeadStage


def _suggestion(inn: str) -> dict:
    return {"data": {"inn": inn, "name": {"short_with_opf": f"ООО {inn}"},
                     "okved": "69.10", "state": {"status": "ACTIVE"},
                     "address": {"data": {"city": "Пермь"}}}}


def _run(n_leads: int, batch_size: int, monkeypatch):
    """Prognat' run_hunter na n_leads prosokhshikh lidakh."""
    monkeypatch.setattr(runner.settings, "apify_enabled", False)
    monkeypatch.setattr(runner.settings, "apify_batch_size", batch_size)

    client = AsyncMock()
    # Odin OKVED, odin query s dannymi — ostal'nye pustye, chtoby ne dublirovat'.
    responses = [[_suggestion(f"590000000{i}") for i in range(n_leads)]] + [[]] * 4
    client.suggest_party = AsyncMock(side_effect=responses)

    drains: list[int] = []
    real_phase = runner._run_apify_phase

    async def _spy_phase(pendings, stats, budget, on_progress=None):
        drains.append(len(pendings))
        return await real_phase(pendings, stats, budget, on_progress)

    with patch("backend.agents.hunter.runner.get_dadata_client", return_value=client), \
         patch("backend.agents.hunter.runner._check_already_contacted", return_value=False), \
         patch("backend.agents.hunter.runner.passes_icp",
               return_value=type("D", (), {"passed": True, "reasons": []})()), \
         patch("backend.agents.hunter.runner.contact_finder.find_contacts",
               new=AsyncMock(side_effect=lambda inn, **kw: ContactSearchResult(
                   inn=inn, chosen_email=None, skip_reason="no_website"))), \
         patch("backend.agents.hunter.runner._run_apify_phase", new=_spy_phase), \
         patch("backend.agents.hunter.runner._upsert_lead") as mock_upsert:
        stats = asyncio.run(runner.run_hunter(
            okveds=["69.10"], region_kladr="5900000000000",
            count_per_okved=50, enrich=False,
        ))
    return stats, drains, mock_upsert


def test_every_pending_lead_reaches_db(monkeypatch):
    """Ni odin prosokhshiy lid ne dolzhen poteryat'sya v bufere."""
    stats, _, mock_upsert = _run(5, batch_size=8, monkeypatch=monkeypatch)
    assert mock_upsert.call_count == 5
    stages = {c.kwargs["target_stage"] for c in mock_upsert.call_args_list}
    assert stages == {LeadStage.DROPPED}
    assert stats.no_email_skipped == 5


def test_buffer_flushes_at_batch_size(monkeypatch):
    """Nabralsya batch — slivaem, ne dozhidayas' kontsa progona."""
    _, drains, _ = _run(5, batch_size=2, monkeypatch=monkeypatch)
    # 2 + 2 po napolneniyu + 1 khvost v kontse progona.
    assert drains == [2, 2, 1]


def test_tail_is_flushed_at_end_of_run(monkeypatch):
    """Khvost men'she batch_size vsyo ravno obrabatyvaetsya."""
    _, drains, mock_upsert = _run(3, batch_size=8, monkeypatch=monkeypatch)
    assert drains == [3]
    assert mock_upsert.call_count == 3
