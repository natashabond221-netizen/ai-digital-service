"""Печатный лист программы: содержимое, экранирование, имя файла, ручка.

PDF — основной рабочий носитель ведущего: с телефона праздник не ведут.
Поэтому проверяется не «файл скачался», а то, что на листе есть всё, без
чего конкурс нельзя провести, и что пользовательский ввод не ломает
документ.

Сам рендер WeasyPrint вызывается ровно в одном тесте: он требует системных
pango/cairo, которых на голой машине может не быть. Остальное проверяется
по HTML — он собирается тем же шаблоном.
"""
from __future__ import annotations

from urllib.parse import unquote
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from backend.agents.contest.renderer import pdf_filename, render_program_html
from backend.db.models import Base, ContestProgramRow

КОД = "letmein"


def _конкурс(**правки) -> dict:
    данные = {
        "title": "Кто лучше знает Ольгу",
        "idea": "Ведущий задаёт вопросы, гости отвечают с места.",
        "who_plays": "все за столом",
        "props": ["бумага", "ручки"],
        "announce": "Друзья, двадцать лет Ольга учит чужих детей — а как "
                    "хорошо её знаете вы?",
        "rules": "Кто первый крикнул верный ответ, забрал балл.",
        "judging": "Ольга подтверждает",
        "finish": "Победителю первый тост",
        "personal_hook": "Ольга двадцать лет учитель начальных классов",
    }
    данные.update(правки)
    return данные


def _программа(конкурсов: int = 2, **правки) -> dict:
    слоты = [{
        "position": i, "moment": "после первого тоста", "minutes": 7,
        "kind": "застольный", "contest": _конкурс(title=f"Конкурс {i}"),
    } for i in range(1, конкурсов + 1)]
    данные = {
        "event_summary": "Юбилей Ольги, 50 лет, 20 гостей",
        "slots": слоты, "total_minutes": 7 * конкурсов,
        "warnings": ["на природе бумага улетает"],
    }
    данные.update(правки)
    return данные


# ------------------------------------------------------------- содержимое

def test_на_листе_есть_всё_для_проведения():
    """Без любого из этих полей конкурс с листа не провести."""
    html = render_program_html(_программа(1))
    обязательное = [
        "Кто первый крикнул верный ответ",   # правила
        "все за столом",                     # кто играет
        "бумага, ручки",                     # реквизит
        "Ольга подтверждает",                # судит
        "Победителю первый тост",            # финал
        "учит чужих детей",                  # подводка
    ]
    отсутствует = [ф for ф in обязательное if ф not in html]
    assert not отсутствует, f"нет на листе: {отсутствует}"


def test_подводка_отделена_от_служебного():
    """Подводку читают вслух — она не должна смешаться с реквизитом."""
    html = render_program_html(_программа(1))
    assert "ОБЪЯВЛЯЕТЕ ТАК" in html or "Объявляете так" in html


def test_каждый_конкурс_с_новой_страницы():
    """Ведущий переворачивает лист, а не ищет, где кончился предыдущий."""
    html = render_program_html(_программа(3))
    # Разрыв задан классом .contest в CSS; в HTML он должен стоять у
    # каждого конкурса.
    assert html.count('class="contest"') == 3


def test_оглавление_показывает_порядок_вечера():
    """До праздника ведущий должен видеть порядок одним взглядом."""
    html = render_program_html(_программа(2))
    assert "Конкурс 1" in html and "Конкурс 2" in html
    assert "после первого тоста" in html


def test_претензии_валидатора_печатаются():
    """Пометки «проверь сам» обязаны попасть на бумагу, а не только на экран."""
    html = render_program_html(_программа(1),
                              warnings=["конкурс 1: personal_hook пуст"])
    assert "personal_hook пуст" in html
    assert "Проверьте сами" in html


def test_предупреждения_площадки_печатаются():
    """Риски площадки ведущий читает до выезда, а не в зале."""
    html = render_program_html(_программа(1))
    assert "бумага улетает" in html


def test_пустой_реквизит_пишется_словами():
    """«не нужен» ценнее пустой ячейки: ведущий видит, что ничего не везти."""
    html = render_program_html(_программа(1, slots=[{
        "position": 1, "moment": "после тоста", "minutes": 5,
        "kind": "застольный", "contest": _конкурс(props=[]),
    }]))
    assert "не нужен" in html


def test_место_под_пометки_есть():
    """Бумага тем и хороша, что на ней пишут от руки."""
    assert "Пометки" in render_program_html(_программа(1))


# ------------------------------------------------------- экранирование

def test_кавычки_в_фактах_не_ломают_документ():
    """В фактах живой текст: «болеет за "Зенит"», апострофы, амперсанды.

    Без autoescape кавычка закрыла бы атрибут, а угловая скобка пустила бы
    в документ произвольную разметку.
    """
    html = render_program_html(_программа(1, slots=[{
        "position": 1, "moment": "после тоста", "minutes": 5,
        "kind": "застольный",
        "contest": _конкурс(personal_hook='болеет за "Зенит" & <Спартак>'),
    }]))
    assert "<Спартак>" not in html          # разметка не утекла
    assert "&lt;Спартак&gt;" in html        # экранировано
    assert "&#34;Зенит&#34;" in html or "&quot;Зенит&quot;" in html


def test_разметка_в_названии_не_исполняется():
    """Название приходит от модели — доверять ему нельзя."""
    html = render_program_html(_программа(1, slots=[{
        "position": 1, "moment": "после тоста", "minutes": 5,
        "kind": "застольный",
        "contest": _конкурс(title="<script>alert(1)</script>"),
    }]))
    assert "<script>" not in html


# ---------------------------------------------------------- имя файла

def test_имя_файла_осмысленное():
    """В «Загрузках» ведущего несколько программ — их надо различать."""
    имя = pdf_filename(_программа(1))
    assert имя.endswith(".pdf")
    assert "Юбилей Ольги" in имя


def test_имя_файла_без_разделителей_путей():
    """Событие приходит от модели: слэш в имени сломал бы сохранение."""
    имя = pdf_filename(_программа(1, event_summary="Свадьба 12/05 \\ дом"))
    assert "/" not in имя[:-4] and "\\" not in имя


def test_имя_файла_без_названия_не_пустое():
    """Пустое событие не должно давать файл с именем «.pdf»."""
    assert pdf_filename({"event_summary": ""}) == "Конкурсы.pdf"


# ------------------------------------------------------------- рендер PDF

def test_pdf_действительно_собирается():
    """Живой прогон WeasyPrint: кириллица и многостраничность.

    Единственный тест, который поднимает рендерер целиком — он требует
    системных pango/cairo.
    """
    pytest.importorskip("weasyprint")
    from backend.agents.contest.renderer import render_program_pdf

    pdf = render_program_pdf(_программа(3))
    assert pdf[:5] == b"%PDF-"
    # Титул + три конкурса = четыре страницы.
    pypdf = pytest.importorskip("pypdf")
    reader = pypdf.PdfReader(__import__("io").BytesIO(pdf))
    assert len(reader.pages) == 4
    # Кириллица не превратилась в квадраты.
    assert "Программа вечера" in reader.pages[0].extract_text()


# ---------------------------------------------------------------- ручка

@pytest.fixture()
def client(monkeypatch):
    """TestClient с SQLite in-memory и входом по общему коду."""
    from backend.db import session as sm

    monkeypatch.setenv("CLIP_INVITE_CODE", КОД)
    engine = create_engine("sqlite:///:memory:",
                           connect_args={"check_same_thread": False},
                           poolclass=StaticPool, future=True)
    Base.metadata.create_all(engine)
    Session_ = sm.sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(sm, "SessionLocal", Session_, raising=False)

    from backend.api import contests as contests_api, studio as studio_api
    from backend.main import app

    def _db():
        s = Session_()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[studio_api.get_db] = _db
    app.dependency_overrides[contests_api.get_db] = _db
    with TestClient(app) as c:
        c._session_factory = Session_
        yield c
    app.dependency_overrides.clear()


def _положить(client, program: dict | None, subscriber_id=None) -> str:
    db = client._session_factory()
    try:
        row = ContestProgramRow(event="birthday", brief={}, program=program,
                                errors=[], subscriber_id=subscriber_id)
        db.add(row)
        db.commit()
        return str(row.id)
    finally:
        db.close()


def test_ручка_pdf_требует_доступа(client):
    """Без доступа PDF не отдаётся: в нём имена и факты живых людей."""
    pid = _положить(client, _программа(1))
    assert client.get(f"/studio/contests/{pid}/pdf").status_code == 401


def test_ручка_отдаёт_pdf_вложением(client):
    """Браузер должен предложить сохранить файл с русским именем."""
    pytest.importorskip("weasyprint")
    pid = _положить(client, _программа(2))
    r = client.get(f"/studio/contests/{pid}/pdf?invite={КОД}")
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/pdf"
    assert r.content[:5] == b"%PDF-"
    # filename* с UTF-8: иначе браузер сохранит кракозябрами.
    disposition = r.headers["content-disposition"]
    assert "attachment" in disposition and "UTF-8''" in disposition
    assert "Юбилей Ольги" in unquote(disposition)


def test_несобранная_программа_не_даёт_пустой_pdf(client):
    """Пустой файл ведущий примет за поломку принтера — нужен внятный 404."""
    pid = _положить(client, None)
    r = client.get(f"/studio/contests/{pid}/pdf?invite={КОД}")
    assert r.status_code == 404
    assert "печатать нечего" in r.json()["detail"]


def test_чужой_pdf_не_отдаётся(client):
    """Приватность та же, что у JSON-ручки."""
    from backend.core import access

    db = client._session_factory()
    try:
        подписчик, _ = access.grant_access(
            db, email="чужой@studio.local", name="Чужой", tariff="host",
            consents={"oferta": True, "pd": True, "cross_border": True})
        sid = подписчик.id
    finally:
        db.close()
    pid = _положить(client, _программа(1), subscriber_id=sid)
    r = client.get(f"/studio/contests/{pid}/pdf?invite={КОД}")
    assert r.status_code == 404


def test_сбой_рендера_даёт_500_а_не_падение(client):
    """Нет системных шрифтов на сервере — внятная ошибка, не трейс."""
    pid = _положить(client, _программа(1))
    with patch("backend.api.contests.render_program_pdf",
               side_effect=OSError("нет pango")):
        r = client.get(f"/studio/contests/{pid}/pdf?invite={КОД}")
    assert r.status_code == 500
    assert "PDF" in r.json()["detail"]


# ------------------------------------------------- поздравления в печати

def _тосты() -> dict:
    return {
        "event_summary": "Юбилей", "total_minutes": 6,
        "closing": "Друзья, списков нет — кто хочет поздравить, поднимите руку",
        "warnings": ["уточнить порядок у заказчика"],
        "toasts": [{
            "position": 1, "speaker": "Артём, сын юбиляра",
            "moment": "через двадцать минут после начала", "minutes": 3,
            "announce": "Друзья, у каждого мастера есть тот, кто перенял хватку.",
            "handover": "Артём, вам слово!",
            "theme": "как отец учил держать слово",
            "personal_hook": "открыл автосервис",
        }, {
            "position": 2, "speaker": "Светлана, жена", "moment": "после горячего",
            "minutes": 3,
            "announce": "А теперь слово тому, кто знает юбиляра дольше всех.",
            "handover": "Светлана, прошу вас!", "theme": "история знакомства",
            "personal_hook": "познакомились в Крыму",
        }],
    }


def test_поздравления_печатаются_целиком():
    """Ведущий печатает вечер целиком, а не двумя документами."""
    html = render_program_html(_программа(1), toasts=_тосты())
    обязательное = [
        "Артём, сын юбиляра",          # кто говорит
        "перенял хватку",              # подводка
        "Артём, вам слово!",           # передача слова
        "как отец учил держать слово", # подсказка темы
        "списков нет",                 # закрытие блока
    ]
    нет = [ф for ф in обязательное if ф not in html]
    assert not нет, f"нет на листе: {нет}"


def test_без_поздравлений_раздела_нет():
    """Ведущий заказал только конкурсы — пустой раздел его смутит."""
    html = render_program_html(_программа(1), toasts=None)
    assert "Поздравления и тосты" not in html


def test_число_поздравлений_склоняется():
    """«2 слов» на листе, который показывают заказчику, — небрежность."""
    from backend.agents.contest.renderer import _плюрал
    assert _плюрал(1, "поздравление", "поздравления", "поздравлений") == "поздравление"
    assert _плюрал(2, "поздравление", "поздравления", "поздравлений") == "поздравления"
    assert _плюрал(5, "поздравление", "поздравления", "поздравлений") == "поздравлений"
    # 11-14 — исключение из общего правила по последней цифре.
    assert _плюрал(11, "поздравление", "поздравления", "поздравлений") == "поздравлений"
    assert _плюрал(22, "поздравление", "поздравления", "поздравлений") == "поздравления"


def test_разметка_в_подводке_тоста_не_исполняется():
    """Текст приходит от модели — доверять ему нельзя."""
    тосты = _тосты()
    тосты["toasts"][0]["announce"] = "<script>alert(1)</script>"
    html = render_program_html(_программа(1), toasts=тосты)
    assert "<script>" not in html
