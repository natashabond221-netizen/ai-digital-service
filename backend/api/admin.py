"""Admin-эндпоинты — статистика niche-routing'а и пр.

Защита — на уровне nginx (см. deploy/nginx/api-admin.snippet.conf,
location /admin/, auth_basic). В FastAPI auth НЕ реализован, потому
что в проекте принят nginx-первый подход (см. Streamlit на
app.aidigitalservice.ru).

Sprint 10 (Niche Routing v10).
"""
from __future__ import annotations

from fastapi import APIRouter
from sqlalchemy import desc, func, select

from backend.db.models import NicheRoutingDecision
from backend.db.session import SessionLocal


router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("/routing-stats")
def routing_stats() -> dict:
    """Сводка решений niche-routing'а.

    Returns:
        Dict со счётчиками:
            - by_path: счётчик по routing_path
            - by_package: счётчик по chosen_package
            - keywords_used: счётчик по keyword_matched (только из шага keyword)
            - recent_fallbacks: последние 50 fallback-решений
    """
    with SessionLocal() as session:
        by_path = dict(
            session.execute(
                select(NicheRoutingDecision.routing_path, func.count())
                .group_by(NicheRoutingDecision.routing_path)
            ).all()
        )
        by_package = dict(
            session.execute(
                select(NicheRoutingDecision.chosen_package, func.count())
                .group_by(NicheRoutingDecision.chosen_package)
            ).all()
        )
        keywords_used = dict(
            session.execute(
                select(NicheRoutingDecision.keyword_matched, func.count())
                .where(NicheRoutingDecision.routing_path == "keyword")
                .group_by(NicheRoutingDecision.keyword_matched)
            ).all()
        )
        recent_fallbacks = [
            {
                "inn": r.inn,
                "okved_main": r.okved_main,
                "company_name": r.company_name,
                "created_at": r.created_at.isoformat(),
            }
            for r in session.execute(
                select(NicheRoutingDecision)
                .where(NicheRoutingDecision.routing_path == "fallback")
                .order_by(desc(NicheRoutingDecision.created_at))
                .limit(50)
            ).scalars().all()
        ]

    return {
        "by_path": by_path,
        "by_package": by_package,
        "keywords_used": keywords_used,
        "recent_fallbacks": recent_fallbacks,
    }
