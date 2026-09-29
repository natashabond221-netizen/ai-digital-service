"""
Streamlit-страница «Сценарист / Фабрика контента».

Принцип (см. CLAUDE.md / feedback_thin_ui): ТОНКИЙ КЛИЕНТ. Только HTTP к FastAPI
(/screenwriter/*). Вся логика — генерация, выбор, правка, лирика, запуск — в API.

Запуск:
    streamlit run frontend/screenwriter_app.py
По умолчанию ходит в http://127.0.0.1:8001 (AIDS_API_BASE переопределяет).
"""
from __future__ import annotations

import os
from typing import Any

import httpx
import streamlit as st

API_BASE = os.environ.get("AIDS_API_BASE", "http://127.0.0.1:8001")
# Публичный адрес для ССЫЛОК В БРАУЗЕРЕ (скачивание/плеер): API_BASE может быть
# внутренним docker-именем (backend:8001), которое браузер не резолвит.
PUBLIC_API_BASE = os.environ.get("AIDS_PUBLIC_API_BASE", "https://api.aidigitalservice.ru")
TIMEOUT_S = 15.0
GEN_TIMEOUT_S = 120.0  # генерация сценариев — LLM думает долго

# Режимы Сценариста и их дефолтная ориентация. Копия реестра (тонкий UI не
# импортирует backend). При правке mode_registry.MODES синхронизировать.
MODES = ["sales_reels", "ad_custom", "music_clip", "promo", "cartoon", "short_film"]
ASPECTS = ["9:16", "16:9", "1:1"]


def _post(path: str, body: dict, timeout: float = TIMEOUT_S) -> Any:
    with httpx.Client(timeout=timeout) as c:
        r = c.post(f"{API_BASE}{path}", json=body)
        r.raise_for_status()
        return r.json()


def _patch(path: str, body: dict) -> Any:
    with httpx.Client(timeout=TIMEOUT_S) as c:
        r = c.patch(f"{API_BASE}{path}", json=body)
        r.raise_for_status()
        return r.json()


def _api_get(path: str) -> Any:
    with httpx.Client(timeout=TIMEOUT_S) as c:
        r = c.get(f"{API_BASE}{path}")
        r.raise_for_status()
        return r.json()


def _beats_to_text(beats: list[dict]) -> str:
    """Реплики битов → редактируемый многострочник (одна реплика на строку)."""
    return "\n".join((b.get("line") or "") for b in beats)


def _text_to_beats(beats: list[dict], text: str) -> list[dict]:
    """Возвращает копию битов с обновлёнными line из построчного текста."""
    lines = text.split("\n")
    out = []
    for i, b in enumerate(beats):
        nb = dict(b)
        nb["line"] = lines[i] if i < len(lines) else (b.get("line") or "")
        out.append(nb)
    return out


st.set_page_config(page_title="Сценарист · Фабрика контента", page_icon="🎬")
st.title("🎬 Сценарист")
st.caption(f"API: `{API_BASE}` · тонкий клиент, вся логика в FastAPI")

# ─────────────────────────────── Форма запуска ───────────────────────────────
with st.form("gen"):
    col1, col2 = st.columns(2)
    mode = col1.selectbox("Режим", MODES, index=0)
    aspect = col2.radio("Формат кадра", ASPECTS, index=0, horizontal=True)
    topic = st.text_area("Тема / бриф", placeholder="о чём ролик (любая тема)")
    st.caption("Провайдер медиа (KIE ↔ OpenRouter) — по каналам")
    col_a, col_b, col_c = st.columns(3)
    image_provider = col_a.radio("Кадры", ["kie", "openrouter"], index=0)
    video_provider_platform = col_b.radio("Видео", ["kie", "openrouter"], index=0)
    audio_provider = col_c.radio("Звук", ["kie", "openrouter"], index=0)
    video_model = "wan-2.6"
    if video_provider_platform == "openrouter":
        video_model = st.selectbox(
            "Модель видео", ["wan-2.6", "seedance-1-5-pro"], index=0)
    submitted = st.form_submit_button("Сгенерировать 3 сценария")

# ─────────────────── Промпты агентов: чем кормят Сценариста и Режиссёра ──────
with st.expander("🧠 Промпты агентов (режим: " + mode + ")"):
    st.caption("Только чтение: промпты живут в коде, чтобы правка попадала в git. "
               "Промпт КОНКРЕТНОЙ сцены правится ниже, после раскадровки.")
    try:
        pr = _api_get(f"/screenwriter/prompts?mode={mode}")
    except Exception as e:  # noqa: BLE001
        pr = None
        st.error(f"Не удалось прочитать промпты: {e}")
    if pr:
        m = pr["mode"]
        st.markdown(f"**Формула режима:** {m['formula']}")
        st.markdown(f"**Цель раскадровки:** {m['director_goal']}")
        st.caption(f"Боль из: {m['pain_source']} · кадр {m['default_aspect']} · "
                   f"ориентир {m['default_duration_sec']} с")
        st.text_area("Системный промпт СЦЕНАРИСТА", value=pr["screenwriter_system"],
                     height=200, disabled=True, key="pr_sw")
        st.text_area("Системный промпт РЕЖИССЁРА", value=pr["director_system"],
                     height=260, disabled=True, key="pr_dir")

if submitted and topic.strip():
    with st.spinner("Сценарист пишет 3 варианта…"):
        try:
            res = _post("/screenwriter/scripts",
                        {"mode": mode, "topic": topic, "aspect_ratio": aspect,
                         "image_provider": image_provider,
                         "video_provider_platform": video_provider_platform,
                         "audio_provider": audio_provider,
                         "video_model": video_model},
                        timeout=GEN_TIMEOUT_S)
            st.session_state["sw_group"] = res["variant_group"]
            st.session_state["sw_scripts"] = res["scripts"]
            st.session_state.pop("sw_chosen", None)
        except httpx.HTTPError as e:
            st.error(f"Ошибка генерации: {e}")

# ─────────────────────────────── 3 варианта ──────────────────────────────────
scripts = st.session_state.get("sw_scripts")
if scripts:
    st.subheader("Выбери вариант")
    cols = st.columns(len(scripts))
    for i, (col, sc) in enumerate(zip(cols, scripts)):
        with col:
            st.markdown(f"**{sc['logline']}**")
            st.caption(f"тон: {sc['tone']}")
            for b in sc["beats"]:
                line = f" — «{b['line']}»" if b.get("line") else ""
                st.write(f"{b['index']}. [{b['purpose']}] {b['action']}{line}")
            if st.button("Выбрать", key=f"choose_{i}"):
                try:
                    _post(f"/screenwriter/scripts/{st.session_state['sw_group']}/choose",
                          {"script_id": sc["script_id"]})
                    st.session_state["sw_chosen"] = sc
                except httpx.HTTPError as e:
                    st.error(f"Не удалось выбрать: {e}")

    if st.button("↻ Перегенерировать все"):
        with st.spinner("Новые 3 варианта…"):
            res = _post(f"/screenwriter/scripts/{st.session_state['sw_group']}/regenerate",
                        {"mode": mode, "topic": topic, "aspect_ratio": aspect},
                        timeout=GEN_TIMEOUT_S)
            st.session_state["sw_group"] = res["variant_group"]
            st.session_state["sw_scripts"] = res["scripts"]
            st.session_state.pop("sw_chosen", None)
            st.rerun()

# ─────────────────────── Правка выбранного + запуск ──────────────────────────
chosen = st.session_state.get("sw_chosen")
if chosen:
    st.divider()
    st.subheader("Правка сценария (обязательно доступна вручную)")
    logline = st.text_input("Логлайн", value=chosen["logline"])
    message = st.text_input("Финальный посыл", value=chosen["message"])
    beats_text = st.text_area(
        "Реплики (по одной на строку, в порядке битов)",
        value=_beats_to_text(chosen["beats"]), height=150)

    lyrics_final = None
    if chosen["mode"] == "music_clip":
        st.markdown("**Лирика песни** — правь вручную, «Переписать» заполнит поле")
        default_lyrics = (chosen.get("music_brief") or {}).get("lyrics") or ""
        lyrics_final = st.text_area("Текст песни (в трек Suno)", value=default_lyrics,
                                    height=180, key="sw_lyrics")

    sid = chosen.get("script_id")

    if st.button("💾 Сохранить правки"):
        edits = {"logline": logline, "message": message,
                 "beats": _text_to_beats(chosen["beats"], beats_text)}
        try:
            _patch(f"/screenwriter/scripts/{sid}", {"edits": edits})
            st.success("Правки сохранены (script_edited).")
        except httpx.HTTPError as e:
            st.error(f"Не удалось сохранить: {e}")

    if chosen["mode"] == "music_clip" and st.button("🎵 Зафиксировать лирику"):
        try:
            _post(f"/screenwriter/scripts/{sid}/lyrics",
                  {"lyrics_final": st.session_state.get("sw_lyrics", "")})
            st.success("Лирика зафиксирована (трек сгенерится при запуске).")
        except httpx.HTTPError as e:
            st.error(f"Не удалось зафиксировать лирику: {e}")

    gate = st.checkbox(
        "Показать раскадровку перед генерацией", value=True,
        help="Генерация сцен платная. Сначала Режиссёр раскладывает сценарий "
             "по кадрам, ты смотришь — и только потом запускается генерация.")

    if st.button("🚀 Запустить производство", type="primary"):
        try:
            suffix = "?approve=true" if gate else ""
            res = _post(f"/screenwriter/scripts/{sid}/produce{suffix}", {})
            jid = res.get("job_id")
            st.session_state["produce_job_id"] = jid
            st.session_state["produce_script_id"] = sid
            st.session_state.pop("sw_storyboard", None)
            st.success(f"▶️ Задача запущена: `{jid[:8]}`. Работаю в фоне — "
                       f"нажми «Обновить статус» позже.")
        except httpx.HTTPError as e:
            st.error(f"Не удалось запустить: {e}")

    jid = st.session_state.get("produce_job_id")
    if jid:
        if st.button("🔄 Обновить статус"):
            try:
                job = _api_get(f"/screenwriter/produce-jobs/{jid}")
            except Exception:  # noqa: BLE001
                job = None
            if not job:
                st.warning("Статус недоступен.")
            elif job["status"] == "running":
                st.info("⏳ Ещё идёт…")
            elif job["status"] == "awaiting":
                sb_id = (job.get("stats") or {}).get("storyboard_id")
                st.session_state["sw_storyboard"] = sb_id
                st.info("🎬 Раскадровка готова — посмотри её ниже и утверди.")
            elif job["status"] in ("done", "done_partial"):
                s = job.get("stats") or {}
                ok, total = s.get("scenes_ok", "?"), s.get("scenes_total", "?")
                if job["status"] == "done":
                    st.success(f"✅ Готово. Сцен {ok} из {total}.")
                else:
                    failed = s.get("scenes_failed") or []
                    st.warning(f"⚠️ Готово частично. Сцен {ok} из {total} "
                               f"(не вышли: {failed}).")
                url = job.get("final_video_url")
                if url:
                    # ссылка открывается в БРАУЗЕРЕ → публичный хост, не backend:8001
                    dl = url if url.startswith("http") else f"{PUBLIC_API_BASE}{url}"
                    st.link_button("⬇ Скачать видео", dl)
                    st.video(dl)
                elif job.get("final_video_path"):
                    st.write(f"Файл: `{job['final_video_path']}`")
            elif job["status"] == "failed":
                st.error(f"❌ Упало: {job.get('error_msg') or 'unknown'}")

# ───────────────────────── Раскадровка: смотрим и утверждаем ─────────────────
sb_id = st.session_state.get("sw_storyboard")
if sb_id:
    st.divider()
    st.subheader("Раскадровка — что снимем")
    try:
        sb = _api_get(f"/screenwriter/storyboards/{sb_id}")
    except Exception as e:  # noqa: BLE001
        sb = None
        st.error(f"Не удалось прочитать раскадровку: {e}")
    if sb:
        brief = sb.get("brief") or {}
        editable = sb.get("status") == "draft"
        st.caption(f"Мир: {brief.get('world', '—')} · стиль: "
                   f"{brief.get('style_preset', '—')}")
        if not editable:
            st.info(f"Статус: {sb.get('status')} — правки уже не применить.")

        prompts_by_idx = {str(p.get("index")): p.get("provider_prompt", "")
                          for p in (sb.get("scene_prompts") or [])}
        scene_edits: dict[str, dict] = {}
        prompt_edits: dict[str, str] = {}

        for scene in brief.get("scenes") or []:
            idx = str(scene.get("index"))
            lines = "; ".join(ln.get("text", "") for ln in scene.get("lines") or [])
            with st.expander(
                    f"Сцена {idx} · {scene.get('duration_sec', '?')} с — "
                    f"{(scene.get('visual_desc') or '')[:60]}",
                    expanded=editable):
                if lines:
                    st.caption(f"🗣 Закадр: {lines}")
                visual = st.text_area(
                    "Что в кадре (visual_desc)", value=scene.get("visual_desc", ""),
                    key=f"sb_vis_{idx}", height=70, disabled=not editable)
                c1, c2, c3 = st.columns(3)
                motion = c1.text_input("Движение камеры", value=scene.get("motion", ""),
                                       key=f"sb_mot_{idx}", disabled=not editable)
                shot = c2.text_input("План", value=scene.get("shot_type", ""),
                                     key=f"sb_shot_{idx}", disabled=not editable)
                dur = c3.number_input(
                    "Длительность, с", min_value=1.0, max_value=15.0, step=0.5,
                    value=float(scene.get("duration_sec") or 2.5),
                    key=f"sb_dur_{idx}", disabled=not editable)
                prompt = st.text_area(
                    "ПРОМПТ СЦЕНЫ — уходит в видеомодель дословно",
                    value=prompts_by_idx.get(idx, ""), key=f"sb_pr_{idx}", height=170,
                    disabled=not editable,
                    help="Собран Режиссёром из мира, стиля, персонажей и кадра. "
                         "Правь как хочешь — генерация возьмёт этот текст.")
                if editable:
                    scene_edits[idx] = {"visual_desc": visual, "motion": motion,
                                        "shot_type": shot, "duration_sec": float(dur)}
                    prompt_edits[idx] = prompt

        if editable:
            if st.button("💾 Сохранить правки раскадровки"):
                try:
                    _patch(f"/screenwriter/storyboards/{sb_id}",
                           {"scenes": scene_edits, "scene_prompts": prompt_edits})
                    st.success("Правки сохранены — генерация возьмёт их.")
                except httpx.HTTPError as e:
                    st.error(f"Не удалось сохранить: {e}")

            st.warning("Дальше идут платные сцены. Утверждаешь?")
            if st.button("✅ Утвердить и снимать", type="primary"):
                try:
                    _patch(f"/screenwriter/storyboards/{sb_id}",
                           {"scenes": scene_edits, "scene_prompts": prompt_edits})
                    _post(f"/screenwriter/storyboards/{sb_id}/approve",
                          {"script_id": st.session_state.get("produce_script_id", "")})
                    st.session_state.pop("sw_storyboard", None)
                    st.success("Генерация запущена — жми «Обновить статус».")
                except httpx.HTTPError as e:
                    st.error(f"Не удалось утвердить: {e}")
