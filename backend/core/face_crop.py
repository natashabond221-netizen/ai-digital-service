"""Кадрирование фото участника на лицо перед отправкой в видеомодель.

Прод-ревью 2026-09-21 (клип, снятый в гостях): лица «поплыли» — носы
крупнее, черты усреднились до неузнаваемости. Разбор показал причину, и
она не в модели, которую меняли уже пять раз (см. память
clip-frame-model-history), а в арифметике пикселей:

    снимок с КАМЕРЫ айфона 4284×5712, лицо ~700 px по высоте
    → вписывается в кадр видео 480×854 целиком
    → лицу достаётся ~78 px

Семьдесят восемь пикселей — это меньше, чем нужно, чтобы удержать форму
носа и скул, и модель их не держит, а ДОСТРАИВАЕТ, сползая к среднему
лицу из обучающей выборки. Фото из ГАЛЕРЕИ люди берут уже кадрированным,
поэтому там дефекта не было — ровно то наблюдение, с которого начался
разбор: «с камеры хуже, чем из галереи».

Кадр 9:16 вокруг лица поднимает эту величину примерно до 384 px (×4.9).
Для сравнения: переход 480p→720p дал бы ×1.5 и удвоил себестоимость
сцены (306 → 612 ₽ на клип), поэтому разрешение не трогаем.

Детектор — YuNet (ONNX, 227 КБ, MIT), файл лежит В РЕПОЗИТОРИИ и в
образе: сеть прод-VPS фильтруется по имени хоста (см. память
vps-llm-network-block), и скачивание модели на старте было бы ещё одной
точкой отказа. Тяжёлые связки (mediapipe, opencv) отклонены — свыше
150 МБ в образ при 3.8 ГБ RAM и четырёх воркерах.
"""
from __future__ import annotations

import io
import logging
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

logger = logging.getLogger(__name__)

MODEL_PATH = Path(__file__).resolve().parent.parent / "assets" / "models" / \
    "face_detection_yunet_2023mar.onnx"

# Размер входа модели — зашит в саму сеть ([1, 3, 640, 640]), не настройка.
_INPUT_SIDE = 640
# Порог уверенности. 0.6 отсекает ложные срабатывания на узорах и складках
# одежды; ниже начинают ловиться «лица» в текстуре ковра, а такой кроп увёл
# бы кадр в сторону от человека.
_SCORE_THRESHOLD = 0.6
# Доля высоты кадра, которую должно занять лицо. 0.45 — компромисс: крупнее
# начинает резать подбородок и макушку при повороте головы, мельче не решает
# исходную задачу с пикселями.
_FACE_TARGET_SHARE = 0.45
# Над головой оставляем воздух: лицо, прижатое к верхней кромке, модель
# достраивает — дорисовывает волосы и лоб (ровно дефект qwen3, прод 04.09).
_HEADROOM = 0.6
# Высота итогового кадра. Больше видео (854) с запасом: апскейлить кадр
# внутри модели дешевле, чем отдавать ей уже потерянные детали.
_OUT_HEIGHT = 1280

_session = None


def _get_session():
    """Лениво поднимает ONNX-сессию — одну на процесс.

    Инициализация стоит ~200 мс и не нужна вовсе, если фото не грузят.

    Returns:
        InferenceSession либо None, если модель или onnxruntime недоступны.
    """
    global _session
    if _session is not None:
        return _session or None
    try:
        import onnxruntime as ort

        _session = ort.InferenceSession(
            str(MODEL_PATH),
            providers=["CPUExecutionProvider"],
            sess_options=_single_thread_options(ort),
        )
    except Exception as exc:
        # Отсутствие детектора не должно ронять загрузку фото: клип
        # соберётся и без кадрирования, просто хуже. Это осознанный
        # фолбэк, а не проглоченная ошибка.
        logger.warning("детектор лиц недоступен, кадрирование выключено: %s",
                       exc)
        _session = False
        return None
    return _session


def _single_thread_options(ort):
    """Ограничивает ONNX одним потоком на сессию.

    На VPS четыре uvicorn-воркера, и каждый поднимает свою сессию. По
    умолчанию onnxruntime берёт потоков по числу ядер, и четыре сессии
    начинают драться за CPU во время генерации клипа.

    Args:
        ort: модуль onnxruntime.

    Returns:
        Настроенный SessionOptions.
    """
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 1
    opts.inter_op_num_threads = 1
    return opts


def detect_face(img: Image.Image) -> tuple[int, int, int, int] | None:
    """Находит самое крупное лицо на фото.

    Крупнейшее, а не первое попавшееся: на снимке с праздника в кадр
    попадают соседи и прохожие, но герой снимка — тот, кто ближе к
    камере.

    Args:
        img: изображение RGB.

    Returns:
        (x, y, w, h) в координатах ИСХОДНОГО изображения либо None,
        если лица не найдено.
    """
    session = _get_session()
    if session is None:
        return None

    # Письмо в модель: квадрат 640×640 с сохранением пропорций, добивка
    # серым. Растягивание исказило бы лицо и сбило бы детектор.
    scale = _INPUT_SIDE / max(img.width, img.height)
    new_w, new_h = max(1, round(img.width * scale)), max(1, round(img.height * scale))
    canvas = Image.new("RGB", (_INPUT_SIDE, _INPUT_SIDE), (114, 114, 114))
    canvas.paste(img.resize((new_w, new_h), Image.BILINEAR), (0, 0))

    blob = np.asarray(canvas, dtype=np.float32).transpose(2, 0, 1)[None]
    try:
        outputs = session.run(None, {session.get_inputs()[0].name: blob})
    except Exception as exc:
        logger.warning("детектор лиц упал на инференсе: %s", exc)
        return None

    best = _best_box(outputs)
    if best is None:
        return None
    x, y, w, h = best
    # Обратно в координаты исходника.
    return (round(x / scale), round(y / scale),
            round(w / scale), round(h / scale))


def _best_box(outputs: list) -> tuple[float, float, float, float] | None:
    """Выбирает рамку с наибольшей площадью среди уверенных срабатываний.

    YuNet отдаёт три масштаба (страйды 8/16/32), каждый — своей тройкой
    тензоров cls/obj/bbox. Итоговая уверенность — произведение cls и obj;
    так устроена сама сеть, это не наша эвристика.

    Args:
        outputs: 12 тензоров в порядке cls_8..kps_32.

    Returns:
        (x, y, w, h) в координатах входа 640×640 либо None.
    """
    cls, obj, bbox = outputs[0:3], outputs[3:6], outputs[6:9]
    best, best_area = None, 0.0

    for level, stride in enumerate((8, 16, 32)):
        scores = (cls[level][0].reshape(-1) * obj[level][0].reshape(-1))
        boxes = bbox[level][0]
        cols = _INPUT_SIDE // stride

        for idx in np.nonzero(scores > _SCORE_THRESHOLD)[0]:
            dx, dy, dw, dh = boxes[idx]
            # Якорь клетки + смещение — декодирование YuNet.
            cx = (idx % cols + dx) * stride
            cy = (idx // cols + dy) * stride
            w, h = np.exp(dw) * stride, np.exp(dh) * stride
            area = float(w * h)
            if area > best_area:
                best_area = area
                best = (float(cx - w / 2), float(cy - h / 2), float(w), float(h))

    return best


def face_share(frame_w: int, frame_h: int,
               box: tuple[float, float, float, float]) -> float:
    """Какую долю площади кадра занимает лицо.

    Args:
        frame_w: ширина кадра.
        frame_h: высота кадра.
        box: рамка лица (x, y, w, h).

    Returns:
        Доля площади от 0 до 1.
    """
    return (box[2] * box[3]) / float(frame_w * frame_h)


def crop_to_face(data: bytes, *, box: tuple[int, int, int, int] | None = ...,
                 height: int = _OUT_HEIGHT) -> bytes:
    """Вырезает вертикальный кадр 9:16 вокруг лица.

    Args:
        data: байты исходного фото (уже прошедшие validate_photo).
        box: рамка лица; по умолчанию ищется детектором. None — лица нет.
        height: высота итогового кадра в пикселях.

    Returns:
        Байты JPEG с кадрированным портретом. Если лицо не найдено или
        кадрировать нечего, возвращаются ИСХОДНЫЕ байты без изменений:
        слепой кроп по центру отрезал бы голову тому, кто стоит сбоку, а
        молча испортить фото хуже, чем оставить как есть.
    """
    try:
        img = ImageOps.exif_transpose(Image.open(io.BytesIO(data)))
        img = img.convert("RGB")
    except Exception as exc:
        logger.warning("кадрирование пропущено, фото не открылось: %s", exc)
        return data

    if box is ...:
        box = detect_face(img)
    if box is None:
        return data

    fx, fy, fw, fh = box
    if fw <= 0 or fh <= 0:
        return data

    # Кадр строится от ЛИЦА: его высота задаёт высоту кадра.
    crop_h = min(img.height, fh / _FACE_TARGET_SHARE)
    crop_w = crop_h * 9 / 16
    if crop_w > img.width:
        # Узкий снимок: упираемся в ширину, лицо будет крупнее заданной доли.
        crop_w = img.width
        crop_h = crop_w * 16 / 9

    face_cx, face_cy = fx + fw / 2, fy + fh / 2
    left = face_cx - crop_w / 2
    # Воздух над головой: центр кадра ниже центра лица.
    top = face_cy - fh * _HEADROOM

    # Прижимаем кадр внутрь снимка, не давая выйти за края.
    left = max(0.0, min(left, img.width - crop_w))
    top = max(0.0, min(top, img.height - crop_h))

    crop = img.crop((round(left), round(top),
                     round(left + crop_w), round(top + crop_h)))

    # Апскейл не делаем: растянутое фото добавляет кашу, а не детали.
    out_h = min(height, crop.height)
    out_w = max(1, round(out_h * 9 / 16))
    if (out_w, out_h) != crop.size:
        crop = crop.resize((out_w, max(1, out_h)), Image.LANCZOS)

    buf = io.BytesIO()
    crop.save(buf, format="JPEG", quality=92, optimize=True)
    return buf.getvalue()
