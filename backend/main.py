from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from backend.agents.content.config import MEDIA_DIR
from backend.agents.content.factory.clip_job import (sanate_song_photos,
                                                     sanate_stale_clip_jobs,
                                                     sanate_uploaded_photos)
from backend.agents.content.factory.produce_job import sanate_stale_produce_jobs
from backend.agents.content.factory.song_job import sanate_stale_song_jobs
from backend.agents.hunter.jobs import sanate_stale_jobs
from backend.api.admin import router as admin_router
from backend.api.auth import router as auth_router
from backend.api.chat import router as chat_router
from backend.api.clip import router as clip_router
from backend.api.content import router as content_router
from backend.api.hunter import router as hunter_router
from backend.api.inbound import router as inbound_router
from backend.api.leads import router as leads_router
from backend.api.instagram import router as instagram_router
from backend.api.kp import router as kp_router
from backend.api.prospects import router as prospects_router
from backend.api.runner import router as runner_router
from backend.api.panel_login import router as panel_login_router
from backend.api.tracking import router as tracking_router
from backend.api.payments import router as payments_router
from backend.api.redirects import router as redirects_router
from backend.api.screenwriter import router as screenwriter_router
from backend.api.telegram import router as telegram_router
from backend.api.sow import router as sow_router
from backend.api.contests import router as contests_router
from backend.api.assistant_panel import router as assistant_panel_router
from backend.api.studio import router as studio_router
from backend.api.webhooks import router as webhooks_router
from backend.core.settings import settings

app = FastAPI(title="AI Digital Service API")


@app.on_event("startup")
async def _sanate_hunter_jobs_on_startup() -> None:
    """При старте FastAPI санируем зависшие Hunter-задачи."""
    try:
        sanate_stale_jobs()
        sanate_stale_produce_jobs()
        sanate_stale_song_jobs()
        sanate_stale_clip_jobs()
        # Фотографии людей: политика обещает удалить их через 14 дней.
        # Обе папки — с этапа песни и загруженные прямо в мастере клипа:
        # конвейер стирает только свои копии внутри папки прогона, а
        # оригиналы до этой правки не убирал никто.
        sanate_song_photos()
        sanate_uploaded_photos()
    except Exception:
        # Не блокируем старт сервиса, если БД временно недоступна.
        from loguru import logger
        logger.exception("Hunter sanation on startup failed, продолжаю")


@app.on_event("startup")
async def _start_telegram_polling() -> None:
    """Поднимает long polling бота Студии, если он включён.

    Вебхук на прод-VPS не работает: Telegram не может достучаться до
    российского IP («Connection timed out»). Исходящее направление живо,
    поэтому апдейты забираем сами. Флаг выключен по умолчанию — два
    процесса с одним ботом конфликтуют, апдейт достаётся только одному.
    """
    import asyncio

    from loguru import logger

    from backend.api.telegram import poll_updates
    from backend.core.settings import settings
    from backend.core.single_process import lock_for
    if not settings.telegram_polling_enabled:
        return
    # 4 процесса uvicorn: опрашивает только взявший замок, иначе getUpdates конфликтуют (409).
    lock = lock_for("telegram_polling")
    if lock is None:
        return
    app.state.tg_poll_lock = lock
    logger.info("telegram: запускаю long polling бота Студии")
    app.state.tg_poll_task = asyncio.create_task(poll_updates())


@app.on_event("startup")
async def _start_morning_report() -> None:
    """Утренний отчёт ассистента в 08:00 МСК (флаг ASSISTANT_REPORT_ENABLED, по умолчанию выкл).

    Как и polling, включать только в одном процессе бэкенда — иначе отчёт придёт дважды.
    """
    import asyncio

    from backend.core.settings import settings
    from backend.services import calls, morning_report, weekly_funnel
    if settings.assistant_report_enabled:
        app.state.report_task = asyncio.create_task(morning_report.report_loop())
        # Этап 4 — тем же флагом, у каждого цикла свой замок: недельная воронка (пн 09:00 МСК)
        # и напоминания о звонках (раз в 10 минут).
        app.state.weekly_task = asyncio.create_task(weekly_funnel.weekly_loop())
        app.state.call_reminders_task = asyncio.create_task(calls.reminders_loop())


@app.on_event("startup")
async def _start_exchange_watch() -> None:
    """Биржи FL.ru и Kwork раз в 10 минут (этап 3, флаг EXCHANGE_WATCH_ENABLED, по умолчанию выкл).

    Цикл берёт замок — из 4 процессов бэкенда работает один.
    16.11: без этих импортов (в main.py они локальные) бэкенд падал на старте при включённом флаге.
    """
    import asyncio

    from backend.core.settings import settings
    from backend.services.exchange_watch import watch_loop
    if settings.exchange_watch_enabled:
        app.state.exchange_task = asyncio.create_task(watch_loop())


@app.on_event("startup")
async def _start_ig_direct() -> None:
    """Директ Instagram раз в минуту (этап 2, спека 2026-11-19, флаг IG_DIRECT_ENABLED, по умолчанию выкл).

    Цикл берёт замок — из процессов бэкенда работает один. Импорты локальные, как у бирж (урок 16.11).
    """
    import asyncio

    from backend.core.settings import settings
    from backend.services import ig_direct
    if settings.ig_direct_enabled:
        app.state.ig_direct_task = asyncio.create_task(ig_direct.direct_loop())


@app.on_event("shutdown")
async def _stop_telegram_polling() -> None:
    """Гасит опрос при остановке, чтобы не висел лишний коннект."""
    task = getattr(app.state, "tg_poll_task", None)
    if task:
        task.cancel()

# CORS: только allowlist из Settings (CORS_ALLOWED_ORIGINS).
# Regex *.tilda.(ws|cc) убран 02.10.2026: вместе с allow_credentials он
# пускал ЛЮБУЮ страницу на tilda.ws (опубликовать её может кто угодно)
# читать ответы API с cookie вошедшего в Studio. Наши Tilda-формы шлют
# fetch без cookie, а их домены перечислены в allowlist явно; новую
# страницу Tilda — дописать в CORS_ALLOWED_ORIGINS.
# Никогда не выставлять "*" вместе с allow_credentials=True — браузер
# молча проигнорирует и запросы будут падать без понятной причины.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_allowed_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    # X-Tilda-Signature — header из ROI-калькулятора (MVP HMAC-метка).
    # X-Audit-Token — header из Briefer-аудита (Basic-Auth, см. /webhooks/audit-tilda).
    allow_headers=["Authorization", "Content-Type", "X-Tilda-Signature", "X-Audit-Token"],
)


app.include_router(hunter_router)
app.include_router(assistant_panel_router)  # /leads/assistant — до leads_router (/leads/{inn})
app.include_router(instagram_router)  # /leads/instagram — до leads_router (/leads/{inn})
app.include_router(kp_router)  # /kp/<токен> — КП по ссылке из директа Instagram
app.include_router(prospects_router)  # до leads_router: /leads/prospects раньше /leads/{inn}
app.include_router(runner_router)  # исполнитель очереди: только Bearer KP_RUNNER_TOKEN
app.include_router(panel_login_router)  # вход в панель app.* страницей (nginx пускает по cookie)
app.include_router(leads_router)
app.include_router(sow_router)
app.include_router(webhooks_router)
app.include_router(inbound_router)
app.include_router(admin_router)
app.include_router(payments_router)
app.include_router(redirects_router)
app.include_router(tracking_router)
app.include_router(chat_router)
app.include_router(content_router)
app.include_router(screenwriter_router)
app.include_router(studio_router)
app.include_router(contests_router)
app.include_router(clip_router)
app.include_router(telegram_router)
app.include_router(auth_router)

# StaticFiles mount для контент-агента: медиа из media/content_drafts доступны по /media/content_drafts/<file>
# Монтируем MEDIA_DIR.parent (media/), чтобы URL совпал со структурой.
# SEC-H1: этот mount раздаёт ВСЮ папку media/ (включая content_drafts, factory/song).
# Единственная защита — basic-auth перед Studio/API. Песни Studio отдаются как
# /media/factory/song/*.mp3. Сужение scope (узкий mount только под песни) сломало бы
# track_path уже сгенерированных песен в БД → вынесено в бэклог отдельной задачей
# (миграция track_path + переключение mediaUrl). См. спеку, раздел «Вне области».
# Закрытые папки внутри /media (02.10.2026). Готовый клип лежит в
# factory/clip/<job_id>.mp4, а job_id ездит в ссылке на бота — mount отдавал
# видео мимо подписанной ссылки, без входа и бессрочно. Фото людей и голос
# гостей — ПДн; Studio их по /media не берёт (превью — из браузера, клип и
# портрет читают файл с диска). Клип выдаётся только `/clip/{id}/file`.
# Песни закрыты 06.10.2026 вместе с бесплатной песней: чистый файл —
# товар, отдаётся только `/studio/song/{id}/audio` с проверкой оплаты.
MEDIA_CLOSED = ("factory/clip/", "factory/song_photo/", "factory/song_voice/",
                "factory/song/", "factory/song_wm/")


class _MediaFiles(StaticFiles):
    """StaticFiles, отвечающий 404 на закрытые папки `MEDIA_CLOSED`."""

    async def get_response(self, path: str, scope):  # type: ignore[override]
        """Отказывает закрытым папкам, остальное — как StaticFiles.

        Args:
            path: путь внутри mount'а.
            scope: ASGI scope запроса.

        Returns:
            Ответ StaticFiles.

        Raises:
            HTTPException: путь в закрытой папке (404).
        """
        # Регистр — против регистронезависимых ФС (macOS); путь Starlette
        # уже нормализует (os.path.normpath), «./» и «//» не обходят.
        norm = path.replace("\\", "/").lstrip("/").lower()
        if any(norm.startswith(p) for p in MEDIA_CLOSED):
            raise HTTPException(status_code=404)
        return await super().get_response(path, scope)


MEDIA_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/media", _MediaFiles(directory=str(MEDIA_DIR.parent)), name="media")


@app.get("/")
async def root():
    return {"message": "AI Digital Service API is running", "status": "ok"}


@app.get("/health")
async def health_check():
    return {"status": "healthy", "environment": settings.environment}
