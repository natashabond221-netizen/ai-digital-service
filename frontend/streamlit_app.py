"""
Streamlit Inbox — однопользовательский интерфейс для воронки AI-SDR.

Принцип архитектуры (см. CLAUDE.md / feedback_thin_ui):
ТОНКИЙ КЛИЕНТ. Никакой бизнес-логики, SQL, обращений к LLM или DaData.
Streamlit делает только HTTP к FastAPI.

Запуск:
    streamlit run frontend/streamlit_app.py
По умолчанию ходит в http://127.0.0.1:8001 (на 8000 у пользователя другой
проект). Изменить через переменную окружения AIDS_API_BASE.
"""
from __future__ import annotations

import os
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pandas as pd
import streamlit as st

# Справочники для селекторов вкладки «Контент». Тонкий UI (feedback_thin_ui):
# не импортируем backend в UI-контейнер (там нет пакета backend) — держим
# копию списков здесь. При правке backend.agents.content.config синхронизировать.
RUBRICS = ["agent_in_action", "before_after", "how_it_works", "meta_case", "niche_pain"]
NICHES = ["sto", "wholesale", "furniture", "legal", "seller", "accountant"]

API_BASE = os.environ.get("AIDS_API_BASE", "http://127.0.0.1:8001")
TIMEOUT_S = 15.0

LEAD_STAGES = (
    "discovered", "rejected_by_icp", "low_contact_quality", "reality_check_failed",
    # Apify: без этих двух в списке потерянных лидов в UI не посмотреть.
    "dropped", "phone_only",
    "enriched", "qualified",
    "pitched", "approved", "sent", "replied_warm", "replied_hot",
    "demo_viewed", "meeting_requested", "briefed", "under_qualified",
    "pending_review", "won", "lost", "unsubscribed",
)

# ────────────────────────────────────────────────────────────── HTTP helpers

@st.cache_data(ttl=15)
def _api_get(path: str, params: dict | None = None) -> Any:
    with httpx.Client(timeout=TIMEOUT_S) as client:
        r = client.get(f"{API_BASE}{path}", params=params or {})
        r.raise_for_status()
        return r.json()


def _api_post(path: str, json_body: dict, timeout: float | None = None) -> Any:
    """POST не кэшируем. Для regenerate нужен большой timeout (LLM думает 30-60 сек)."""
    with httpx.Client(timeout=timeout or TIMEOUT_S) as client:
        r = client.post(f"{API_BASE}{path}", json=json_body)
        r.raise_for_status()
        return r.json()


def _api_put(path: str, json_body: dict) -> Any:
    """PUT — для сохранения отредактированного pitch."""
    with httpx.Client(timeout=TIMEOUT_S) as client:
        r = client.put(f"{API_BASE}{path}", json=json_body)
        r.raise_for_status()
        return r.json()


def _api_alive() -> bool:
    try:
        with httpx.Client(timeout=3.0) as client:
            r = client.get(f"{API_BASE}/health")
            return r.status_code == 200
    except httpx.HTTPError:
        return False


# Маппинг канон-метки источника (backend/services/traffic_source.py) в
# человекочитаемый бейдж. Тонкий UI: только рендер, логику меток не дублируем.
_SOURCE_BADGES = {
    "site": "🌐 Витрина",
    "email": "✉️ Рассылка",
    "tiktok": "🎵 TikTok",
    "instagram": "📷 Instagram",
    "vk": "🅥 VK",
    # Лендинг песен и клипов — отдельный продукт со своим разговором,
    # его заявки нельзя путать с лидами старой витрины.
    "landing_studio": "🎵 Studio",
    # Новая главная aidigitalservice.ru (28.10): форма заявки и чат-консультант.
    "site_home": "🌐 Сайт",
    "chat_widget": "💬 Чат",
}


def source_badge(canon: str | None) -> str:
    """Бейдж источника для Inbox. Неизвестный канал показываем сырым."""
    if not canon:
        return _SOURCE_BADGES["site"]
    return _SOURCE_BADGES.get(canon, f"🔗 {canon}")


# ────────────────────────────────────────────────────────────── views

def render_health_warning() -> None:
    if not _api_alive():
        st.error(
            f"❌ Backend не отвечает на {API_BASE}/health. "
            "Запусти его командой:\n\n"
            "`source .venv/bin/activate && uvicorn backend.main:app --port 8001`"
        )
        st.stop()


def render_inbox() -> None:
    """Главная вкладка: список лидов + детали по выбранному."""
    st.subheader("📋 Воронка лидов")

    # ─── фильтры (sidebar) ───
    with st.sidebar:
        st.header("Фильтры")
        # Быстрый пресет по стадии воронки. Удобно для дневной работы.
        quick_view = st.radio(
            "Быстрый просмотр",
            options=[
                "Все", "Активные ответы", "Готовые к отправке",
                "Отправленные", "Только черновики",
                "Briefed (горячие)", "Under-qualified",
            ],
            index=0,
            help="«Активные ответы» = клиенты, которые что-то нам прислали "
                 "(REPLIED_HOT/WARM, DEMO_VIEWED, MEETING_REQUESTED). "
                 "«Готовые» = qualified + сгенерирован pitch, не отправлен. "
                 "«Только черновики» = есть pitch + был отредактирован руками. "
                 "«Briefed» = прошёл Tilda-аудит, score ≥ порога — готов к КП. "
                 "«Under-qualified» = прошёл аудит, но боли мало — на 6 мес. в отложенный.",
        )
        stage_filter = st.selectbox(
            "Стадия",
            options=["(любая)"] + list(LEAD_STAGES),
            index=0,
            disabled=(quick_view != "Все"),
        )
        okved_filter = st.text_input(
            "Префикс ОКВЭД", value="",
            placeholder="например 73.11",
        )
        min_score = st.slider(
            "min score (главный фильтр)",
            min_value=0, max_value=200, value=0, step=5,
            help="Скрывает лидов со score ниже выбранного. Threshold qualified=30.",
        )
        is_reseller_only = st.checkbox("Только потенциальные реселлеры")

        # ─── Фильтр по региону (Sprint 14.1) ───
        # Из памяти project_perm_import_done_20260514: лиды разных регионов
        # уже несколько спринтов лежат в одной таблице — без фильтра в Inbox
        # они визуально смешиваются. Берём kladr-список из того же endpoint,
        # что Hunter UI, чтобы один источник истины.
        try:
            regions_for_filter = _api_get("/hunter/regions") or []
        except httpx.HTTPError:
            regions_for_filter = []
        region_options = ["(все регионы)"] + [
            f"{r['name']} ({r['federal_district']})" for r in regions_for_filter
        ]
        region_choice = st.selectbox(
            "Регион", options=region_options, index=0,
            help="Старые лиды (импорт до Sprint 13) могут иметь region_kladr=NULL — "
                 "они попадут под «(все регионы)», но не под фильтр конкретного региона.",
        )
        selected_region_kladr: str | None = None
        if region_choice != "(все регионы)":
            idx = region_options.index(region_choice) - 1  # -1 потому что первая опция «все»
            selected_region_kladr = regions_for_filter[idx]["kladr_id"]

        # ─── Фильтр по запуску Hunter (Sprint 14.1) ───
        # Раньше source_run_id управлялся ТОЛЬКО кнопкой из Hunter («Открыть в Inbox»).
        # Сейчас сделали видимым в Inbox: можно выбрать последние 10 запусков.
        try:
            recent_jobs = _api_get("/hunter/jobs", params={"limit": 10}) or []
        except httpx.HTTPError:
            recent_jobs = []
        job_options = ["(все запуски)"] + [
            f"{j['id'][:8]} · {', '.join(j.get('okveds') or [])} · {j['status']}"
            for j in recent_jobs
        ]
        job_choice = st.selectbox("Запуск Hunter", options=job_options, index=0)
        if job_choice != "(все запуски)":
            idx = job_options.index(job_choice) - 1
            st.session_state["inbox_filter_source_run_id"] = recent_jobs[idx]["id"]
        elif st.session_state.get("inbox_filter_source_run_id"):
            # Если пользователь руками вернул на "(все)" — сбрасываем подписанный фильтр.
            st.session_state["inbox_filter_source_run_id"] = None

        # Квота email-канала. Считаем только email-отправки за UTC-сутки,
        # manual-отправки сюда не попадают (как и в outreach/runner). Это
        # информационный блок — кнопку «Отметить отправлено» не блокирует,
        # потому что она шлёт через manual-канал и квоту не тратит.
        try:
            quota_info = _api_get("/leads/_email-quota")
            q_daily = quota_info.get("daily_quota", 0)
            q_sent = quota_info.get("sent_today", 0)
            q_remaining = quota_info.get("remaining", 0)
            if q_daily > 0:
                st.divider()
                if q_remaining == 0:
                    st.error(
                        f"📧 Сегодня отправлено: {q_sent}/{q_daily} — "
                        f"квота исчерпана"
                    )
                elif q_remaining <= max(1, q_daily // 5):
                    st.warning(f"📧 Сегодня отправлено: {q_sent}/{q_daily}")
                else:
                    st.info(f"📧 Сегодня отправлено: {q_sent}/{q_daily}")
        except httpx.HTTPError:
            pass

        st.caption(f"API: `{API_BASE}`")

    params: dict[str, Any] = {"limit": 500, "min_score": min_score}
    if selected_region_kladr:
        params["region_kladr"] = selected_region_kladr

    active_filter = st.session_state.get("inbox_filter_source_run_id")
    if active_filter:
        with st.sidebar:
            st.info(f"Фильтр по запуску Hunter: `{active_filter[:8]}`")
            if st.button("Сбросить фильтр запуска"):
                st.session_state["inbox_filter_source_run_id"] = None
                st.rerun()
        params["source_run_id"] = active_filter

    # quick_view стадии задают конкретный stage-фильтр (если не «Все»)
    active_replies_stages = {
        "replied_hot", "replied_warm", "demo_viewed", "meeting_requested",
    }
    if quick_view == "Готовые к отправке":
        params["stage"] = "qualified"
    elif quick_view == "Отправленные":
        params["stage"] = "sent"
    elif quick_view == "Только черновики":
        params["stage"] = "pitched"
    elif quick_view == "Активные ответы":
        # Backend принимает один stage за запрос — мультистадийный фильтр
        # делаем пост-фильтрацией ниже. Запрос идёт без stage-параметра.
        pass
    elif quick_view == "Briefed (горячие)":
        params["stage"] = "briefed"
    elif quick_view == "Under-qualified":
        params["stage"] = "under_qualified"
    elif stage_filter != "(любая)":
        params["stage"] = stage_filter
    if okved_filter.strip():
        params["okved"] = okved_filter.strip()
    if is_reseller_only:
        params["is_potential_reseller"] = "true"

    data = _api_get("/leads", params=params)
    items = data.get("items", [])
    if quick_view == "Активные ответы":
        items = [it for it in items if it["stage"] in active_replies_stages]

    # ─── метрики критерия остановки (см. feedback_build_principles.md) ───
    st.markdown("### Воронка по стадиям")
    stage_counts: dict[str, int] = defaultdict(int)
    for it in items:
        stage_counts[it["stage"]] += 1

    cols = st.columns(6)
    cols[0].metric("Всего", data.get("total", 0))
    cols[1].metric("ENRICHED", stage_counts.get("enriched", 0))
    cols[2].metric("QUALIFIED", stage_counts.get("qualified", 0))
    cols[3].metric("SENT", stage_counts.get("sent", 0))
    cols[4].metric("DEMO_VIEWED", stage_counts.get("demo_viewed", 0))
    cols[5].metric("MEETING", stage_counts.get("meeting_requested", 0))

    # Воронка ответов — что прилетело обратно от клиентов. Полезно потому,
    # что в основной таблице эти лиды легко теряются среди 200+ ENRICHED.
    st.markdown("#### Воронка ответов")
    rcols = st.columns(6)
    rcols[0].metric("🔥 HOT", stage_counts.get("replied_hot", 0))
    rcols[1].metric("🟡 WARM", stage_counts.get("replied_warm", 0))
    rcols[2].metric("🧮 DEMO", stage_counts.get("demo_viewed", 0))
    rcols[3].metric("🤝 MEETING", stage_counts.get("meeting_requested", 0))
    rcols[4].metric("🩺 BRIEFED", stage_counts.get("briefed", 0))
    rcols[5].metric("🏆 WON", stage_counts.get("won", 0))

    # Быстрый список «кто к нам уже отвечал» — кнопка сразу открывает карточку
    # лида. Альтернатива клику по строке таблицы (которую легко промахнуть
    # на 200+ строках). Показываем только лидов с реальной активностью.
    active_replies_stages_for_quick = {
        "replied_hot", "replied_warm", "demo_viewed", "meeting_requested", "won",
    }
    active_items = [
        it for it in items if it["stage"] in active_replies_stages_for_quick
    ]
    if active_items:
        st.markdown("**Активные ответы — открыть карточку:**")
        # Группируем по 3 в ряд
        for i in range(0, len(active_items), 3):
            row_cols = st.columns(3)
            for j, it in enumerate(active_items[i : i + 3]):
                stage_emoji = {
                    "replied_hot": "🔥", "replied_warm": "🟡",
                    "demo_viewed": "🧮", "meeting_requested": "🤝",
                    "won": "🏆",
                }.get(it["stage"], "•")
                with row_cols[j]:
                    label = (
                        f"{stage_emoji} {it['name'][:40]} "
                        f"({it['stage']})"
                    )
                    if st.button(
                        label, key=f"open_quick_{it['inn']}",
                        use_container_width=True,
                    ):
                        st.session_state["selected_inn"] = it["inn"]
                        st.rerun()

    # Реальные числа stop-criteria. Принцип:
    # 100 outreach без перехода → менять оффер.
    # Метрики считаются по items текущего фильтра — не глобально, потому что
    # пользователю важно «что в моей текущей сегментации происходит».
    sent_total = stage_counts.get("sent", 0)
    demo_total = (
        stage_counts.get("demo_viewed", 0)
        + stage_counts.get("meeting_requested", 0)
        + stage_counts.get("won", 0)
    )
    meet_total = (
        stage_counts.get("meeting_requested", 0)
        + stage_counts.get("won", 0)
    )
    won_total = stage_counts.get("won", 0)

    st.markdown("#### Критерии остановки")
    sc_cols = st.columns(4)
    sc_cols[0].metric(
        "100 outreach → переходов",
        f"{demo_total}/{sent_total}",
        help="Если 100+ отправок и нет демо — оффер слабый, не код",
        delta=("⚠️ менять оффер" if sent_total >= 100 and demo_total == 0 else None),
        delta_color="inverse",
    )
    sc_cols[1].metric(
        "20 переходов → 'обсудим'",
        f"{meet_total}/{demo_total}",
        help="20+ просмотров калькулятора без 'обсудим' → проблема в форме/калькуляторе",
        delta=("⚠️ форма" if demo_total >= 20 and meet_total == 0 else None),
        delta_color="inverse",
    )
    sc_cols[2].metric(
        "10 'обсудим' → сделки",
        f"{won_total}/{meet_total}",
        help="10+ обсуждений без сделки → проблема в ROI/демо",
        delta=("⚠️ ROI/демо" if meet_total >= 10 and won_total == 0 else None),
        delta_color="inverse",
    )
    pending_count = stage_counts.get("pending_review", 0)
    sc_cols[3].metric(
        "Требуют внимания",
        pending_count,
        help="Лиды в PENDING_REVIEW — Replies-агент не уверен, ждёт подтверждения",
    )

    if not items:
        st.info("По текущим фильтрам ничего не найдено.")
        return

    # ─── таблица лидов ───
    df = pd.DataFrame(items)
    show_cols = [
        "inn", "name", "stage", "fio_director", "phone", "email", "website",
        "region_name", "okved_main", "score", "max_possible_score", "updated_at",
        "weights_version", "is_potential_reseller", "revenue_rub", "employees",
    ]
    df_view = df[[c for c in show_cols if c in df.columns]].copy()
    # Сортировка: свежие действия сверху (updated_at desc), при равенстве — score.
    # Раньше было только по score — лиды с реальной активностью (replied_hot
    # и т.п.) терялись на дне, потому что score у них обычный.
    if "updated_at" in df_view.columns:
        df_view = df_view.sort_values(
            ["updated_at", "score"], ascending=[False, False]
        )
    else:
        df_view = df_view.sort_values("score", ascending=False)

    st.markdown("### Лиды")
    selected = st.dataframe(
        df_view,
        use_container_width=True,
        hide_index=True,
        on_select="rerun",
        selection_mode="single-row",
        column_config={
            # website хранится как https://домен — показываем кликабельным,
            # в ячейке только домен (display_text вытаскивает его регуляркой).
            "website": st.column_config.LinkColumn(
                "website",
                display_text=r"https?://(.*)",
            ),
        },
    )

    sel_rows = selected.selection.get("rows", []) if hasattr(selected, "selection") else []

    # Сохраняем выбранный ИНН в session_state, чтобы он переживал st.rerun()
    # после Сохранить/Перегенерировать/Отправить. Иначе Streamlit сбрасывает
    # selection в st.dataframe и пользователь теряет лид, который только
    # что правил.
    inns_in_view = set(df_view["inn"].tolist())
    if sel_rows:
        # Новый клик — берём из таблицы и фиксируем в state.
        active_inn = df_view.iloc[sel_rows[0]]["inn"]
        st.session_state["selected_inn"] = active_inn
    elif st.session_state.get("selected_inn") in inns_in_view:
        # Selection сбросилась после rerun, но ИНН в state ещё в текущей
        # выдаче — продолжаем показывать его детали.
        active_inn = st.session_state["selected_inn"]
    else:
        # Либо ничего не выбрано, либо state-ИНН выпал из фильтра (поменяли
        # quick_view или min_score).
        if st.session_state.get("selected_inn"):
            del st.session_state["selected_inn"]
        st.caption("👆 Выбери строку, чтобы увидеть «Почему?» / pitch / digital-следы.")
        return

    active_name = df_view[df_view["inn"] == active_inn]["name"].iloc[0]

    # Якорь, чтобы можно было скроллнуть страницу к карточке после клика.
    # Streamlit пока не умеет нативно scroll-to, но HTML-якорь работает,
    # если открывать ссылку с #lead-details.
    st.markdown('<div id="lead-details"></div>', unsafe_allow_html=True)

    # Заметная шапка-сводка по выбранному лиду — чтобы при клике сразу было
    # видно, кого открыли (без скролла к expander'ам).
    selected_row = next(
        (it for it in items if it["inn"] == active_inn), None
    )
    if selected_row:
        stage_emoji = {
            "replied_hot": "🔥", "replied_warm": "🟡", "demo_viewed": "🧮",
            "meeting_requested": "🤝", "won": "🏆", "lost": "👋",
            "unsubscribed": "🚫", "pending_review": "🔔",
            "sent": "📤", "pitched": "📩", "qualified": "✅",
            "briefed": "🩺", "under_qualified": "⏸️",
        }.get(selected_row["stage"], "•")
        st.success(
            f"**{stage_emoji} {selected_row['name']}** — "
            f"`ИНН {selected_row['inn']}` · стадия **{selected_row['stage']}** · "
            f"директор: {selected_row.get('fio_director') or '—'} · "
            f"телефон: {selected_row.get('phone') or '—'} · "
            f"email: {selected_row.get('email') or '—'}"
        )

        # ── Briefing summary (Sprint 5) ──────────────────────────────────
        # Если Briefer уже отработал по этому лиду — показываем одну строку
        # «Рекомендовано: X. Основная боль: Y» прямо в шапке, чтобы не
        # листать карточку перед звонком. Тянем enrichment через
        # /digital-footprint (он уже кэшируется st.cache_data TTL=15).
        try:
            footprint = _api_get(f"/leads/{selected_row['inn']}/digital-footprint")
            briefer_verdict = (footprint.get("enrichment") or {}).get("briefer_verdict")
        except httpx.HTTPError:
            briefer_verdict = None
        if briefer_verdict:
            score = briefer_verdict.get("score")
            urgency = briefer_verdict.get("urgency", "low")
            urgency_emoji = {"high": "🔴", "medium": "🟠", "low": "🟢"}.get(urgency, "•")
            summary = briefer_verdict.get("briefing_summary", "")
            key_pains = briefer_verdict.get("key_pains") or []
            pains_inline = " · ".join(key_pains[:3]) if key_pains else "—"
            st.info(
                f"🩺 **Briefer:** {summary} · {urgency_emoji} urgency={urgency} · score={score}/10\n\n"
                f"Боли: {pains_inline}"
            )

        # ── Site Reality Check (Sprint 15) ────────────────────────────────
        # Если Reality Check отработал по этому лиду — показываем блок
        # «Деятельность по сайту + Соответствие нише + Тип организации».
        # Рендерим для ВСЕХ стадий, не только карантина — это контекст для
        # менеджера в любом случае (полезен в DISCOVERED тоже).
        site_reality = (footprint.get("enrichment") or {}).get("site_reality") or {} if "footprint" in dir() else {}
        if site_reality and site_reality.get("site_summary"):
            with st.expander("🌐 Site Reality Check", expanded=False):
                st.markdown(f"**Деятельность по сайту:**\n\n{site_reality['site_summary']}")

                nt = site_reality.get("network_type")
                if nt == "branch":
                    branch = site_reality.get("branch_of_name") or "крупной сети"
                    st.markdown(f"🌿 **Филиал** сети «{branch}»")
                elif nt == "hq":
                    st.markdown("🏢 **Головной офис / самостоятельная компания**")
                elif nt == "independent":
                    st.markdown("🏪 **Независимая компания**")

                is_matched = site_reality.get("is_matched")
                conf = site_reality.get("confidence", 0.0) or 0.0
                if is_matched is True:
                    st.markdown(f"✅ **Соответствие нише:** matched ({conf:.2f})")
                elif is_matched is False and conf >= 0.7:
                    st.markdown(f"❌ **Соответствие нише:** mismatch ({conf:.2f}) — REALITY_CHECK_FAILED")
                elif is_matched is False:
                    st.markdown(f"⚠️ **Соответствие нише:** low confidence ({conf:.2f}) — ручная проверка")

                evidence = site_reality.get("evidence") or []
                if evidence:
                    st.markdown("**Цитаты с сайта:**")
                    for q in evidence[:3]:
                        st.markdown(f'- _"{q}"_')

                # Footer: skip_reason / prompt_version dlya debug
                skip_reason = site_reality.get("skip_reason")
                if skip_reason:
                    st.caption(f"⚙️ skip_reason: `{skip_reason}` · prompt: `{site_reality.get('prompt_version', '—')}`")

        # ── Карантин low_contact_quality (Sprint 14) ──────────────────────
        # Лид найден, но email мусорный (info@) — Hunter положил его в карантин,
        # вместо того чтобы сохранить как DISCOVERED. Менеджер вручную решает:
        # подтвердить (с выбором лучшего email из найденных кандидатов) или
        # отбросить. enrichment.contact_search тянем из footprint (он выше уже
        # дочитан через /digital-footprint — /leads его не отдаёт).
        if selected_row["stage"] == "low_contact_quality":
            q_inn = selected_row["inn"]
            contact_search = (
                (footprint.get("enrichment") or {}).get("contact_search") or {}
            ) if "footprint" in dir() else {}
            st.warning(
                f"🔒 **Карантин low_contact_quality** · "
                f"email: `{selected_row.get('email') or '—'}` · "
                f"класс: `{contact_search.get('chosen_email_class') or '—'}` · "
                f"источник: `{contact_search.get('email_source') or '—'}` · "
                f"публичный провайдер: "
                f"{'да' if contact_search.get('is_public_provider') else 'нет'}"
            )
            # Плоский список всех найденных кандидатов из email_classified.
            classified = contact_search.get("email_classified") or {}
            candidates = sorted(
                {e for lst in classified.values() for e in (lst or [])}
            )
            chosen_email = None
            if candidates:
                chosen_email = st.selectbox(
                    "Выбрать email при подтверждении",
                    options=candidates,
                    key=f"promote_email_{q_inn}",
                )
            else:
                st.caption(
                    "Кандидатов из contact_search нет — подтвердим с текущим email."
                )

            col_promote, col_reject = st.columns(2)
            with col_promote:
                if st.button(
                    "✅ Подтвердить → DISCOVERED",
                    key=f"promote_ok_{q_inn}",
                    type="primary",
                    use_container_width=True,
                ):
                    body: dict[str, Any] = {"to_stage": "discovered"}
                    if chosen_email:
                        body["chosen_email"] = chosen_email
                    try:
                        _api_post(f"/leads/{q_inn}/promote", body)
                        st.cache_data.clear()
                        st.success("Лид выведен из карантина → DISCOVERED")
                        st.rerun()
                    except httpx.HTTPError as e:
                        st.error(f"Не удалось подтвердить: {e}")
            with col_reject:
                if st.button(
                    "🗑 Отбросить",
                    key=f"promote_reject_{q_inn}",
                    use_container_width=True,
                ):
                    try:
                        _api_post(
                            f"/leads/{q_inn}/promote",
                            {"to_stage": "rejected_by_icp"},
                        )
                        st.cache_data.clear()
                        st.success("Лид отброшен → REJECTED_BY_ICP")
                        st.rerun()
                    except httpx.HTTPError as e:
                        st.error(f"Не удалось отбросить: {e}")

        # ── Карантин reality_check_failed (Sprint 15) ─────────────────────
        # Лид найден с валидным контактом, но сайт не соответствует niche-пресету
        # (confidence ≥ 0.7). Менеджер решает: подтвердить (вывести в DISCOVERED)
        # или отбросить. Кнопка Promote использует тот же endpoint что Sprint 14.
        if selected_row["stage"] == "reality_check_failed":
            q_inn = selected_row["inn"]
            sr_block = (footprint.get("enrichment") or {}).get("site_reality") or {} if "footprint" in dir() else {}
            st.warning(
                f"🔒 **Карантин reality_check_failed** · "
                f"is_matched: `{sr_block.get('is_matched')}` · "
                f"confidence: `{(sr_block.get('confidence') or 0.0):.2f}` · "
                f"network: `{sr_block.get('network_type') or '—'}`"
            )
            st.caption(
                "Сайт не соответствует нише пресета по семантическому анализу. "
                "Если менеджер не согласен — подтвердить через Promote."
            )

            col_promote, col_reject = st.columns(2)
            with col_promote:
                if st.button(
                    "✅ Подтвердить → DISCOVERED",
                    key=f"promote_reality_ok_{q_inn}",
                    type="primary",
                    use_container_width=True,
                ):
                    try:
                        _api_post(f"/leads/{q_inn}/promote", {"to_stage": "discovered"})
                        st.cache_data.clear()
                        st.success("Лид выведен из карантина → DISCOVERED")
                        st.rerun()
                    except httpx.HTTPError as e:
                        st.error(f"Не удалось подтвердить: {e}")
            with col_reject:
                if st.button(
                    "🗑 Отбросить",
                    key=f"promote_reality_reject_{q_inn}",
                    use_container_width=True,
                ):
                    try:
                        _api_post(
                            f"/leads/{q_inn}/promote",
                            {"to_stage": "rejected_by_icp"},
                        )
                        st.cache_data.clear()
                        st.success("Лид отброшен → REJECTED_BY_ICP")
                        st.rerun()
                    except httpx.HTTPError as e:
                        st.error(f"Не удалось отбросить: {e}")

    # Кнопка для явного «отпустить» лид — иначе он залипает между сменами фильтра.
    # Заголовок имени рендерим здесь, а в render_lead_details он отключён,
    # чтобы не дублировался.
    col_title, col_close = st.columns([5, 1])
    with col_title:
        st.markdown(f"### {active_name} — `{active_inn}`")
    with col_close:
        if st.button("❌ Закрыть", key="close_details", use_container_width=True):
            del st.session_state["selected_inn"]
            st.rerun()

    render_lead_details(active_inn, active_name, show_title=False)


def _render_phone_only_block(inn: str) -> None:
    """Карточка лида, которому нельзя написать — только позвонить.

    Показывает телефоны и мессенджеры из карточки 2ГИС. Если у компании нет
    сайта, это не брак лида, а повод для конкретного оффера — так и пишем.
    Мессенджеры сохраняем в БД, но пишем в них руками: авторассылка в
    WhatsApp/Telegram отвергнута (бан аккаунта, одобрение шаблонов Meta).
    """
    try:
        blob = (
            ((_api_get(f"/leads/{inn}/digital-footprint").get("enrichment") or {})
             .get("contact_search") or {}).get("sources_results") or {}
        ).get("apify_2gis") or {}
    except httpx.HTTPError:
        blob = {}

    st.warning("📞 Только телефон — email не найден, письмо отправить некуда.")
    if blob.get("no_site_opportunity"):
        st.info(
            "⚑ **Сайта нет** — это квалифицирующий признак, а не дефект. "
            "Оффер: сайт + AI-агент, который отвечает клиентам 24/7, знает "
            "услуги и снимает боли. Боль видна ещё до разговора."
        )
    phones = blob.get("phones") or []
    if phones:
        st.write("**Телефоны:** " + ", ".join(phones))
    socials = blob.get("socials") or {}
    if socials:
        st.write("**Мессенджеры (писать руками):** " + ", ".join(
            f"{k}: {v}" for k, v in socials.items()
        ))


def render_lead_details(inn: str, name: str, show_title: bool = True) -> None:
    """3 expander: «Почему?», pitch, сырые digital-следы.

    show_title=False — родительский render_inbox уже отрисовал заголовок
    с кнопкой «❌ Закрыть» и не хочет дубля.
    """
    if show_title:
        st.markdown(f"### {name} — `{inn}`")

    # ─── контактная карточка (всегда сверху) ───
    # Тянем общий список с теми же params, что и render_inbox — st.cache_data
    # отдаст из кэша, отдельный эндпоинт ради 3 полей не делаем.
    try:
        all_items = _api_get(
            "/leads", params={"limit": 500, "min_score": 0}
        ).get("items", [])
        row = next((it for it in all_items if it["inn"] == inn), None)
    except httpx.HTTPError:
        row = None

    if row:
        cols = st.columns(3)
        cols[0].metric("Руководитель", row.get("fio_director") or "—")
        cols[1].metric("Телефон", row.get("phone") or "—")
        cols[2].metric("Email", row.get("email") or "—")

    # ─── PHONE_ONLY: писать некуда, работаем звонком (спека 2026-08-04 §6bis) ───
    if row and row.get("stage") == "phone_only":
        _render_phone_only_block(inn)

    with st.expander("🔍 Почему такой score? (breakdown)", expanded=True):
        try:
            br = _api_get(f"/leads/{inn}/score-breakdown")
        except httpx.HTTPError as e:
            st.error(f"Не удалось получить breakdown: {e}")
            return

        st.metric(
            "Score",
            f"{br['score']} / {br['max_possible']}",
            delta=f"weights_version={br['weights_version']}",
        )

        applied = br.get("applied", [])
        missed = br.get("missed", [])

        col_a, col_b = st.columns(2)
        with col_a:
            st.markdown(f"**Сработавшие сигналы ({len(applied)})**")
            if applied:
                st.dataframe(
                    pd.DataFrame(applied)[["label", "weight", "category"]],
                    hide_index=True, use_container_width=True,
                )
            else:
                st.caption("— ни одного")
        with col_b:
            st.markdown(f"**Пропущенные ({len(missed)}, итого {br['missed_total']})**")
            if missed:
                st.dataframe(
                    pd.DataFrame(missed)[["label", "weight", "category"]],
                    hide_index=True, use_container_width=True,
                )

    with st.expander("📩 Pitch (черновик / готов к отправке)", expanded=True):
        try:
            p = _api_get(f"/leads/{inn}/pitch")
        except httpx.HTTPError as e:
            st.error(f"Не удалось получить pitch: {e}")
            return

        verdict = p.get("pain_verdict")
        if verdict is None:
            st.info(
                "Pain-Mapper по этому лиду ещё не отрабатывал. Жми «🤖 Сгенерировать pitch» — "
                "Researcher должен быть отработан, иначе LLM получит пустой контекст."
            )
            if st.button(
                "🤖 Сгенерировать pitch",
                key=f"gen_pitch_{inn}",
                type="primary",
                use_container_width=True,
                help="Зовёт Pain-Mapper (~$0.01, 30-60 сек). Если у лида ещё нет enrichment "
                     "от Researcher, сгенерируется слабый pitch — лучше сначала прогнать "
                     "Researcher.",
            ):
                try:
                    with st.spinner("Pain-Mapper генерирует pitch… (до 60 сек)"):
                        _api_post(f"/leads/{inn}/pitch/regenerate", {}, timeout=90.0)
                    st.cache_data.clear()
                    st.success("Pitch сгенерирован")
                    st.rerun()
                except httpx.HTTPError as e:
                    st.error(f"Не удалось сгенерировать: {e}")
        else:
            stage = p.get("stage")
            cols = st.columns(4)
            cols[0].metric("Qualified", "✅ да" if verdict.get("is_qualified") else "❌ нет")
            cols[1].metric("Пакет", verdict.get("package") or "—")
            cols[2].metric("Score", verdict.get("score_at_verdict", "—"))
            # Показываем статус черновика: «✏️ Черновик» / «📤 Отправлен»
            if stage == "sent":
                cols[3].metric("Статус", "📤 Отправлен")
            elif verdict.get("subject_edited") or verdict.get("body_edited"):
                cols[3].metric("Статус", "✏️ Отредактирован")
            else:
                cols[3].metric("Статус", "🤖 Сгенерирован")

            if verdict.get("error"):
                st.error(f"LLM-ошибка: {verdict['error']}")
            if verdict.get("pain"):
                st.markdown(f"**Боль:** {verdict['pain']}")
            if verdict.get("rationale"):
                st.caption(f"_Rationale:_ {verdict['rationale']}")

            # ── Выбор варианта (v4) ─────────────────────────────────────
            # Pain-Mapper v4 возвращает список variants: vacancy_focus /
            # pain_focus / soft_pitch. Для лидов на старой версии (v3 и
            # ниже) variants отсутствует — fallback на pitch_subject/body.
            variants = verdict.get("variants") or []
            angle_label = {
                "vacancy_focus": "💼 Вакансии (расширение команды)",
                "pain_focus": "🎯 Боль отрасли",
                "soft_pitch": "🍃 Мягкий тон",
            }
            selected_subject = None
            selected_body = None
            if variants:
                opt_keys = [v.get("angle") for v in variants if v.get("angle")]
                # Если уже было редактирование — фиксируем выбор на 0-м варианте
                # (это и есть исходник для edited-версии).
                default_idx = 0
                chosen_idx = st.radio(
                    "Угол атаки",
                    options=list(range(len(opt_keys))),
                    format_func=lambda i: angle_label.get(opt_keys[i], opt_keys[i]),
                    index=default_idx,
                    horizontal=True,
                    key=f"pitch_angle_{inn}",
                )
                chosen = variants[chosen_idx]
                selected_subject = chosen.get("subject", "")
                selected_body = chosen.get("body", "")

            # Редактируемые поля. Приоритет:
            # edited-версия (если человек уже правил) → выбранный вариант → старый pitch.
            current_subject = (
                verdict.get("subject_edited")
                or selected_subject
                or verdict.get("pitch_subject")
                or ""
            )
            current_body = (
                verdict.get("body_edited")
                or selected_body
                or verdict.get("pitch_body")
                or ""
            )

            edited_subject = st.text_input(
                "Тема", value=current_subject, max_chars=200,
                key=f"pitch_subject_{inn}_{chosen_idx if variants else 0}",
            )
            edited_body = st.text_area(
                "Текст письма", value=current_body, height=220, max_chars=4000,
                key=f"pitch_body_{inn}_{chosen_idx if variants else 0}",
            )

            # Кнопки действий. Disabled, если ничего не сгенерировано или уже отправлено.
            already_sent = stage == "sent"
            col_save, col_regen, col_send, col_send_email = st.columns([1, 1, 1, 1])
            with col_save:
                if st.button(
                    "💾 Сохранить черновик",
                    key=f"save_{inn}",
                    disabled=already_sent or not edited_subject.strip() or not edited_body.strip(),
                    use_container_width=True,
                ):
                    try:
                        _api_put(
                            f"/leads/{inn}/pitch",
                            {"subject": edited_subject, "body": edited_body},
                        )
                        st.cache_data.clear()
                        st.success("Черновик сохранён")
                        st.rerun()
                    except httpx.HTTPError as e:
                        st.error(f"Не удалось сохранить: {e}")
            with col_regen:
                if st.button(
                    "🔄 Перегенерировать",
                    key=f"regen_{inn}",
                    disabled=already_sent,
                    help="Зовёт Pain-Mapper заново (~$0.01). Сбросит выбор варианта, "
                         "edited-версия НЕ затирается.",
                    use_container_width=True,
                ):
                    try:
                        with st.spinner("Pain-Mapper генерирует новый pitch… (до 60 сек)"):
                            # 90 сек — Pain-Mapper зовёт OpenRouter (DeepSeek/Gemini)
                            # с цепочкой fallback'ов; одна модель может думать 30-50 сек.
                            _api_post(f"/leads/{inn}/pitch/regenerate", {}, timeout=90.0)
                        st.cache_data.clear()
                        st.success("Сгенерирован новый pitch")
                        st.rerun()
                    except httpx.HTTPError as e:
                        st.error(f"Не удалось перегенерировать: {e}")
            with col_send:
                if st.button(
                    "📤 Отметить «отправлено»",
                    key=f"send_{inn}",
                    disabled=already_sent,
                    use_container_width=True,
                ):
                    try:
                        _api_post(
                            f"/leads/{inn}/pitch/send", {"channel": "manual"},
                        )
                        st.cache_data.clear()
                        st.success("Помечено как отправленное")
                        st.rerun()
                    except httpx.HTTPError as e:
                        st.error(f"Не удалось отметить: {e}")
            with col_send_email:
                # Двухшаговая отправка: первый клик ставит флаг в session_state,
                # рендерит preview-блок с двумя кнопками. Второй клик
                # «Подтвердить» — реальный POST. Защищает от случайного
                # двойного нажатия и от инцидента с триплет-send.
                confirm_key = f"confirm_send_email_{inn}"
                sending_key = f"sending_email_{inn}"
                if st.button(
                    "📨 Отправить email",
                    key=f"send_email_{inn}",
                    disabled=already_sent or not edited_subject.strip() or not edited_body.strip(),
                    type="primary",
                    use_container_width=True,
                    help="Реальная отправка через UniSender Go на email лида.",
                ):
                    st.session_state[confirm_key] = True

            # Preview-блок confirm — рендерится под колонками, на всю ширину.
            confirm_key = f"confirm_send_email_{inn}"
            sending_key = f"sending_email_{inn}"
            if st.session_state.get(confirm_key) and not already_sent:
                recipient = verdict.get("recipient_email") or ""
                st.warning(
                    f"**Подтвердите отправку через UniSender Go**  \n"
                    f"Получатель: `{recipient or '(email берётся из карточки лида)'}`  \n"
                    f"Тема: «{edited_subject[:80]}…»  \n"
                    f"Канал: `email` (реальная отправка через UniSender API)"
                )
                col_yes, col_no = st.columns([1, 1])
                with col_yes:
                    if st.button(
                        "✅ Подтвердить отправку",
                        key=f"confirm_yes_{inn}",
                        type="primary",
                        disabled=st.session_state.get(sending_key, False),
                        use_container_width=True,
                    ):
                        st.session_state[sending_key] = True
                        try:
                            with st.spinner("Отправка через UniSender Go…"):
                                _api_post(
                                    f"/leads/{inn}/pitch/send",
                                    {"channel": "email"},
                                    timeout=30.0,
                                )
                            st.cache_data.clear()
                            st.success("✅ Письмо отправлено")
                            st.session_state.pop(confirm_key, None)
                            st.session_state.pop(sending_key, None)
                            st.rerun()
                        except httpx.HTTPError as e:
                            st.session_state.pop(sending_key, None)
                            st.error(f"Не удалось отправить: {e}")
                with col_no:
                    if st.button(
                        "❌ Отмена",
                        key=f"confirm_no_{inn}",
                        disabled=st.session_state.get(sending_key, False),
                        use_container_width=True,
                    ):
                        st.session_state.pop(confirm_key, None)
                        st.rerun()

            # Метки времени под строкой кнопок
            if already_sent:
                sent_at = verdict.get("sent_at", "")
                st.caption(f"📤 Отправлено: {sent_at[:19]}")
            elif verdict.get("human_edited_at"):
                st.caption(f"✏️ Отредактировано: {verdict['human_edited_at'][:19]}")

            st.caption(
                f"verdict_at={verdict.get('verdict_at', '')[:19]} · "
                f"pain_mapper={verdict.get('pain_mapper_version')}"
            )

    # ─── Таймлайн событий: outreach + replies ───
    with st.expander("📨 Таймлайн (outreach + ответы)", expanded=True):
        try:
            d = _api_get(f"/leads/{inn}/digital-footprint")
            enr = d.get("enrichment", {})
        except httpx.HTTPError as e:
            st.error(f"Не удалось получить enrichment: {e}")
            return
        audit_subs = enr.get("audit_submissions") or []
        if audit_subs:
            st.caption(f"Источник (последний аудит): {source_badge(audit_subs[-1].get('utm_source'))}")
        _render_timeline(enr)

    with st.expander("🛰 Digital-следы (Researcher)", expanded=False):
        st.json(enr if "enr" in dir() else {})


def _render_timeline(enrichment: dict[str, Any]) -> None:
    """Объединённый таймлайн: outreach_log + replies + roi_submissions + stage_overrides.

    Сортируем по времени, у каждого события свой иконка-маркер. Помогает
    одним взглядом понять «что было с лидом за последнюю неделю».
    """
    events: list[tuple[str, str, str]] = []  # (ts, icon+title, details)

    for entry in enrichment.get("outreach_log") or []:
        ts = entry.get("sent_at", "")
        status = entry.get("status", "")
        icon = {"sent": "📤", "retry": "⏳", "permanent_failure": "❌"}.get(status, "•")
        title = f"{icon} Outreach [{entry.get('channel')}] — {status}"
        details = (
            f"attempt {entry.get('attempt_no')}, "
            f"subject={entry.get('subject', '')[:60]}"
            + (f" ({entry.get('error')})" if entry.get('error') else "")
        )
        events.append((ts, title, details))

    for r in enrichment.get("replies") or []:
        ts = r.get("received_at", "")
        cls = r.get("final_class", "?")
        icon = {"REPLIED_HOT": "🔥", "REPLIED_WARM": "🟡", "LOST": "👋",
                "UNSUBSCRIBED": "🚫", "PENDING_REVIEW": "🔔"}.get(cls, "💬")
        title = f"{icon} Ответ — {cls}"
        details = (
            f"reason={r.get('reason_code')}, conf={r.get('confidence', 0):.2f}, "
            f"summary={r.get('summary_ru', '')[:120]}"
        )
        if r.get("critic_used"):
            details += f" · критик={'✅' if r.get('critic_confirmed') else '❌'}"
        events.append((ts, title, details))

    for sub in enrichment.get("roi_submissions") or []:
        ts = sub.get("submitted_at", "")
        title = "🧮 ROI-калькулятор"
        details = (
            f"wants_meeting={sub.get('wants_meeting')}, "
            f"computed_roi_rub={sub.get('computed_roi_rub')}"
        )
        events.append((ts, title, details))

    for ov in enrichment.get("stage_overrides") or []:
        ts = ov.get("at", "")
        title = f"✋ Ручной перевод: {ov.get('from_stage')} → {ov.get('to_stage')}"
        details = ov.get("note") or "(без примечания)"
        events.append((ts, title, details))

    for pr in enrichment.get("promotions") or []:
        ts = pr.get("at", "")
        title = f"🔓 Вывод из карантина: {pr.get('from_stage')} → {pr.get('to_stage')}"
        details = (
            f"chosen_email={pr['chosen_email']}" if pr.get("chosen_email")
            else "(email не менялся)"
        )
        events.append((ts, title, details))

    if not events:
        st.caption("Пока ничего не происходило.")
        return

    events.sort(key=lambda e: e[0], reverse=True)
    for ts, title, details in events:
        st.markdown(f"**{ts[:19]}** · {title}")
        st.caption(details)


def render_pending_review() -> None:
    """Вкладка «🔔 Требует внимания» — Replies-агент пометил ответ как PENDING_REVIEW.

    Менеджер открывает карточку, читает текст ответа, выбирает стадию руками.
    """
    st.subheader("🔔 Лиды, требующие подтверждения")
    st.caption(
        "Replies-агент вернул PENDING_REVIEW: либо confidence < 0.8, "
        "либо агент-критик отклонил автоматический UNSUBSCRIBED. "
        "Подтвердите вручную, чтобы лид пошёл дальше."
    )

    try:
        data = _api_get("/leads", params={"stage": "pending_review", "limit": 200, "min_score": 0})
    except httpx.HTTPError as e:
        st.error(f"Не удалось получить лидов: {e}")
        return

    items = data.get("items", [])
    if not items:
        st.success("✅ Нет лидов, ожидающих подтверждения.")
        return

    st.metric("Ждут подтверждения", len(items))

    for it in items:
        inn = it["inn"]
        with st.container(border=True):
            st.markdown(f"### {it['name']} — `{inn}`")
            cols = st.columns([2, 1, 1])
            cols[0].metric("Стадия", it["stage"])
            cols[1].metric("Score", f"{it['score']}/{it['max_possible_score']}")
            cols[2].metric("ОКВЭД", it.get("okved_main") or "—")

            try:
                d = _api_get(f"/leads/{inn}/digital-footprint")
                replies = (d.get("enrichment") or {}).get("replies") or []
            except httpx.HTTPError:
                replies = []

            last_reply = next((r for r in reversed(replies) if r.get("final_class") == "PENDING_REVIEW"), None)
            if last_reply:
                st.markdown(f"**Текст ответа клиента:**")
                st.info(last_reply.get("text", "(пусто)"))
                st.caption(
                    f"Изначально классификатор предложил: "
                    f"`{last_reply.get('reason_code')}` · "
                    f"confidence={last_reply.get('confidence', 0):.2f} · "
                    f"summary: {last_reply.get('summary_ru', '')}"
                )
                if last_reply.get("critic_used"):
                    cr = "подтвердил" if last_reply.get("critic_confirmed") else "отклонил"
                    st.caption(f"Агент-критик {cr} автоматический UNSUBSCRIBED.")

            # Кнопки решения
            st.markdown("**Подтвердить стадию:**")
            decision_cols = st.columns(5)
            decisions = [
                ("🔥 HOT", "replied_hot"),
                ("🟡 WARM", "replied_warm"),
                ("👋 LOST", "lost"),
                ("🚫 UNSUB", "unsubscribed"),
                ("🏆 WON", "won"),
            ]
            for i, (label, target_stage) in enumerate(decisions):
                with decision_cols[i]:
                    if st.button(label, key=f"override_{inn}_{target_stage}", use_container_width=True):
                        try:
                            _api_post(
                                f"/leads/{inn}/stage",
                                {"new_stage": target_stage, "note": "manual override from PENDING_REVIEW"},
                            )
                            st.cache_data.clear()
                            st.success(f"Лид → {target_stage}")
                            st.rerun()
                        except httpx.HTTPError as e:
                            st.error(f"Не удалось: {e}")


def render_weights_tuner() -> None:
    """Тюнинг весов на лету. POST /leads/_scoring-preview."""
    st.subheader("⚖️ Тюнинг весов (превью, в БД не пишется)")

    try:
        signals_payload = _api_get("/leads/_signals")
    except httpx.HTTPError as e:
        st.error(f"Не получил сигналы: {e}")
        return

    signals = signals_payload["signals"]
    st.caption(
        f"Активная конфигурация: `{signals_payload['weights_version']}`. "
        "Слайдеры ниже — превью; чтобы зафиксировать новую версию, надо "
        "добавить `SIGNALS_V3` в `scoring_config.py`."
    )

    # ─── слайдеры весов ───
    st.markdown("#### Веса по сигналам")
    overrides: dict[str, int] = {}
    by_cat: dict[str, list[dict]] = defaultdict(list)
    for s in signals:
        by_cat[s["category"]].append(s)

    for category, group in by_cat.items():
        st.markdown(f"**{category}**")
        cols = st.columns(min(len(group), 3))
        for i, s in enumerate(group):
            with cols[i % 3]:
                new_val = st.slider(
                    s["label"],
                    min_value=0, max_value=50,
                    value=int(s["weight"]),
                    step=1, key=f"w_{s['key']}",
                )
                overrides[s["key"]] = new_val

    top_n = st.number_input("Сколько лидов показать", 5, 200, 30)

    if st.button("Применить и пересчитать", type="primary"):
        try:
            preview = _api_post(
                "/leads/_scoring-preview",
                {"weights_override": overrides, "top_n": int(top_n)},
            )
        except httpx.HTTPError as e:
            st.error(f"Preview упал: {e}")
            return

        items = preview.get("items", [])
        if not items:
            st.warning("Нет ENRICHED-лидов для пересчёта.")
            return

        df = pd.DataFrame(items)
        df = df[["inn", "name", "okved_main", "score_current", "score_preview", "delta"]]

        st.markdown(f"#### Топ-{len(df)} лидов с новыми весами")
        st.dataframe(
            df,
            use_container_width=True,
            hide_index=True,
            column_config={
                "delta": st.column_config.NumberColumn(
                    "Δ score", format="%+d", help="preview - current",
                ),
            },
        )

        weights_changed = {
            k: v for k, v in preview.get("weights_used", {}).items()
            if v != next((s["weight"] for s in signals if s["key"] == k), v)
        }
        if weights_changed:
            st.caption(f"Изменены веса: {weights_changed}")


@st.fragment(run_every="2s")
def render_hunter_progress(active_id: str) -> None:
    """Зона прогресса Hunter-запуска. Авто-обновляется каждые 2с
    через нативный st.fragment — без перезагрузки всей страницы.
    """
    job = _api_get(f"/hunter/jobs/{active_id}")
    if not job:
        return

    stats = job.get("stats") or {}
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Найдено", stats.get("fetched", 0))
    c2.metric("Прошли ICP", stats.get("accepted", 0))
    c3.metric("Отсеяно", stats.get("rejected_by_icp", 0))
    c4.metric("Уже в работе", stats.get("already_contacted_skipped", 0))
    c5.metric("Ошибок", stats.get("errors", 0))

    reasons = stats.get("rejection_reasons") or {}
    if reasons:
        with st.expander("Топ причин отсева"):
            for k, v in sorted(reasons.items(), key=lambda kv: kv[1], reverse=True)[:10]:
                st.write(f"- **{k}**: {v}")

    # ── Метрики обогащения контактов (Sprint 14) ──
    e1, e2, e3 = st.columns(3)
    e1.metric("Без email (drop)", stats.get("no_email_skipped", 0))
    e2.metric("Карантин info@", stats.get("low_contact_quality", 0))
    e3.metric("Perplexity вызовов", stats.get("perplexity_calls", 0))

    no_email_reasons = stats.get("no_email_reasons") or {}
    if no_email_reasons:
        with st.expander("Причины отсутствия email"):
            for k, v in sorted(no_email_reasons.items(), key=lambda kv: kv[1], reverse=True):
                st.write(f"- **{k}**: {v}")

    # ── Метрики Apify (спека 2026-08-04) ──
    a1, a2, a3, a4 = st.columns(4)
    a1.metric("Apify: батчей", stats.get("apify_batches", 0))
    a2.metric("Apify: попаданий", stats.get("apify_matched", 0))
    a3.metric("Потрачено, $", round(float(stats.get("apify_charged_usd", 0) or 0), 3))
    a4.metric("Только телефон", stats.get("phone_only", 0))
    if any(stats.get(k) for k in ("apify_rejected_match", "apify_not_found",
                                  "apify_errors", "apify_skipped_ttl",
                                  "apify_skipped_budget")):
        with st.expander("Apify: детали"):
            st.write(f"- отбито матчингом: **{stats.get('apify_rejected_match', 0)}**")
            st.write(f"- карточка не найдена: **{stats.get('apify_not_found', 0)}**")
            st.write(f"- ошибок батча: **{stats.get('apify_errors', 0)}**")
            st.write(f"- пропущено по TTL: **{stats.get('apify_skipped_ttl', 0)}**")
            st.write(f"- пропущено по лимиту трат: **{stats.get('apify_skipped_budget', 0)}**")

    # ── Метрики Reality Check (Sprint 15): сериализовались, но не выводились ──
    r1, r2, r3 = st.columns(3)
    r1.metric("Reality: проверок", stats.get("site_reality_called", 0))
    r2.metric("Reality: не совпал", stats.get("reality_check_failed_count", 0))
    r3.metric("Филиалов найдено", stats.get("branch_detected_count", 0))

    email_sources = stats.get("email_sources") or {}
    if email_sources:
        with st.expander("Источники найденных email"):
            for k, v in sorted(email_sources.items(), key=lambda kv: kv[1], reverse=True):
                st.write(f"- **{k}**: {v}")

    if job["status"] == "done":
        st.success("Готово")
        # Кнопки «Открыть в Inbox» нет: st.tabs нельзя переключить программно
        # после rerun — кнопка только опустошала экран Hunter. Фильтр по запуску
        # доступен во вкладке Inbox в дропдауне «Запуск Hunter».
        st.caption(
            f"Результаты — во вкладке **📋 Inbox**: выберите в дропдаунe "
            f"«Запуск Hunter» запуск `{active_id[:8]}`."
        )
    elif job["status"] == "failed":
        st.error(f"Запуск упал: {job.get('error_msg') or 'unknown'}")
        if st.button("Закрыть"):
            st.session_state["hunter_active_job_id"] = None
            st.rerun(scope="app")


def render_hunter_maps() -> None:
    """«Найти по картам»: 2ГИС через Apify → очередь разборов (вкладка «🧭 Разборы»)."""
    st.subheader("🗺 Найти по картам (2ГИС)")
    niche = st.text_input("Ниша — как ищут в 2ГИС", "мебель на заказ", key="maps_niche")
    cities_raw = st.text_input("Города через запятую", "Пермь, Екатеринбург, Казань, Челябинск", key="maps_cities")
    per_city = st.slider("Карточек на город", 10, 200, 30, 10, key="maps_per_city")
    countries = {"ru": "Россия", "kz": "Казахстан", "kg": "Кыргызстан", "uz": "Узбекистан", "by": "Беларусь",
                 "am": "Армения", "az": "Азербайджан", "ge": "Грузия", "tj": "Таджикистан"}
    c1, c2, c3 = st.columns(3)
    country = c1.selectbox("Страна", list(countries), format_func=countries.get, key="maps_country")
    labels = {"2gis": "2ГИС", "yandex": "Яндекс Карты"}
    sources = c2.multiselect("Где искать", list(labels), default=["2gis"], format_func=labels.get, key="maps_sources")
    only_site = c3.checkbox("Только с сайтом", True, key="maps_only_site",
                            help="2ГИС отдаёт только компании с сайтом — не платим за «только телефон». "
                                 "У Яндекса такого фильтра нет: карточки без сайта лягут как «только телефон».")
    cities = [c.strip() for c in cities_raw.split(",") if c.strip()]
    est = _api_get("/hunter/maps-estimate", {"cities": len(cities), "per_city": per_city,
                                             "sources": max(len(sources), 1)}) or {}
    st.caption(f"Оценка: до ${est.get('estimate_usd', '?')} · дневной лимит Apify ${est.get('daily_budget_usd', '?')}. "
               "Сети (3+ филиала у 2ГИС) и уже найденные (в том числе в другом справочнике — по сайту) пропускаются.")
    if st.button(f"Найти — до ${est.get('estimate_usd', '?')}", key="maps_go",
                 disabled=not (niche and cities and sources)):
        resp = _api_post("/hunter/maps-jobs", {"niche": niche, "cities": cities, "per_city": per_city,
                                               "sources": sources, "country": country, "only_site": only_site})
        if resp and resp.get("job_id"):
            st.success("Ищу. Результат — во вкладке «🧭 Разборы», раздел «Очередь».")
        else:
            st.error(f"Не запустилось: {resp}")
    jobs = [j for j in (_api_get("/hunter/jobs") or []) if (j.get("params") or {}).get("mode") == "maps"]
    if jobs:
        j = jobs[0]
        s = j.get("stats") or {}
        st.markdown(
            f"**Последний поиск:** {j['params'].get('niche')} · {', '.join(j['params'].get('cities', []))} · "
            f"{j['status']} · {', '.join(labels.get(x, x) for x in j['params'].get('sources', ['2gis']))}"
            f"\n\nНайдено {s.get('found', 0)} · в очередь с сайтом **{s.get('queued_site', 0)}**, "
            f"только телефон {s.get('queued_phone', 0)} · сети {s.get('chain', 0)} · уже были {s.get('duplicates', 0)} · "
            f"потрачено ${s.get('apify_charged_usd', 0)}")
        for e in s.get("errors", []):
            st.warning(e)


def render_hunter() -> None:
    """Таб «Hunter» — запуск поиска лидов из UI."""
    st.title("Hunter — поиск лидов")
    render_hunter_maps()
    st.divider()
    st.caption("Старый поиск по реестру (ОКВЭД → DaData) — ниже, оставлен как был.")

    # --- Форма ---
    col_form, col_history = st.columns([2, 1])

    with col_form:
        st.subheader("Новый запуск")

        presets = _api_get("/hunter/niche-presets") or []
        preset_options = ["— выбрать пресет —"] + [p["label"] for p in presets] + ["Свой набор ОКВЭДов"]
        chosen_label = st.selectbox("Ниша", preset_options, key="hunter_preset_choice")

        # niche_preset_key пробрасываем в /hunter/run, чтобы _process_one знал
        # niche для Site Reality Check (Sprint 15). При "Свой набор" key=None —
        # тогда Hunter авто-выводит niche из ОКВЭДа через niche_key_for_okved.
        niche_preset_key: str | None = None
        if chosen_label == "— выбрать пресет —":
            okveds_input: list[str] = []
        elif chosen_label == "Свой набор ОКВЭДов":
            raw = st.text_input("ОКВЭДы через запятую", placeholder="69.10, 45.20", key="hunter_okveds_raw")
            okveds_input = [s.strip() for s in raw.split(",") if s.strip()]
        else:
            chosen_preset = next(p for p in presets if p["label"] == chosen_label)
            okveds_input = chosen_preset["okveds"]
            niche_preset_key = chosen_preset["key"]
            st.caption(f"ОКВЭДы: {', '.join(okveds_input)} · {chosen_preset['description']}")

        regions = _api_get("/hunter/regions") or []
        region_labels = [f"{r['name']} ({r['federal_district']})" for r in regions]
        region_idx = st.selectbox(
            "Регион",
            options=range(len(regions)),
            format_func=lambda i: region_labels[i] if i < len(region_labels) else "—",
            key="hunter_region_idx",
        )
        region_kladr = regions[region_idx]["kladr_id"] if regions else None

        count = st.number_input(
            "Лидов на ОКВЭД (1–1000)", min_value=1, max_value=1000, value=100, key="hunter_count"
        )
        enrich = st.checkbox("Обогащать через find-party (дороже, но даёт finance + employees)",
                             value=True, key="hunter_enrich")

        running_jobs = _api_get("/hunter/jobs", params={"status": "running", "limit": 1}) or []
        is_running = bool(running_jobs)
        if is_running:
            st.warning(f"Уже идёт запуск: `{running_jobs[0]['id'][:8]}`")
            st.session_state["hunter_active_job_id"] = running_jobs[0]["id"]

        if st.button("Запустить поиск", disabled=is_running or not okveds_input or not region_kladr):
            resp = _api_post("/hunter/run", {
                "okveds": okveds_input,
                "region_kladr": region_kladr,
                "count_per_okved": int(count),
                "enrich": enrich,
                "niche_preset_key": niche_preset_key,
            })
            if resp and "job_id" in resp:
                st.session_state["hunter_active_job_id"] = resp["job_id"]
                st.rerun()

    # --- Зона прогресса (фрагмент авто-обновляется каждые 2с) ---
    active_id = st.session_state.get("hunter_active_job_id")
    if active_id:
        st.divider()
        st.subheader(f"Прогресс запуска `{active_id[:8]}`")
        render_hunter_progress(active_id)

    # --- История ---
    with col_history:
        st.subheader("История")
        jobs = _api_get("/hunter/jobs", params={"limit": 20}) or []
        for j in jobs:
            params = j.get("params", {})
            okveds_str = ", ".join(params.get("okveds", []))
            badge = {"running": "🟡", "done": "🟢", "failed": "🔴"}.get(j["status"], "⚪")
            st.write(f"{badge} `{j['id'][:8]}` · {okveds_str} · {j['status']}")


# ────────────────────────────────────────────────────────────── main

st.set_page_config(page_title="AI-SDR Inbox", page_icon="📋", layout="wide")
st.title("AI Digital Service — Inbox")

render_health_warning()

FOLLOWUP_REASONS = {"opened": "открыл письмо и молчит", "silent": "не открыл письмо"}


def _render_followup(it: dict, fu: dict) -> None:
    """Дожим (этап 3): черновик второго письма — правка и отправка кнопкой Михаила."""
    if fu.get("sent"):
        st.success(f"✉️ Дожим отправлен {fu['sent']['at'][:16].replace('T', ' ')} UTC · «{fu['sent']['subject']}»")
        return
    if not fu:
        return
    why = FOLLOWUP_REASONS.get(fu.get("reason"), "")
    if not fu.get("draft"):
        st.info(f"Дожим: {why} — исполнитель пишет второе письмо, придёт в Telegram.")
        return
    st.markdown(f"---\n### ✉️ Дожим — {why}. Уйдёт ответом в ту же ветку.")
    subj = st.text_input("Тема (уйдёт как «Re: первая тема»)", fu["draft"]["subject"], key=f"fs_{it['id']}")
    text = st.text_area("Текст — можно поправить", fu["draft"]["body"], height=220, key=f"fb_{it['id']}")
    ok = st.checkbox(f"Проверил текст, отправить на {it['email']}", key=f"fok_{it['id']}")
    if st.button("📨 Отправить дожим", key=f"fsend_{it['id']}", disabled=not ok):
        try:
            _api_post(f"/leads/prospects/{it['id']}/send-followup", {"subject": subj, "body": text}, timeout=60.0)
            st.success("Дожим отправлен. Ответ заказчика придёт в Telegram.")
        except httpx.HTTPStatusError as exc:
            detail = exc.response.json().get("detail", exc.response.text)
            reasons = {"followup_already_sent": "дожим уже отправлен", "no_followup_draft": "нет черновика",
                       "no_first_email": "первое письмо ушло не почтой"}
            st.error(f"Не отправлено: {reasons.get(detail, detail)}")


def render_prospects() -> None:
    """Разборы заказчиков от скилла /b2b-kp: резюме, зацепки, выбор захода."""
    st.subheader("Разборы заказчиков")
    data = _api_get("/leads/prospects")
    all_items = (data or {}).get("items", [])
    queued = [it for it in all_items if it["status"] == "queued"]
    items = [it for it in all_items if it["status"] != "queued"]
    if queued:
        with_site = [it for it in queued if it.get("website")]
        with st.expander(f"📥 Очередь из Hunter: {len(queued)} (с сайтом — {len(with_site)}) — "
                         "отметьте строки и нажмите «Разобрать»"):
            only_site = st.checkbox("Только с сайтом", True, key="pq_site")
            shown = with_site if only_site else queued
            rows = [{"Разбор": "⏳ у исполнителя" if (it.get("razbor") or {}).get("research_requested_at") else "",
                     "Компания": it["name"], "Город": it.get("city"), "Сайт": it.get("website"),
                     "Почта": it.get("email"), "Карточка": it.get("summary"),
                     "2ГИС": ((it.get("razbor") or {}).get("card") or {}).get("url")}
                    for it in shown]
            picked = st.dataframe(rows, hide_index=True, width="stretch", key="pq_table",
                                  on_select="rerun", selection_mode="multi-row",
                                  column_config={"Сайт": st.column_config.LinkColumn(),
                                                 "2ГИС": st.column_config.LinkColumn(display_text="открыть")})
            chosen = [shown[i] for i in picked.selection.rows if shown[i].get("website")]
            if st.button(f"Разобрать выбранные ({len(chosen)})", key="pq_go", disabled=not chosen):
                for it in chosen:
                    _api_post(f"/leads/prospects/{it['id']}/research", {})
                st.success(f"Отдано исполнителю: {len(chosen)}. Разбор придёт в Telegram, "
                           "по одной карточке за раз (≈10–15 мин каждая).")
    if not items:
        st.info("Разборов пока нет. Скилл /b2b-kp кладёт их сюда сам.")
        return
    for it in items:
        rz = it.get("razbor") or {}
        with st.expander(f"{it['name']} · {it.get('city') or '—'} · {it['status']}"):
            st.markdown(it.get("summary") or "—")
            for c in it.get("calls") or []:   # итоги звонков Михаила (бот: «итог звонка …»)
                remind = f" · напомнить {_msk(c['remind_at'])}" if c.get("remind_at") else ""
                st.caption(f"📞 {_msk(c['at'])} — {c.get('outcome') or '—'}{remind}")
            # Номер — свой «n» или место в списке (как numbered_hooks в бэкенде; 16.11 KeyError 'n').
            hook_ns = [(h["n"] if isinstance(h.get("n"), int) else i + 1, h)
                       for i, h in enumerate(rz.get("hooks", [])) if isinstance(h, dict)]
            for n, h in hook_ns:
                benefit = f" — {h['benefit']}" if h.get("benefit") else ""
                st.markdown(f"**{n}.** {h.get('title', '')}{benefit}")
            for a in rz.get("approaches", []):
                st.markdown(f"Заход **{a['code']}**: {a.get('first_line', '')}")
            if it.get("choice"):
                st.success(f"Выбрано: зацепки {it['choice']['hooks']}, заход {it['choice']['approach']}")
            letters = it.get("letters") or {}
            if not letters.get("sent"):  # после отправки выбор не меняется
                hooks = st.multiselect("Зацепки", [n for n, _ in hook_ns], key=f"ph_{it['id']}")
                codes = [a["code"] for a in rz.get("approaches", []) if a.get("code")] or ["А"]   # без заходов — «А»
                approach = st.radio("Заход", codes, index=codes.index(rz["recommended"])
                                    if rz.get("recommended") in codes else 0,
                                    horizontal=True, key=f"pa_{it['id']}") if codes else None
                if st.button("Берём в работу", key=f"pc_{it['id']}", disabled=not hooks or not approach):
                    _api_post(f"/leads/prospects/{it['id']}/choice", {"hooks": hooks, "approach": approach})
                    st.success("Выбор сохранён — письмо и КП появятся в этой карточке.")
            if letters:
                sent = letters.get("sent")
                if sent and sent.get("channel"):
                    st.success(f"💬 Отправлено в {sent['channel']} {sent['at'][:16].replace('T', ' ')} UTC "
                               f"({sent.get('to') or '—'}). Ответ придёт вам в мессенджер.")
                elif sent:
                    st.success(f"✉️ Отправлено {sent['at'][:16].replace('T', ' ')} UTC на {sent['to']} · "
                               f"вариант {sent['approach']} · «{sent['subject']}». Ответ заказчика придёт в Telegram.")
                    if it.get("track"):
                        st.markdown(f"**{it['track']}** · время МСК; «открыто ≈» — примерно: "
                                    "почтовики грузят картинки сами или не грузят вовсе")
                    _render_followup(it, letters.get("followup") or {})
                else:
                    st.markdown("---\n### ✉️ Письмо — готово, ждёт вашей отправки")
                for v in [] if sent else letters.get("variants", []):
                    code = v.get("approach")
                    mark = " · рекомендую" if code == letters.get("recommended") else ""
                    st.markdown(f"**Вариант {code}{mark}**")
                    for reason in (letters.get("check") or {}).get(code, []):
                        st.warning(f"Проверка текста: {reason}")
                    subj = st.text_input("Тема", v.get("subject", ""), key=f"ps_{it['id']}_{code}")
                    text = st.text_area("Текст — можно поправить перед отправкой", v.get("body", ""),
                                        height=260, key=f"pl_{it['id']}_{code}")
                    if not it.get("email"):
                        st.caption("Почты в карточке нет — отправьте через мессенджер (блок ниже) или форму на сайте.")
                        continue
                    ok = st.checkbox(f"Проверил текст, отправить на {it['email']}", key=f"pok_{it['id']}_{code}")
                    if st.button(f"📨 Отправить вариант {code}", key=f"psend_{it['id']}_{code}", disabled=not ok):
                        try:
                            _api_post(f"/leads/prospects/{it['id']}/send",
                                      {"approach": code, "subject": subj, "body": text}, timeout=60.0)
                            st.success("Отправлено. Ответ заказчика придёт в Telegram.")
                        except httpx.HTTPStatusError as exc:
                            detail = exc.response.json().get("detail", exc.response.text)
                            reasons = {"already_sent": "уже отправлено", "no_email": "в карточке нет почты"}
                            st.error(f"Не отправлено: {reasons.get(detail, detail)}")
                msg = letters.get("messenger")
                if msg and not sent:
                    for reason in (letters.get("check") or {}).get("мессенджер", []):
                        st.warning(f"Проверка текста сообщения: {reason}")
                    # Шлёт Михаил сам: автоотправка незнакомым — бан WhatsApp, бот Telegram первым не пишет.
                    st.markdown("### 💬 Мессенджер — отправьте со своего телефона")
                    st.code(msg["text_tracked"], language=None)
                    if "http" in msg["text_tracked"]:
                        st.caption("Ссылка в тексте — трекинговая: переход будет виден в строке статуса.")
                    names = {"whatsapp": "WhatsApp", "telegram": "Telegram", "vk": "ВК"}
                    for ch, url in (msg.get("open") or {}).items():
                        c1, c2 = st.columns([1, 1])
                        c1.link_button(f"Открыть {names[ch]}" + (" (текст скопируйте выше)" if ch == "vk" else " с текстом"), url)
                        if c2.button(f"✅ Отправил в {names[ch]}", key=f"pm_{it['id']}_{ch}"):
                            try:
                                _api_post(f"/leads/prospects/{it['id']}/messenger-sent", {"channel": ch})
                                st.success("Отмечено. Обновите страницу — появится строка статуса.")
                            except httpx.HTTPStatusError as exc:
                                st.error(f"Не отмечено: {exc.response.json().get('detail', exc.response.text)}")
                if letters.get("kp_html"):
                    # Не встраиваем: HTML с текстами из чужих сайтов исполнялся бы
                    # с доступом к панели. Скачанный файл открывается отдельно.
                    st.markdown("### 📄 КП")
                    st.download_button("Скачать КП — откроется в браузере", letters["kp_html"],
                                       file_name=f"KP-{it['name']}.html", key=f"pk_{it['id']}")
            elif it.get("choice"):
                st.info("Зацепки выбраны — письмо и КП появятся здесь, как только скилл их напишет.")
            if it.get("razbor_md"):
                with st.popover("Полный разбор"):
                    st.markdown(it["razbor_md"])


def render_inbound() -> None:
    """Входящие холодные заявки (ветка B). Тонкий UI: рендер + вызовы API,
    вся логика переноса — на бэке (/inbound/{id}/qualify)."""
    st.subheader("Входящие холодные заявки")
    spam = (_api_get("/inbound", {"status": "spam"}) or {}).get("items", [])
    if spam:
        with st.expander(f"🚫 Отсеяно как боты: {len(spam)} — проверить, нет ли живых"):
            for it in sorted(spam, key=lambda x: x["created_at"], reverse=True):
                st.markdown(f"{it['created_at'][:16]} · {it.get('name') or '—'} · {it['email'] or '—'} · "
                            f"{(it.get('roi_answers') or {}).get('spam_reason')} · "
                            f"{(it.get('roi_answers') or {}).get('comment') or ''}")
    data = _api_get("/inbound")
    items = data.get("items", [])
    if not items:
        st.info("Нет новых холодных заявок.")
        return
    for it in items:
        roi = it.get("computed_roi_rub")
        roi_label = f"{roi} ₽/мес" if roi is not None else "—"
        utm = it.get("utm") or {}
        # Старые лиды чата писали источник в ключ "source".
        badge = source_badge(utm.get("utm_source") or utm.get("source"))
        with st.expander(
            f"{(it.get('last_activity_at') or it['created_at'])[:10]} · "
            f"{it.get('name') or '—'} · {it['email']} · {it.get('phone') or 'без телефона'} · "
            f"{badge}"
        ):
            answers = it.get("roi_answers") or {}
            if answers.get("need"):
                st.markdown(f"**Что нужно:** {answers['need']}")
            if answers.get("comment"):
                st.markdown(f"**Комментарий:** {answers['comment']}")
            chat = it.get("chat") or []
            if chat:
                st.markdown(f"**Переписка с AI-консультантом** ({len(chat)} сообщ.)")
                for m in chat:
                    with st.chat_message("user" if m.get("role") == "user" else "assistant"):
                        st.markdown(m.get("content", ""))
            if not (answers.get("need") or answers.get("comment") or chat):
                st.caption("Человек ничего не написал — только контакты.")
            rest = {k: v for k, v in answers.items() if k not in ("need", "comment") and v not in ("", None)}
            with st.popover("Анкета ROI и перенос в leads по ИНН"):
                st.caption(f"Ниша: {it.get('niche_type') or '—'} · ROI {roi_label}")
                if rest:
                    st.json(rest)
                inn = st.text_input("ИНН для квалификации", key=f"inn_{it['id']}")
                qualify = st.button("Квалифицировать → leads", key=f"q_{it['id']}")
            if qualify:
                resp = _api_post(
                    f"/inbound/{it['id']}/qualify", {"inn": inn}, timeout=60.0
                )
                if resp.get("status") == "collision":
                    st.warning(
                        f"Лид уже есть, стадия {resp.get('existing_stage')} — "
                        "стадия не откатана."
                    )
                else:
                    st.success(
                        f"Квалифицирован → leads ({resp.get('lead_inn')}), "
                        "стадия BRIEFED, pitch на столе."
                    )


def render_content() -> None:
    """Вкладка пошаговой генерации Instagram-контента."""
    st.subheader("🎨 Контент")

    col1, col2 = st.columns(2)
    with col1:
        rubric = st.selectbox("Рубрика", RUBRICS, key="content_rubric")
    with col2:
        niche = st.selectbox("Ниша", NICHES, key="content_niche")

    if st.button("✍️ Создать текст", use_container_width=True):
        with st.spinner("Генерирую текст..."):
            try:
                data = _api_post("/content/draft/text",
                                 {"rubric": rubric, "niche": niche}, timeout=90.0)
                st.session_state["content_draft_id"] = data["draft_id"]
                st.session_state["content_text"] = data["post_text"]
                st.session_state["content_image_url"] = None
                st.session_state["content_video_url"] = None
            except httpx.HTTPError as e:
                st.error(f"Не удалось создать текст: {e}")

    draft_id = st.session_state.get("content_draft_id")
    if not draft_id:
        return

    st.markdown(f"**Черновик #{draft_id[:8]}** · {rubric} · {niche}")
    st.text_area("Текст поста", st.session_state.get("content_text", ""),
                 height=200, disabled=True, key="content_text_view")

    aspect = st.radio("Формат", ["9:16", "16:9", "1:1"], horizontal=True,
                      key="content_aspect",
                      help="9:16 Reels/сторис · 16:9 сайт · 1:1 лента")

    bcol1, bcol2 = st.columns(2)
    with bcol1:
        if st.button("🖼 Создать картинку", use_container_width=True):
            with st.spinner("Генерирую картинку..."):
                _gen_media("image", draft_id, aspect)
    with bcol2:
        if st.button("🎬 Создать видео", use_container_width=True):
            with st.spinner("Генерирую видео, до 3 минут..."):
                _gen_media("video", draft_id, aspect)

    img_url = st.session_state.get("content_image_url")
    vid_url = st.session_state.get("content_video_url")
    mcol1, mcol2 = st.columns(2)
    with mcol1:
        if img_url:
            st.image(f"{API_BASE}{img_url}", caption="Обложка")
    with mcol2:
        if vid_url:
            st.video(f"{API_BASE}{vid_url}")

    if st.button("🔄 Новый черновик"):
        for k in ("content_draft_id", "content_text", "content_image_url",
                  "content_video_url"):
            st.session_state.pop(k, None)
        st.rerun()


def _gen_media(kind: str, draft_id: str, aspect: str) -> None:
    """Зовёт API картинки/видео, кладёт URL в session_state или показывает ошибку."""
    timeout = 210.0 if kind == "video" else 90.0
    try:
        data = _api_post(f"/content/draft/{draft_id}/{kind}",
                         {"aspect_ratio": aspect}, timeout=timeout)
    except httpx.HTTPError as e:
        st.error(f"Ошибка запроса: {e}")
        return
    if data.get("ok"):
        st.session_state[f"content_{kind}_url"] = data.get(f"{kind}_url")
    else:
        st.warning(f"{'Картинку' if kind == 'image' else 'Видео'} не удалось "
                   f"создать: {data.get('error', '')}. Попробуйте ещё раз.")


def _msk(iso: str | None) -> str:
    """ISO-время из API → «28.10 21:47» по Москве."""
    if not iso:
        return "—"
    try:
        return datetime.fromisoformat(iso).astimezone(ZoneInfo("Europe/Moscow")).strftime("%d.%m %H:%M")
    except ValueError:
        return iso[:16]


def render_chats() -> None:
    """Вкладка «Чаты»: разговоры посетителей с AI-консультантом на сайте."""
    st.subheader("Чаты с сайта")
    try:
        items = _api_get("/chat/sessions", params={"limit": 100}) or []
    except httpx.HTTPError as e:
        st.error(f"Не удалось загрузить чаты: {e}")
        return
    if not items:
        st.info("Пока нет ни одного разговора.")
        return

    table = pd.DataFrame([{
        "Начат (МСК)": _msk(it.get("created_at")),
        "Имя": it.get("name") or "—",
        "Почта": it.get("email") or "—",
        "Телефон": it.get("phone") or "—",
        "Сообщений": it.get("messages", 0),
        "Первый вопрос": it.get("first_question") or "—",
    } for it in items])
    st.dataframe(table, hide_index=True, use_container_width=True)

    labels = {
        it["session_id"]: f"{_msk(it.get('created_at'))} · {it.get('name') or 'Без имени'} · "
                          f"{it.get('email') or it.get('phone') or 'без контактов'}"
        for it in items
    }
    sid = st.selectbox("Открыть переписку", list(labels), format_func=labels.get)
    try:
        history = _api_get(f"/chat/history/{sid}") or []
    except httpx.HTTPError as e:
        st.error(f"Не удалось загрузить переписку: {e}")
        return
    if not history:
        st.caption("В этом разговоре ещё нет сообщений.")
    for m in history:
        with st.chat_message("user" if m.get("role") == "user" else "assistant"):
            st.markdown(m.get("content", ""))


LETTER_STATUS = {"sent": "📤 Отправлено", "bounced": "❌ Не доставлено", "opened": "👁 Открыто ≈",
                 "clicked": "🔗 Перешёл", "replied": "💬 Ответил"}


def render_letters() -> None:
    """Вкладка «✉️ Письма»: все письма заказчикам за период — куда ушло, открыто ли, счётчики (18.11)."""
    st.subheader("Письма заказчикам")
    today = datetime.now(ZoneInfo("Europe/Moscow")).date()
    period = st.radio("Период", ["Сегодня", "7 дней", "30 дней", "Свои даты"], index=1, horizontal=True,
                      key="letters_period")
    if period == "Свои даты":
        picked = st.date_input("С … по", value=(today - timedelta(days=7), today), key="letters_dates")
        if not isinstance(picked, (tuple, list)) or len(picked) != 2:
            st.info("Выберите обе даты.")
            return
        start, end = picked
    else:
        start, end = today - timedelta(days={"Сегодня": 0, "7 дней": 6, "30 дней": 29}[period]), today
    try:
        data = _api_get("/leads/prospects/letters",
                        params={"date_from": start.isoformat(), "date_to": end.isoformat()}) or {}
    except httpx.HTTPError as e:
        st.error(f"Не удалось загрузить письма: {e}")
        return
    t, rows = data.get("totals") or {}, data.get("rows") or []
    sent = t.get("sent", 0)

    def pct(n: int) -> str:
        return f"{round(100 * n / sent)}%" if sent else None

    cols = st.columns(6)
    cols[0].metric("Отправлено", sent, f"первых {t.get('first', 0)} · дожимов {t.get('followup', 0)}",
                   delta_color="off")
    cols[1].metric("Не доставлено", t.get("bounced", 0), pct(t.get("bounced", 0)), delta_color="off")
    cols[2].metric("Открыли ≈", t.get("opened", 0), pct(t.get("opened", 0)), delta_color="off")
    cols[3].metric("Перешли", t.get("clicked", 0), pct(t.get("clicked", 0)), delta_color="off")
    cols[4].metric("Ответили", t.get("replied", 0), pct(t.get("replied", 0)), delta_color="off")
    cols[5].metric("Общие ящики", t.get("shared", 0), pct(t.get("shared", 0)), delta_color="off")
    st.caption("«Открыто ≈» — примерно: почта Apple и Mail.ru иногда грузят картинку сами, а часть программ не "
               "грузит вовсе. Ответы и переходы точные. Во «Входящие» или в спам — видно только в целом по домену "
               "в postmaster.mail.ru. Общий ящик (info@, office@…) часто никто не читает — после такого письма "
               "лучше позвонить." + (f" В мессенджер за период: {t['messenger']}." if t.get("messenger") else ""))
    if not rows:
        st.info("За этот период писем не было.")
        return
    shown = st.multiselect("Статус", list(LETTER_STATUS.values()), key="letters_status",
                           placeholder="все статусы")
    table = pd.DataFrame([{
        "Когда (МСК)": _msk(r["at"]), "Компания": r["company"],
        "Куда": r["to"] + (" · общий ящик" if r.get("shared") else ""),
        "Письмо": r["kind"], "Тема": r["subject"], "Статус": LETTER_STATUS.get(r["status"], r["status"]),
        "Открыто": _msk(r["opened_at"]) if r.get("opened_at") else "",
    } for r in rows])
    if shown:
        table = table[table["Статус"].isin(shown)]
    st.dataframe(table, hide_index=True, use_container_width=True)


def render_assistant() -> None:
    """Вкладка «🤖 Ассистент»: ждут подтверждения, расходы, лента задач с шагами (этап 4)."""
    st.subheader("Ассистент")
    try:
        items = (_api_get("/leads/assistant/tasks", params={"limit": 50}) or {}).get("items", [])
        costs = _api_get("/leads/assistant/costs") or {}
    except httpx.HTTPError as e:
        st.error(f"Не удалось загрузить задачи ассистента: {e}")
        return

    waiting = [t for t in items if t.get("status") == "waiting_approval"]
    st.markdown(f"**Ждут подтверждения: {len(waiting)}**")
    for t in waiting:
        with st.container(border=True):
            st.markdown(f"{_msk(t.get('created_at'))} · {t.get('raw_text')}")
            for step in t.get("plan") or []:
                st.caption(f"• {step.get('tool')} {step.get('args') or ''} — оценка ${step.get('est_usd', 0)}")
            c1, c2 = st.columns(2)
            for col, action, label in ((c1, "approve", "✅ Утверждаю"), (c2, "cancel", "✖️ Отмена")):
                if col.button(label, key=f"asst_{action}_{t['id']}"):
                    try:
                        res = _api_post(f"/leads/assistant/tasks/{t['id']}/{action}", {}, timeout=300)
                        st.success(res.get("reply", "готово"))
                    except httpx.HTTPError as e:
                        st.error(f"Не получилось: {e}")
                    _api_get.clear()

    day, month = costs.get("day", {}), costs.get("month", {})
    st.markdown("**Расходы, $**")
    st.dataframe(pd.DataFrame([
        {"": name, "Сегодня": day.get(key, 0), "Месяц": month.get(key, 0)}
        for name, key in (("Голос ElevenLabs", "voice"),
                          ("Исполнитель (подписка, оценка)", "runner"), ("Apify (карты)", "apify"))
    ] + [{"": "Голос, знаков", "Сегодня": day.get("voice_chars", 0), "Месяц": month.get("voice_chars", 0)}]),
        hide_index=True, use_container_width=True)

    st.markdown("**Задачи**")
    if not items:
        st.info("Задач пока нет — скажите что-нибудь боту.")
        return
    for t in items:
        cost = f" · оценка ${t['cost_usd']:.2f}" if t.get("cost_usd") else ""
        with st.expander(f"{_msk(t.get('created_at'))} · {t.get('status')} · {t.get('raw_text', '')[:80]}{cost}"):
            if t.get("reply"):
                st.markdown(t["reply"])
            try:
                steps = (_api_get(f"/leads/assistant/tasks/{t['id']}") or {}).get("steps", [])
            except httpx.HTTPError as e:
                st.error(f"Шаги не загрузились: {e}")
                continue
            for s in steps:
                st.markdown(f"`{s['n']}. {s['node']}`" + (f" · {s['ms']} мс" if s.get("ms") else "")
                            + (f" · ${s['cost_usd']:.4f}" if s.get("cost_usd") else ""))
                for title, key in (("Input", "input"), ("Reasoning", "reasoning"), ("Tool", "tool_call"),
                                   ("Output", "output"), ("Ошибка", "error")):
                    if s.get(key):
                        st.caption(title)
                        if isinstance(s[key], str):
                            st.text(s[key])
                        else:
                            st.json(s[key], expanded=False)


(tab_inbox, tab_prospects, tab_letters, tab_review, tab_weights, tab_hunter, tab_inbound, tab_chats, tab_content,
 tab_assistant) = st.tabs(
    ["📋 Inbox", "🧭 Разборы", "✉️ Письма", "🔔 Требует внимания", "⚖️ Веса", "🔎 Hunter",
     "📨 Входящие холодные", "💬 Чаты", "🎨 Контент", "🤖 Ассистент"]
)
with tab_inbox:
    render_inbox()
with tab_review:
    render_pending_review()
with tab_weights:
    render_weights_tuner()
with tab_hunter:
    render_hunter()
with tab_inbound:
    render_inbound()
with tab_prospects:
    render_prospects()
with tab_chats:
    render_chats()
with tab_content:
    render_content()
with tab_assistant:
    render_assistant()

with tab_letters:
    render_letters()
