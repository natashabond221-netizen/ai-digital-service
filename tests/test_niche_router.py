"""Тесты detеrministicного routing'а ОКВЭД → пакет.

Покрытие — спецификация §3.5 (см. docs/.../2026-05-21-niche-routing-v10-design.md).
"""
import pytest

from backend.services.niche_router import _classify, NicheClassification


# ---- Step 1: EXACT ----

def test_70_22_legal_consulting_goes_to_jurist():
    """ТЕХНОПРОФ (ДПО, без стоп-слов) → Авто-Юрист."""
    result = _classify("70.22", "ООО ДПО УЦ ТЕХНОПРОФ")
    assert result.package == "Авто-Юрист"
    assert result.routing_path == "exact_70_22_legal"


def test_70_22_holding_management_goes_to_services():
    """УРАЛКАЛИЙ-ИНВЕСТ (стоп-слово ИНВЕСТ) → Авто-Помощник."""
    result = _classify("70.22", "ООО УРАЛКАЛИЙ-ИНВЕСТ")
    assert result.package == "Авто-Помощник"
    assert result.routing_path == "exact_70_22_holding"


@pytest.mark.parametrize("name", [
    "ООО АЛЬФА-ХОЛДИНГ",
    "ООО УК ПРИКАМЬЕ",
    "ООО КАПИТАЛ ГРУПП",
    "ООО МЕНЕДЖМЕНТ-ПЛЮС",
])
def test_70_22_all_stopwords(name):
    """Все стоп-слова управляющих компаний → fallback."""
    assert _classify("70.22", name).routing_path == "exact_70_22_holding"


# ---- 69.10 → Юрист ----

@pytest.mark.parametrize("okved", ["69.10", "69.10.1", "69.10.2", "69.10.9"])
def test_69_10_legal(okved):
    """Класс 69.10 «Деятельность в области права» → Авто-Юрист."""
    result = _classify(okved, "ООО ЮРБЮРО")
    assert result.package == "Авто-Юрист"
    assert result.routing_path == "exact_69_10_legal"


# ---- 69.20 → Бухгалтер (ВСЕ подпункты, не только .2) ----

@pytest.mark.parametrize("okved", ["69.20", "69.20.1", "69.20.2", "69.20.9"])
def test_69_20_accountant(okved):
    """Класс 69.20 «Деятельность по бухучёту и аудиту» → Авто-Бухгалтер.

    Включает 69.20.1 (аудит), 69.20.2 (бух физлиц), 69.20.9 (прочее).
    До v10.1 только 69.20.2 → Бухгалтер; теперь весь 69.20.*.
    """
    result = _classify(okved, "ИП Лопатина Я.В.")
    assert result.package == "Авто-Бухгалтер"
    assert result.routing_path == "exact_69_20_accountant"


# ---- Step 2: CLASS ----

@pytest.mark.parametrize("okved,expected", [
    ("28.10", "Авто-Пилорама"),
    ("16.29.1", "Авто-Пилорама"),
    ("31.01", "Авто-Пилорама"),
    ("46.41", "Авто-Сейлз"),
    ("46.90", "Авто-Сейлз"),
])
def test_class_routing(okved, expected):
    """Двузначный класс ОКВЭДа → правильный пакет."""
    result = _classify(okved, "ООО ТЕСТ")
    assert result.package == expected
    assert result.routing_path == "class"


# ---- Защитный кейс: 69.99 (несуществующий подпункт) → fallback, не Юрист ----

def test_69_other_subcodes_do_not_fall_back_to_legal():
    """ОКВЭД 69.99 (гипотетический) или класс 69 без подпункта НЕ должны
    автоматически попадать в Авто-Юрист. До v10.1 класс 69 → Юрист, что
    давало ложные срабатывания для 69.20 (бух). Теперь только 69.10/69.20."""
    result = _classify("69.99", "ООО НЕИЗВЕСТНО")
    assert result.routing_path == "fallback"
    assert result.package == "Авто-Помощник"


# ---- Step 3: KEYWORD (только если 1+2 не сработали) ----

@pytest.mark.parametrize("name,expected_pkg,expected_kw", [
    ("ООО РЕКЛАМНЫЙ ЗАВОД", "Авто-Пилорама", "завод"),
    ("ООО ИТ-ОПТ", "Авто-Сейлз", "опт"),
    ("ООО ЮРИСТЫ ОНЛАЙН", "Авто-Юрист", "юрист"),
    ("ООО НАЛОГ-СЕРВИС", "Авто-Бухгалтер", "налог"),
])
def test_keyword_fires_when_okved_not_in_table(name, expected_pkg, expected_kw):
    """ОКВЭД вне таблицы (73.11) — keyword по имени спасает."""
    result = _classify("73.11", name)
    assert result.package == expected_pkg
    assert result.routing_path == "keyword"
    assert result.keyword_matched == expected_kw


# ---- Step 4: ЗАЩИТНЫЙ КЕЙС — CLASS бьёт KEYWORD ----

def test_class_overrides_keyword_in_name():
    """ОКВЭД 28.41.1 (станки) + имя ЮРИСТ-СТАНКОПРОМ → Пилорама, не Юрист.

    Защита от паразитных слов в названиях, когда ОКВЭД явно покрыт таблицей.
    """
    result = _classify("28.41.1", "ООО ЮРИСТ-СТАНКОПРОМ")
    assert result.package == "Авто-Пилорама"
    assert result.routing_path == "class"
    assert result.keyword_matched is None


# ---- Step 5: FALLBACK ----

@pytest.mark.parametrize("okved,name", [
    ("73.11", "ООО РЕКЛАМА-ПЛЮС"),    # реклама, никаких keyword'ов
    ("62.01", "ООО СОФТ-ХАУС"),       # разработка ПО, нет совпадений
    (None, "ООО НЕИЗВЕСТНО"),         # пусто
    ("", "ООО НЕИЗВЕСТНО"),           # пусто
    ("47.11", None),                  # розница без имени
])
def test_fallback_to_services(okved, name):
    """Ничего не подошло → Авто-Помощник (новый универсальный fallback)."""
    result = _classify(okved, name)
    assert result.package == "Авто-Помощник"
    assert result.routing_path == "fallback"


def test_fallback_goes_to_assistant():
    """Непокрытый ОКВЭД без keyword → Авто-Помощник (новый универсальный fallback)."""
    result = _classify("64.19", "ООО Эквайринг-Партнёр")  # фин-услуги, непрофиль
    assert result.package == "Авто-Помощник"
    assert result.routing_path == "fallback"


def test_assistant_in_valid_packages():
    from backend.services.niche_router import VALID_PACKAGES
    assert "Авто-Помощник" in VALID_PACKAGES


# ============================================================
# TASK 2: word-boundary keyword'ы Авто-Сервиса
# ============================================================

@pytest.mark.parametrize("name", [
    "ООО Автосервис на Мира",
    "СТО Восток",
    "ИП Иванов, автосервис",
    "Мастерская Гаражкина",
    "Авторемонт Профи",
    "Центр ремонт авто",
])
def test_service_keywords_match(name):
    """Явные авто-сигналы → Авто-Сервис (иначе ушли бы в fallback Помощник)."""
    result = _classify("00.00", name)  # ОКВЭД не покрыт → решает keyword
    assert result.package == "Авто-Сервис"
    assert result.routing_path == "keyword"


@pytest.mark.parametrize("name", [
    "ООО Столярный цех",          # «сто» как подстрока в «столярный» — НЕ Авто-Сервис
    "Частота-Телеком",            # «сто» внутри «частота» — НЕ должно матчить
    "Ремонт квартир под ключ",    # голый «ремонт» — НЕ автосервис
    "Ремонт телефонов Pro",       # голый «ремонт» — НЕ автосервис
])
def test_service_false_positives_go_to_assistant(name):
    """«сто» как подстрока и голый «ремонт» НЕ должны ловиться как Авто-Сервис."""
    result = _classify("00.00", name)
    assert result.package == "Авто-Помощник"
    assert result.routing_path == "fallback"


# ============================================================
# TASK 3: холдинги 70.22 → Авто-Помощник
# ============================================================

def test_holding_70_22_goes_to_assistant():
    """УК/холдинг (70.22 + стоп-слово) → Авто-Помощник (рутина у главного)."""
    result = _classify("70.22", "ООО УК Прикамье-Холдинг")
    assert result.package == "Авто-Помощник"
    assert result.routing_path == "exact_70_22_holding"


def test_70_22_without_stopword_still_legal():
    """70.22 без холдинг-стоп-слова → по-прежнему Авто-Юрист (регресс)."""
    result = _classify("70.22", "ООО Бизнес-Консультант")
    assert result.package == "Авто-Юрист"
    assert result.routing_path == "exact_70_22_legal"


# ---- Step 6: Регистронезависимость ----

@pytest.mark.parametrize("name", [
    "ооо завод",                    # lowercase
    "ООО ЗАВОД",                    # uppercase
    "ООО «Завод»",                  # mixed + кавычки
    "ООО Тяжмаш-Завод-Сервис",      # внутри слова
])
def test_keyword_case_insensitive(name):
    """casefold() обеспечивает регистронезависимость."""
    result = _classify("73.11", name)
    assert result.package == "Авто-Пилорама"
    assert result.keyword_matched == "завод"


# ============================================================
# Tests for okved_to_package() — обёртка с DB-телеметрией
# ============================================================


def test_okved_to_package_returns_package_string(monkeypatch):
    """okved_to_package — тонкая обёртка над _classify, возвращает только пакет."""
    from backend.services import niche_router

    monkeypatch.setattr(niche_router, "_record_decision", lambda **kwargs: None)

    assert niche_router.okved_to_package("70.22", "ООО УРАЛКАЛИЙ-ИНВЕСТ", inn="123") == "Авто-Помощник"
    assert niche_router.okved_to_package("28.41.1", "ООО ЗАВОД АСОИК", inn="456") == "Авто-Пилорама"


def test_okved_to_package_swallows_db_errors(monkeypatch):
    """Ошибка записи в БД не должна валить функцию."""
    from backend.services import niche_router

    def fail(**kwargs):
        raise RuntimeError("DB connection lost")

    monkeypatch.setattr(niche_router, "_record_decision", fail)
    # Не должно поднять — должно вернуть пакет.
    assert niche_router.okved_to_package("70.22", "ООО АЛЬФА", inn="999") == "Авто-Юрист"


def test_okved_to_package_no_inn_skips_db(monkeypatch):
    """Без inn — запись в БД не вызывается (self-test / legacy)."""
    from backend.services import niche_router

    calls = []
    monkeypatch.setattr(
        niche_router,
        "_record_decision",
        lambda **kw: calls.append(kw),
    )
    niche_router.okved_to_package("70.22", "ООО АЛЬФА")  # без inn
    assert calls == []


# ============================================================
# Tests for 47.91 → Авто-Селлер (Task 1: marketplace seller niche)
# ============================================================

from backend.services.niche_router import okved_to_package  # noqa: E402


def test_okved_47_91_exact_to_seller():
    assert okved_to_package("47.91", "ООО Селлер") == "Авто-Селлер"


def test_okved_47_91_subcode_to_seller():
    assert okved_to_package("47.91.2", "ИП Иванов") == "Авто-Селлер"
    assert okved_to_package("47.91.1", "ООО Шоп") == "Авто-Селлер"


def test_offline_retail_not_seller():
    assert okved_to_package("47.11", "ООО Магазин") != "Авто-Селлер"
    assert okved_to_package("47.71", "ООО Одежда") != "Авто-Селлер"
