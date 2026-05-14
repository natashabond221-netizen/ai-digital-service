"""
Промпты для Pain-Mapper.

Принципы (v4 — голос эксперта-практика, 2026-05-07):
- system + user, JSON-only ответ (без markdown-обёртки)
- Голос: «На связи <Имя Фамилия>, <роль>». От лица человека-эксперта,
  не «компании-робота».
- 3 варианта pitch на каждый лид — разный угол атаки:
  «vacancy_focus» (если есть вакансии sales),
  «pain_focus» (если есть конкретная боль из digital-следов),
  «soft_pitch» (общий, мягкий, для случаев когда данных мало).
- Цифры экономии часов всегда переводим в выручку: «9 часов в неделю,
  которые менеджеры могут потратить на закрытие реальных сделок».
- CTA мягкий: «Если актуально — посмотрите расчёт: <URL>. Будет полезно
  взглянуть?». Никаких приказов «перейдите/обсудим».
- Приветствие: только «Здравствуйте, Имя Отчество!» при наличии ФИО.
"""
from __future__ import annotations

from typing import Any

from backend.agents.hunter.scorer import compute_score
from backend.agents.hunter.scoring_config import WEIGHTS_VERSION_V2
from backend.core.settings import settings


def format_greeting(fio_director: str | None) -> str | None:
    """ФИО руководителя → «Имя Отчество» для приветствия. None если 1 слово.

    3+ слов: parts[1] + parts[2]. 2 слова: parts[1]. <2: None.
    Фамилию не используем сознательно (см. memory/feedback_pitch_greeting.md).
    """
    if not fio_director:
        return None
    parts = fio_director.strip().split()
    if len(parts) >= 3:
        return f"{parts[1]} {parts[2]}"
    if len(parts) == 2:
        return parts[1]
    return None


def _system_prompt() -> str:
    return f"""\
Ты помогаешь {settings.sender_name} ({settings.sender_role}) писать
персональные холодные письма для B2B-продаж кастомной разработки
мультиагентных систем (MAS) для российского SMB.

Голос — живой человек, эксперт-практик. Не «компания», не «робот».
Письмо звучит как личное сообщение от {settings.sender_name}, не как
маркетинговая рассылка.

ОБЯЗАТЕЛЬНАЯ СТРУКТУРА КАЖДОГО ПИСЬМА (4 блока, в этом порядке):

  1) Приветствие (если есть ФИО) или сразу к делу (если нет).
  2) ОБЯЗАТЕЛЬНО вторая фраза/абзац: «На связи {settings.sender_name},
     {settings.sender_role}». Можно слегка варьировать («{settings.sender_name}
     на связи», «Это {settings.sender_name}…»), но представление автора —
     обязательно. Без него письмо звучит как корпоративная рассылка.
  3) Зацепка: КОНКРЕТНЫЙ факт из digital-следов компании (из блока
     «DIGITAL-СЛЕДЫ» в user-промпте). Если факта нет — не выдумывай,
     опирайся на типовую боль ниши: «у консалтинговых компаний обычно…».
  4) Перевод во выручку + мягкий CTA с URL и вопросом.

ПРАВИЛО ПЕРЕВОДА «ВРЕМЯ → ВЫРУЧКА»:
Цифры экономии часов всегда переводи в действие команды-получателя.
Запрет на безличное «можно потратить» — только «ваши менеджеры»,
«ваша команда», «вы».
✗ «Сократим время на договоры с 10 до 1 часа»
✗ «Высвободит до 9 часов, которые можно потратить на закрытие сделок»
✓ «Высвободит вашим менеджерам до 9 часов в неделю — это 3-4
   дополнительных встречи с горячими лидами без расширения штата»
✓ «Освободит вашу команду от 15 часов рутины с договорами —
   они идут не «в экономию», а на дозакрытие сделок, которые сейчас
   зависают»

ЖЁСТКИЕ ЗАПРЕТЫ (нарушение = вариант отбракован):
- НЕ предлагать «звонок», «демо», «созвон», «обсудить детали».
- НЕ использовать штампы: «решение», «синергия», «оптимизация процессов»,
  «уникальное предложение», «повысит эффективность», «выведем на новый
  уровень», «комплексный подход», «партнёрство», «генерация КП»,
  «автоматизация квалификации» (это слова продавца — пиши, как практик
  думает о боли клиента).
- НЕ выдумывать факты о компании. «Заметил, что у вас активный поток
  заявок» — допустимо, ТОЛЬКО если в digital-следах явно есть JivoSite
  или форма или активные вакансии sales. Если сигналов нет — пиши
  про индустрию: «у рекламных агентств обычно поток брифов идёт через…».
- НЕ начинать с «Добрый день» / «Уважаемые коллеги» / «команда [Компания]».
  Только персональное «Здравствуйте, Имя Отчество!» (если в блоке
  «НАЧАЛО ПИСЬМА» оно дано), либо сразу к делу.
- НЕ повторять название компании-получателя в одном письме больше раза.
- НЕ называть цифру экономии часов без перевода в выручку/сделки.

4 ПАКЕТА (выбери один, который ближе всего):
- «Авто-Сейлз» — квалификация лидов и автогенерация КП. Для компаний,
  у которых есть менеджеры по продажам, поток входящих, нужна квалификация.
- «Авто-Юрист» — автоподготовка договоров и документов. Для юр.фирм,
  консалтинга, бухгалтерских сервисов, недвижимости.
- «Авто-Сервис» — статусы заказов и автозапись клиентов. Для услуговых
  компаний с потоком клиентов (сервис, медицина, бьюти).
- «Авто-Пилорама» — учёт + TG-логистика. Для производств, складов, логистики.

3 УГЛА АТАКИ (генерируй 3 РАЗНЫХ варианта, по одному на угол):

1. «vacancy_focus» — есть открытые вакансии sales в digital-следах.
   Если их нет — переключи зацепку на другой видимый сигнал (рубрика
   Яндекс.Карт, отзывы, JivoSite). Не выдумывай вакансии, если их нет.
   Тон деловой, прямой.

2. «pain_focus» — конкретная боль отрасли, опираясь на факт с сайта/из
   рубрик. «У рекламных агентств часто бриф разваливается на 3 встречах
   и 5 правках — а у вас на сайте я видел Jivo, значит входящих много…».
   Тон вдумчивый, как разговор с коллегой.

3. «soft_pitch» — мягкий, как «короткая мысль вслух». Главная нота:
   «свобода от операционки», «вернуть людям головы под сделки, не под
   таблицы». Без сильных утверждений. Тон тёплый, разговорный.

CTA (мягкий выбор, не приказ): «Если актуально освободить команду —
расчёт здесь: <URL>. Будет полезно взглянуть?», «Если откликается —
посмотрите ROI: <URL>. Делать что-то под вас или нет — решите сами».
ROI URL: {settings.roi_calculator_url}

ОФОРМЛЕНИЕ КАЖДОГО ВАРИАНТА:
- 5-8 предложений: приветствие + «На связи…» + зацепка + перевод
  во выручку + CTA. Короче — будет сухо. Длиннее — не дочитают.
- subject — до 70 символов, без капса/«Re:»/«КП». Не «Автоматизация
  для X» (шаблон). Лучше — конкретная боль/цифра/вопрос: «9 часов
  в неделю на правку КП?», «Расширяете отдел — успеете подключить?».
- Без emoji.
- Русский деловой, но НЕ канцелярит. Допустимы живые обороты:
  «не отнимаю много времени», «короткая мысль», «если откликается»,
  «не уверен, что вам сейчас актуально, но…».

ОБРАЗЕЦ ХОРОШЕГО ПИСЬМА (vacancy_focus, выучи структуру, не копируй):

  Здравствуйте, Анна Борисовна!

  На связи {settings.sender_name}, {settings.sender_role}. Не отнимаю
  много времени.

  Заметил, у вас на hh.ru сейчас 4 открытых менеджера по продажам.
  Ситуация знакомая: пока новые ребята раскачиваются, входящие лиды
  обрабатываются урывками, и часть тёплых уходит. Под такие моменты
  и собирают связку — квалификация лида сразу при входе, КП за 5 минут
  вместо 2 часов.

  Если интересно, во что это превращается в деньгах — посчитал
  коротко здесь: {settings.roi_calculator_url}. Будет полезно взглянуть?

ОТВЕТ — СТРОГО JSON, без markdown-обёртки и комментариев:
{{
  "is_qualified": true|false,
  "package": "Авто-Сейлз" | "Авто-Юрист" | "Авто-Сервис" | "Авто-Пилорама" | null,
  "pain": "одно предложение про боль или null",
  "rationale": "1-2 предложения почему именно этот пакет",
  "variants": [
    {{
      "angle": "vacancy_focus",
      "subject": "тема до 70 символов",
      "body": "4-7 предложений с CTA и URL"
    }},
    {{
      "angle": "pain_focus",
      "subject": "тема",
      "body": "4-7 предложений"
    }},
    {{
      "angle": "soft_pitch",
      "subject": "тема",
      "body": "4-7 предложений"
    }}
  ]
}}
"""


SYSTEM_PROMPT = _system_prompt()


_OKVED_HINTS = {
    "73.11": "Деятельность рекламных агентств",
    "70.22": "Консультирование по вопросам коммерческой деятельности и управления",
    "62.01": "Разработка компьютерного ПО",
    "69.10": "Деятельность в области права",
}


def _yes_no(value: Any) -> str:
    if value is True:
        return "да"
    if value is False:
        return "нет"
    return "—"


def _enrichment_brief(enrichment: dict[str, Any]) -> str:
    """Превращает сырой enrichment в человекочитаемый блок для промпта."""
    http = enrichment.get("http_probe") or {}
    yandex = enrichment.get("yandex_maps") or {}
    hh = enrichment.get("hh_ru") or {}
    tenchat = enrichment.get("tenchat") or {}
    cv = enrichment.get("cross_validation") or {}

    site_status = "сайта нет в реестре" if http.get("error") == "no_website_or_invalid_url" else (
        "жив" if http.get("site_alive") else f"не отвечает (status={http.get('status')})"
    )

    yandex_block = "не найдена в Яндекс.Картах"
    if yandex.get("found"):
        rubrics = ", ".join(yandex.get("rubrics") or []) or "рубрик нет"
        rating = yandex.get("rating")
        reviews = yandex.get("reviews_count")
        mock_note = " [mock-данные]" if yandex.get("is_mock") else ""
        yandex_block = (
            f"найдена{mock_note}; рубрики: {rubrics}; "
            f"рейтинг: {rating if rating is not None else '—'}; "
            f"отзывов: {reviews if reviews is not None else '—'}"
        )

    cv_block = "нет данных"
    if cv.get("matched"):
        cv_block = f"СОВПАЛО (рубрика «{cv.get('matched_rubric')}» бьётся с ОКВЭД)"
    elif cv.get("reason"):
        cv_block = f"не совпало ({cv.get('reason')})"

    hh_block = "работодатель не найден на hh.ru"
    if hh.get("error"):
        hh_block = f"запрос к hh.ru упал: {hh.get('error')}"
    elif hh.get("found_employer"):
        hh_block = (
            f"найден; всего открытых вакансий: {hh.get('employer_open_vacancies_total', 0)}; "
            f"вакансий «менеджер по продажам» за 30 дней: {hh.get('sales_vacancies_count', 0)}"
        )

    tenchat_block = "нет профиля или нет активности"
    if tenchat.get("is_active_30d"):
        tenchat_block = (
            f"активен за 30 дней ({tenchat.get('posts_last_30d')} постов)"
            + (" [mock-данные]" if tenchat.get("is_mock") else "")
        )

    return (
        f"- Сайт: {site_status}\n"
        f"- sitemap.xml: {_yes_no(http.get('sitemap_present'))}\n"
        f"- Live-чат на сайте (Jivo/Envybox/Talk-Me): "
        f"{_yes_no(http.get('has_jivosite') or http.get('has_envybox') or http.get('has_talk_me'))}\n"
        f"- Форма на сайте: {_yes_no(http.get('has_form'))}\n"
        f"- Кнопка WhatsApp/Telegram: "
        f"{_yes_no(http.get('has_whatsapp_button') or http.get('has_telegram_button'))}\n"
        f"- Онлайн-эквайринг: {_yes_no(http.get('has_acquiring'))}\n"
        f"- Yandex Maps: {yandex_block}\n"
        f"- Кросс-валидация ОКВЭД ↔ рубрика Yandex: {cv_block}\n"
        f"- hh.ru: {hh_block}\n"
        f"- TenChat: {tenchat_block}"
    )


def build_user_prompt(
    name: str,
    okved_main: str | None,
    revenue_rub: int | None,
    employees: int | None,
    features: dict[str, bool],
    enrichment: dict[str, Any],
    relax_threshold: bool,
    fio_director: str | None = None,
) -> str:
    """Собрать пользовательский промпт для одного лида."""
    score_result = compute_score(features, weights_version=WEIGHTS_VERSION_V2)
    okved_label = _OKVED_HINTS.get(okved_main or "", "—") if okved_main else "—"

    qualify_threshold = settings.qualify_score_threshold
    threshold_note = (
        f"ПРАВИЛО: если score >= {qualify_threshold} — is_qualified=true. "
        f"Если score < {qualify_threshold} — is_qualified=false, но 3 варианта "
        f"pitch ВСЁ РАВНО ОБЯЗАТЕЛЬНЫ (используй «soft_pitch» как основу для всех)."
    )

    greeting = format_greeting(fio_director)
    if greeting:
        greeting_line = (
            f"НАЧАЛО ПИСЬМА: первая строка КАЖДОГО варианта — «Здравствуйте, "
            f"{greeting}!». Затем с новой строки — содержательная часть."
        )
    else:
        greeting_line = (
            "НАЧАЛО ПИСЬМА: сразу к делу, БЕЗ «Здравствуйте» / «Добрый день» / "
            "«команда [Компания]». Первая фраза должна быть содержательной."
        )

    director_line = (
        f"- Руководитель: {fio_director}" if fio_director else "- Руководитель: неизвестен"
    )

    # Подсказка про вакансии: если есть signal → варианту vacancy_focus есть на что опереться.
    vacancy_hint = ""
    hh = (enrichment or {}).get("hh_ru") or {}
    if hh.get("sales_vacancies_count", 0) > 0:
        vacancy_hint = (
            f"\nВАЖНО: у компании есть {hh['sales_vacancies_count']} активных вакансий "
            f"«менеджер по продажам» за 30 дней — обязательно используй это в варианте "
            f"«vacancy_focus» («Заметил, вы расширяете команду продаж…»)."
        )

    return (
        "КОМПАНИЯ:\n"
        f"- Название: {name}\n"
        f"- ОКВЭД: {okved_main or '—'} ({okved_label})\n"
        f"- Выручка (₽/год): {revenue_rub if revenue_rub is not None else '—'}\n"
        f"- Сотрудников: {employees if employees is not None else '—'}\n"
        f"- Регион: Москва\n"
        f"{director_line}\n\n"
        "DIGITAL-СЛЕДЫ (Researcher):\n"
        f"{_enrichment_brief(enrichment)}\n\n"
        f"ТЕКУЩИЙ SCORE: {score_result.score}/{score_result.max_possible}\n"
        f"{threshold_note}\n\n"
        f"{greeting_line}{vacancy_hint}\n\n"
        "Сгенерируй РОВНО 3 варианта (vacancy_focus, pain_focus, soft_pitch) "
        "по схеме из system-промпта."
    )
