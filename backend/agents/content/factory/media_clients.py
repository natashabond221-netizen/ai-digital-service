"""Клиенты медиа-API B2a, чей контракт НЕ ложится на общий KieClient.

- upload_file: файловый хост kieai.redpandaai.co (публичный URL для Kling/Nano Pro).
- generate_music_suno: Suno на /api/v1/generate (иной эндпоинт, sunoData[].audioUrl).
Оба берут ключ из KIE_API_KEY. Контракты доказаны R&D 2026-07-02.
"""
from __future__ import annotations

import asyncio
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path

import httpx
from loguru import logger

from . import media_config as cfg

UPLOAD_URL = "https://kieai.redpandaai.co/api/file-stream-upload"
SUNO_GENERATE_URL = "https://api.kie.ai/api/v1/generate"
SUNO_RECORD_URL = "https://api.kie.ai/api/v1/generate/record-info"
# Пословные таймкоды уже спетой песни. Чтение результата оплаченной задачи —
# новой генерации не создаёт, кредитов не стоит (проба 2026-08-04).
SUNO_TIMESTAMPS_URL = "https://api.kie.ai/api/v1/generate/get-timestamped-lyrics"
# Шаг необязательный: без таймкодов клип соберётся по равномерной раскладке.
# Держать ради него общий 120-секундный таймаут нельзя — задача всё это время
# занимает слот и heartbeat.
TIMINGS_TIMEOUT = 30.0
# Veo — ОТДЕЛЬНЫЙ эндпоинт (НЕ jobs/createTask): id veo3_fast, aspectRatio camelCase,
# статус successFlag (0=идёт,1=готово,2/3=провал), URL в response.resultUrls
# (probe 2026-07-07 — общий jobs/createTask отбивал 'veo' 422).
VEO_GENERATE_URL = "https://api.kie.ai/api/v1/veo/generate"
VEO_RECORD_URL = "https://api.kie.ai/api/v1/veo/record-info"
VEO_MODEL = "veo3_fast"

# подменяется в тестах на httpx.MockTransport; None → реальная сеть
_transport_for_test: httpx.MockTransport | None = None


class MediaClientError(Exception):
    """Сбой upload или Suno-генерации."""


class OutOfCreditsError(MediaClientError):
    """На счету KIE не хватает кредитов (HTTP 402).

    Отдельный тип, а не текст ошибки: повторять такую попытку бессмысленно
    (деньги от повтора не появятся), и продолжать прогон тоже — остальные
    сцены упрутся в тот же отказ. Прод 13.08.2026: баланс кончился на 6-й
    сцене из 7, код сделал вторую попытку и пошёл дальше по списку.
    """


@dataclass(frozen=True)
class SunoSongResult:
    """Результат генерации песни: треки и идентификаторы задачи.

    Одного списка URL мало: чтобы забрать таймкоды пения, нужны и taskId
    задачи, и audioId КОНКРЕТНОГО трека — у задачи их два, разной длины, и
    тайминги у каждого свои.

    Attributes:
        task_id: идентификатор задачи Suno.
        tracks: треки по порядку ответа, элементы `{"url", "audio_id"}`;
            `audio_id` может быть None, если Suno его не прислал.
    """

    task_id: str
    tracks: list[dict[str, str | None]]


def _client(timeout: float = 120.0) -> httpx.AsyncClient:
    key = os.environ.get("KIE_API_KEY", "")
    kwargs = {"timeout": timeout, "headers": {"Authorization": f"Bearer {key}"}}
    if _transport_for_test is not None:
        kwargs["transport"] = _transport_for_test
    return httpx.AsyncClient(**kwargs)


async def fetch_credits(*, timeout: float = 15.0) -> int:
    """Читает остаток кредитов на счету KIE.

    Бесплатный GET: генерации не создаёт, денег не стоит. Контракт сверен
    с документацией KIE (`common-api/get-account-credits`): в `data` лежит
    ЧИСЛО, а не объект.

    Args:
        timeout: предел ожидания ответа, секунды. Короткий: это справка
            перед прогоном, а не сам прогон.

    Returns:
        Остаток кредитов.

    Raises:
        MediaClientError: сеть недоступна, HTTP-ошибка или кривой ответ.
    """
    try:
        async with _client(timeout) as c:
            r = await c.get(f"{cfg.KIE_BASE_URL}/api/v1/chat/credit")
            r.raise_for_status()
            data = (r.json() or {}).get("data")
    except httpx.HTTPError as exc:
        raise MediaClientError(f"баланс KIE не прочитан: {exc}") from exc
    # bool — подкласс int, но балансом быть не может.
    if isinstance(data, bool) or not isinstance(data, (int, float)):
        raise MediaClientError(f"баланс KIE не число: {data!r}")
    return int(data)


async def upload_file(path: str, *, base: str = UPLOAD_URL) -> str:
    """Грузит локальный файл, возвращает публичный downloadUrl.

    Args:
        path: путь к локальному файлу (png/mp3).
        base: URL файлового хоста (по умолчанию redpandaai).

    Returns:
        Публичный URL загруженного файла.

    Raises:
        MediaClientError: файл не найден, сетевой сбой, нет downloadUrl.
    """
    p = Path(path)
    if not p.exists():
        raise MediaClientError(f"upload: файла нет {path}")
    try:
        async with _client() as c:
            with p.open("rb") as fh:
                # file-stream-upload требует form-поле uploadPath (папка на хосте),
                # иначе 400 "Missing required parameter: uploadPath" — доказано
                # probe 2026-07-07. Кладём в общую папку factory.
                r = await c.post(base, files={"file": (p.name, fh)},
                                 data={"uploadPath": "factory"})
            r.raise_for_status()
            url = ((r.json() or {}).get("data") or {}).get("downloadUrl")
    except httpx.HTTPError as e:
        raise MediaClientError(f"upload failed: {e}") from e
    if not url:
        raise MediaClientError(f"upload: нет downloadUrl в ответе {r.text[:200]}")
    logger.info("uploaded {} → {}", p.name, url)
    return url


async def generate_music_suno(
    prompt: str, *, callback_url: str, model: str,
    max_wait: int, poll_interval: int,
) -> str:
    """Генерит фон-музыку через Suno (/api/v1/generate) + polling record-info.

    Args:
        prompt: текстовый промпт музыки.
        callback_url: обязательная заглушка callBackUrl (без неё 422).
        model: версия Suno (например "V4").
        max_wait: максимум секунд ожидания.
        poll_interval: пауза между опросами.

    Returns:
        URL готового аудио (sunoData[0].audioUrl).

    Raises:
        MediaClientError: задача упала, таймаут, сетевой сбой, кривой ответ.
    """
    body = {"prompt": prompt, "customMode": False, "instrumental": True,
            "model": model, "callBackUrl": callback_url}
    try:
        async with _client() as c:
            r = await c.post(SUNO_GENERATE_URL, json=body)
            r.raise_for_status()
            task_id = ((r.json() or {}).get("data") or {}).get("taskId")
            if not task_id:
                raise MediaClientError(f"suno no taskId: {r.text[:200]}")
            start = time.monotonic()
            while True:
                if time.monotonic() - start > max_wait:
                    raise MediaClientError(f"suno {task_id} timeout {max_wait}s")
                rr = await c.get(SUNO_RECORD_URL, params={"taskId": task_id})
                rr.raise_for_status()
                data = (rr.json() or {}).get("data") or {}
                status = data.get("status")
                # audioUrl догоняет статус: на TEXT_SUCCESS он ещё пуст, появляется
                # на FIRST_SUCCESS/SUCCESS (probe 2026-07-14). Не бросаем ошибку на
                # пустой URL — продолжаем поллинг до появления (или таймаута), иначе
                # race «статус успешный, но URL ещё пуст» = ролик без музыки.
                items = ((data.get("response") or {}).get("sunoData") or [])
                if items and items[0].get("audioUrl"):
                    return items[0]["audioUrl"]
                if status in ("FAILED", "CREATE_TASK_FAILED", "SENSITIVE_WORD_ERROR"):
                    raise MediaClientError(f"suno failed: {status}")
                await asyncio.sleep(poll_interval)
    except httpx.HTTPError as e:
        raise MediaClientError(f"suno http error: {e}") from e


async def generate_song_suno(
    *, lyrics: str, style: str, title: str,
    callback_url: str, model: str, max_wait: int, poll_interval: int,
    vocal_gender: str | None = None, style_weight: float | None = None,
) -> SunoSongResult:
    """Генерит песню с вокалом+текстом через Suno custom-mode (/api/v1/generate).

    В отличие от generate_music_suno (инструментал), передаёт готовый текст песни
    как prompt при customMode=True + style/title, чтобы Suno спел заданные слова.

    Args:
        lyrics: текст песни (со структурными тегами или чистый — как передано).
        style: стилевые теги под жанр (например "pop, energetic, russian").
        title: заголовок трека (из события).
        callback_url: обязательная заглушка callBackUrl (без неё 422).
        model: версия Suno (например "V5").
        max_wait: максимум секунд ожидания.
        poll_interval: пауза между опросами.
        vocal_gender: пол вокала "m"/"f" → поле vocalGender (mixed идёт тегом
            в style, поле не шлём).
        style_weight: поле styleWeight (0..1) — насколько строго держаться
            style; None — поле не шлём, Suno берёт своё по умолчанию.

    Returns:
        SunoSongResult: taskId задачи и треки (1-2 варианта) с их audioId.

    Raises:
        MediaClientError: задача упала, таймаут, сетевой сбой, кривой ответ.
    """
    body = {"prompt": lyrics, "customMode": True, "instrumental": False,
            "style": style, "title": title, "model": model,
            "callBackUrl": callback_url}
    if vocal_gender in ("m", "f"):
        body["vocalGender"] = vocal_gender
    if style_weight is not None:
        body["styleWeight"] = style_weight
    try:
        async with _client() as c:
            r = await c.post(SUNO_GENERATE_URL, json=body)
            r.raise_for_status()
            task_id = ((r.json() or {}).get("data") or {}).get("taskId")
            if not task_id:
                raise MediaClientError(f"song no taskId: {r.text[:200]}")
            start = time.monotonic()
            while True:
                if time.monotonic() - start > max_wait:
                    raise MediaClientError(f"song {task_id} timeout {max_wait}s")
                rr = await c.get(SUNO_RECORD_URL, params={"taskId": task_id})
                rr.raise_for_status()
                data = (rr.json() or {}).get("data") or {}
                status = data.get("status")
                items = ((data.get("response") or {}).get("sunoData") or [])
                if items and items[0].get("audioUrl"):
                    # audioId трека лежит в поле `id` (выверено записью
                    # record-info живой задачи 2026-08-04); его отсутствие
                    # не повод терять оплаченный трек — просто не будет
                    # таймкодов, и субтитры уйдут в равномерный фолбэк.
                    tracks = [{"url": it["audioUrl"], "audio_id": it.get("id")}
                              for it in items if it.get("audioUrl")]
                    return SunoSongResult(task_id=task_id, tracks=tracks)
                if status in ("FAILED", "CREATE_TASK_FAILED", "SENSITIVE_WORD_ERROR"):
                    raise MediaClientError(f"song {task_id} status={status}")
                await asyncio.sleep(poll_interval)
    except MediaClientError:
        raise
    except Exception as e:  # noqa: BLE001
        raise MediaClientError(f"song suno failed: {e}") from e


async def fetch_lyric_timings(task_id: str,
                              audio_id: str) -> list[dict] | None:
    """Читает пословные таймкоды спетой песни у Suno.

    Чтение результата уже оплаченной задачи — новой генерации не создаёт и
    кредитов не стоит. Оба идентификатора обязательны: только с `taskId`
    эндпоинт отвечает `code=422 "please music index or audio id, param
    error"` (выверено живой пробой 2026-08-04).

    На ЛЮБОМ сбое возвращается None, а не исключение: субтитры — последний
    шаг конвейера, и ронять из-за них клип, за сцены которого уже заплачено
    ~310-410 кредитов, нельзя. Тот же принцип, что у `fallback_storyboard`.

    Args:
        task_id: идентификатор задачи Suno (`song_drafts.suno_task_id`).
        audio_id: идентификатор КОНКРЕТНОГО трека — у задачи их два, разной
            длины, и тайминги у каждого свои.

    Returns:
        Список слов `{"word", "startS", "endS", ...}` или None, если
        таймкоды недоступны (сеть, не-200, `code != 200`, пустой или
        неузнаваемый ответ).
    """
    try:
        async with _client(timeout=TIMINGS_TIMEOUT) as c:
            r = await c.post(SUNO_TIMESTAMPS_URL,
                             json={"taskId": task_id, "audioId": audio_id})
            if r.status_code != 200:
                # Тело ответа НЕ логируем: там весь текст песни — имена
                # героя и гостей, факты о них.
                logger.warning("таймкоды {}: HTTP {}", task_id, r.status_code)
                return None
            payload = r.json() or {}
            code = payload.get("code")
            if code != 200:
                logger.warning("таймкоды {}: code={} msg={!r}", task_id, code,
                               str(payload.get("msg"))[:120])
                return None
            words = ((payload.get("data") or {}).get("alignedWords"))
    except Exception as exc:  # noqa: BLE001 — шаг необязательный
        # Печатаем ТИП ошибки, а не её текст: httpx кладёт в сообщение URL
        # запроса, а вместе с ним могут поехать заголовки с KIE_API_KEY.
        logger.warning("таймкоды {} недоступны: {}", task_id,
                       type(exc).__name__)
        return None

    if not isinstance(words, list) or not words:
        logger.warning("таймкоды {}: alignedWords пуст или не список", task_id)
        return None
    return words


async def generate_video_veo(
    prompt: str, *, aspect_ratio: str, max_wait: int, poll_interval: int,
    image_url: str | None = None,
) -> str:
    """Генерит немую сцену через Veo3 Fast (/api/v1/veo/generate) + polling.

    Veo не ложится на общий KieClient (jobs/createTask отбивает id 422). Отдельный
    эндпоинт: model=veo3_fast, aspectRatio camelCase, статус successFlag, URL в
    response.resultUrls (доказано probe 2026-07-02→перепроверено 2026-07-07).

    Args:
        prompt: текстовый промпт сцены.
        aspect_ratio: соотношение сторон (например "9:16").
        max_wait: максимум секунд ожидания.
        poll_interval: пауза между опросами.
        image_url: опц. стартовый кадр (continuity) — публичный URL.

    Returns:
        URL готового mp4 (response.resultUrls[0]).

    Raises:
        MediaClientError: задача упала, таймаут, сетевой сбой, кривой ответ.
    """
    body: dict = {"model": VEO_MODEL, "prompt": prompt, "aspectRatio": aspect_ratio}
    if image_url:
        body["imageUrls"] = [image_url]
    try:
        async with _client() as c:
            r = await c.post(VEO_GENERATE_URL, json=body)
            r.raise_for_status()
            task_id = ((r.json() or {}).get("data") or {}).get("taskId")
            if not task_id:
                raise MediaClientError(f"veo no taskId: {r.text[:200]}")
            start = time.monotonic()
            while True:
                if time.monotonic() - start > max_wait:
                    raise MediaClientError(f"veo {task_id} timeout {max_wait}s")
                rr = await c.get(VEO_RECORD_URL, params={"taskId": task_id})
                rr.raise_for_status()
                data = (rr.json() or {}).get("data") or {}
                flag = data.get("successFlag")
                if flag == 1:
                    urls = ((data.get("response") or {}).get("resultUrls") or [])
                    if urls:
                        return urls[0]
                    raise MediaClientError("veo success but no resultUrls")
                if flag in (2, 3):
                    raise MediaClientError(f"veo failed: {data.get('errorMessage')}")
                await asyncio.sleep(poll_interval)
    except httpx.HTTPError as e:
        raise MediaClientError(f"veo http error: {e}") from e


async def _grok_submit_and_wait(body: dict, *, max_wait: int,
                                poll_interval: int) -> str:
    """Ставит задачу Grok и ждёт готового mp4.

    Общая часть обеих моделей Grok: сам цикл опроса у них одинаков
    (`state=success`, `resultJson.resultUrls`), расходятся только поля
    входа — их собирает вызывающая функция.

    Args:
        body: готовое тело запроса к jobs/createTask.
        max_wait: предельное ожидание готовности, секунды.
        poll_interval: пауза между опросами, секунды.

    Returns:
        URL готового mp4.

    Raises:
        MediaClientError: задача упала, истёк таймаут или сеть недоступна.
    """
    try:
        async with _client() as c:
            r = await c.post(f"{cfg.KIE_BASE_URL}/api/v1/jobs/createTask",
                             json=body)
            r.raise_for_status()
            task_id = ((r.json() or {}).get("data") or {}).get("taskId")
            if not task_id:
                raise MediaClientError(f"grok no taskId: {r.text[:200]}")

            start = time.monotonic()
            while True:
                if time.monotonic() - start > max_wait:
                    raise MediaClientError(f"grok {task_id} timeout {max_wait}s")
                rr = await c.get(f"{cfg.KIE_BASE_URL}/api/v1/jobs/recordInfo",
                                 params={"taskId": task_id})
                rr.raise_for_status()
                data = (rr.json() or {}).get("data") or {}
                state = data.get("state")
                if state == "success":
                    raw = data.get("resultJson") or "{}"
                    urls = (json.loads(raw) or {}).get("resultUrls") or []
                    if not urls:
                        raise MediaClientError(
                            f"grok {task_id}: пустой resultUrls")
                    return urls[0]
                if state == "fail":
                    raise MediaClientError(
                        f"grok {task_id}: {data.get('failMsg') or 'fail'}")
                await asyncio.sleep(poll_interval)
    except httpx.HTTPStatusError as exc:
        # 402 отделяется от прочих HTTP-сбоев: только по нему прогон
        # останавливается целиком, остальное повторяется как раньше.
        if exc.response.status_code == 402:
            raise OutOfCreditsError(
                f"на счету KIE кончились кредиты: {exc.response.text[:200]}"
            ) from exc
        raise MediaClientError(f"grok HTTP: {exc}") from exc
    except httpx.HTTPError as exc:
        raise MediaClientError(f"grok HTTP: {exc}") from exc


async def generate_video_grok(
    prompt: str, *, image_url: str, duration: int = 6,
    max_wait: int = 600, poll_interval: int = 5,
) -> str:
    """Оживляет старт-кадр через Grok Imagine (jobs/createTask).

    Контракт выверен пробами к KIE 2026-07-20: `duration` передаётся
    строкой (иначе HTTP 500), разрешение 720p, вертикальный кадр.

    Args:
        prompt: описание движения камеры и настроения.
        image_url: публичный URL старт-кадра.
        duration: длительность в секундах.
        max_wait: предельное ожидание готовности, секунды.
        poll_interval: пауза между опросами, секунды.

    Returns:
        URL готового mp4.

    Raises:
        MediaClientError: задача упала, истёк таймаут или сеть недоступна.
    """
    body = {
        "model": cfg.GROK_VIDEO_MODEL,
        "input": {
            "prompt": prompt,
            "image_urls": [image_url],
            "duration": str(duration),
            "resolution": cfg.GROK_RESOLUTION,
            "aspect_ratio": cfg.GROK_ASPECT,
            "mode": cfg.GROK_MODE,
            "nsfw_checker": True,
        },
    }
    return await _grok_submit_and_wait(body, max_wait=max_wait,
                                       poll_interval=poll_interval)


async def generate_video_seedance(
    prompt: str, *, image_urls: list[str],
    duration: int = cfg.CLIP_SCENE_SEC,
    max_wait: int = 900, poll_interval: int = 5,
) -> str:
    """Снимает сцену клипа по ФОТО УЧАСТНИКОВ, без сборщика кадра.

    Фото лиц уходят прямо в видеомодель полем `reference_image_urls`.
    Промежуточное звено «фото → кадр → видео» убрано: на нём подряд
    сломались пять моделей сборки кадра, дорисовывая героям волосы и меняя
    причёски (прод 04-08.09.2026). Разведка на живом API 08.09 (4 пробы,
    228 кр.) показала, что seedance держит лица и на двух людях, и на
    смешанном составе с фото места.

    ⚠ Контракт этой модели: `reference_image_urls` — МАССИВ (до 9);
    одноимённого смысла у `first_frame_url` нет — там один стартовый кадр,
    то есть возврат к пересборке. `generate_audio` по умолчанию true и
    удорожает генерацию: у клипа своя песня, звук модели не нужен.

    Args:
        prompt: описание сцены с ролями референсов и запретами.
        image_urls: публичные URL фото участников и мест, по порядку.
        duration: длительность сцены, секунды (4-15).
        max_wait: предельное ожидание готовности, секунды.
        poll_interval: пауза между опросами, секунды.

    Returns:
        URL готового mp4.

    Raises:
        MediaClientError: задача упала, истёк таймаут или сеть недоступна.
    """
    body = {
        "model": cfg.CLIP_VIDEO_MODEL,
        "input": {
            "prompt": prompt,
            "reference_image_urls": image_urls,
            "duration": duration,
            "resolution": cfg.CLIP_VIDEO_RESOLUTION,
            "aspect_ratio": "9:16",
            "generate_audio": False,
        },
    }
    return await _grok_submit_and_wait(body, max_wait=max_wait,
                                       poll_interval=poll_interval)


async def generate_video_text(
    prompt: str, *, duration: int = cfg.CLIP_SCENE_SEC,
    max_wait: int = 900, poll_interval: int = 5,
) -> str:
    """Снимает сцену БЕЗ фото — модель придумывает картинку сама.

    Клип про город, страну или путешествие фото участников не имеет вовсе.
    Подать пустой список референсов нельзя: модель нарисует случайных
    людей. Grok text-to-video вдвое дешевле seedance на этой задаче
    (2.4 кр/с против 3.8), а провайдер у нас уже подключён.

    Args:
        prompt: описание сцены из раскадровки.
        duration: длительность сцены, секунды.
        max_wait: предельное ожидание готовности, секунды.
        poll_interval: пауза между опросами, секунды.

    Returns:
        URL готового mp4.

    Raises:
        MediaClientError: задача упала, истёк таймаут или сеть недоступна.
    """
    body = {
        "model": cfg.CLIP_TEXT_VIDEO_MODEL,
        "input": {
            "prompt": prompt,
            "duration": duration,
            "resolution": cfg.CLIP_VIDEO_RESOLUTION,
            "aspect_ratio": "9:16",
        },
    }
    return await _grok_submit_and_wait(body, max_wait=max_wait,
                                       poll_interval=poll_interval)


async def generate_video_grok_15(
    prompt: str, *, image_url: str, duration: int = cfg.GROK_CLIP_DURATION,
    max_wait: int = 600, poll_interval: int = 5,
) -> str:
    """Оживляет собранный кадр через Grok Imagine 1.5 Preview.

    Отдельная функция, а не флаг у `generate_video_grok`: контракты полей
    расходятся — здесь `duration` уходит ЧИСЛОМ, у старой модели СТРОКОЙ
    (иначе HTTP 500), и `mode` эта модель не принимает. Развилка флагом
    внутри общей функции дала бы молчаливый 500 в старом пути.

    Контракт выверен живой пробой 2026-08-03 (scripts/probe_grok_multiface.py):
    модель держит ВСЕ лица собранного кадра все 15 секунд. Присланное
    изображение становится ПЕРВЫМ КАДРОМ видео, `image_urls` maxItems=1 —
    все лица обязаны приехать одним кадром от seedream.

    Args:
        prompt: описание движения камеры с identity-lock на всех людей.
        image_url: публичный URL собранного кадра (он же первый кадр).
        duration: длительность в секундах (45 кредитов за 15 с).
        max_wait: предельное ожидание готовности, секунды.
        poll_interval: пауза между опросами, секунды.

    Returns:
        URL готового mp4.

    Raises:
        MediaClientError: задача упала, истёк таймаут или сеть недоступна.
    """
    body = {
        "model": cfg.GROK_VIDEO_MODEL_15,
        "input": {
            "prompt": prompt,
            # maxItems=1: кадр целиком, лица уже собраны seedream'ом.
            "image_urls": [image_url],
            "duration": duration,
            "resolution": cfg.GROK_RESOLUTION,
            "aspect_ratio": cfg.GROK_ASPECT,
            "nsfw_checker": False,
        },
    }
    return await _grok_submit_and_wait(body, max_wait=max_wait,
                                       poll_interval=poll_interval)
