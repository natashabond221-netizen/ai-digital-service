"""Проверка текста письма кодом (этап 1.5, п. 2): что не так — по причине на строку."""
from __future__ import annotations

from backend.services.letter_check import check_letters

GOOD_BODY = (
    "Алексей Борисович, здравствуйте!\n\n"
    "Это письмо для руководителя «Рондо». Если решения принимаете не вы — перешлите, пожалуйста.\n\n"
    "Меня зовут Михаил, компания AI Digital Service — помогаем принимать обращения без потерь.\n\n"
    "Вы больше 20 лет на рынке, а 14 октября снизили сроки на раскрой. Вопрос: заявок стало больше?\n\n"
    "Спрашиваю, потому что вечером заказ можно оставить только формой обратного звонка.\n\n"
    "Как это выглядит у вас — можно попробовать самому: https://aidigitalservice.ru\n\n"
    "С уважением, Михаил\nAI Digital Service\n8 (919) 499-70-07 · aidigitalservice.ru"
)
GOOD_MSG = ("Здравствуйте! Меня зовут Михаил, компания AI Digital Service.\n\n"
            "Пишу Алексею Борисовичу или тому, кто у вас отвечает за заявки.\n\n"
            "Подскажите, заказы на раскрой у вас сейчас больше от частных мастеров или от мебельных цехов? "
            "Мы настраиваем помощника, который отвечает в мессенджерах за минуту и передаёт заявку менеджеру. "
            "Если интересно — расскажу коротко, как это устроено у похожих компаний.\n\n"
            "Если неактуально — просто скажите, больше не напишу.")


def _letters(body=GOOD_BODY, subject="«Рондо»: вопрос про вечерние заявки", msg=GOOD_MSG):
    return {"variants": [{"approach": "А", "subject": subject, "body": body}],
            "messenger": {"text": msg}}


def test_хорошее_письмо_и_сообщение_проходят():
    assert check_letters(_letters()) == {}


def test_длина():
    out = check_letters(_letters(body=GOOD_BODY + "\nещё" * 400, msg="Здравствуйте! Короткое."))
    assert any("длина" in r for r in out["А"])
    assert any("длина" in r for r in out["мессенджер"])


def test_слова_упрёка_и_проверки():
    body = GOOD_BODY.replace("Вопрос: заявок стало больше?",
                             "Вы видели, что у вас нет онлайн-записи? Как у вас сейчас клиенты записываются?")
    reasons = check_letters(_letters(body=body))["А"]
    assert any("«видели»" in r for r in reasons)
    assert any("«у вас нет»" in r for r in reasons)
    assert any("как у вас сейчас" in r for r in reasons)


def test_ссылки_письмо_одна_мессенджер_ни_одной():
    body = GOOD_BODY.replace("https://aidigitalservice.ru", "https://aidigitalservice.ru и https://demo.aidigitalservice.ru")
    msg = GOOD_MSG.replace("как это устроено", "как это устроено: https://aidigitalservice.ru")
    out = check_letters(_letters(body=body, msg=msg))
    assert any("ссыл" in r for r in out["А"])
    assert any("ссыл" in r for r in out["мессенджер"])


def test_деньги_восклицания_потому_что_пропуски():
    body = (GOOD_BODY.replace("Спрашиваю, потому что", "Пилот стоит 60 тыс. руб., а")
            .replace("Вопрос: заявок стало больше?", "Вопрос: заявок стало больше?! Отлично!")
            + "\n[телефон]")
    reasons = " ".join(check_letters(_letters(body=body))["А"])
    assert "сумма" in reasons and "восклицательн" in reasons and "потому что" in reasons and "[телефон]" in reasons


def test_тема_и_реклама_в_начале():
    body = GOOD_BODY.replace("Алексей Борисович, здравствуйте!", "Предлагаем скидку на помощника!")
    out = check_letters(_letters(body=body, subject="Предлагаю автоматизацию — выгодно " + "x" * 80))
    reasons = " ".join(out["А"])
    assert "тема" in reasons and "реклам" in reasons


# --- разбор по шаблону (16.11: «СВ-детейлинг» без номеров и заходов) -------------------------

import pytest  # noqa: E402

from backend.services.letter_check import check_razbor  # noqa: E402

GOOD_RAZBOR = {"summary": "корень", "razbor": {
    "hooks": [{"n": 1, "title": "Сроки"}, {"n": 2, "title": "FAQ"}],
    "approaches": [{"code": "А", "first_line": "Про сроки"}], "recommended": "А"}}


def test_разбор_по_шаблону_проходит():
    assert check_razbor(GOOD_RAZBOR) == []


def test_стоп_без_зацепок_проходит():
    assert check_razbor({"summary": "⚠ СТОП: дилер сети", "razbor": {"hooks": []}}) == []


@pytest.mark.parametrize("razbor,word", [
    ({"hooks": [{"title": "Сроки"}], "approaches": [{"code": "А", "first_line": "x"}]}, "номер"),
    ({"hooks": [{"n": 1, "title": "x"}, {"n": 1, "title": "y"}], "approaches": [{"code": "А", "first_line": "x"}]}, "повтор"),
    ({"hooks": [{"n": 1, "title": "x"}]}, "заход"),
    ({"hooks": [], "approaches": [{"code": "А", "first_line": "x"}]}, "зацеп"),
    ({"hooks": [{"n": 1, "title": ""}], "approaches": [{"code": "А", "first_line": "x"}]}, "назван"),
    ({"hooks": [{"n": 1, "title": "x"}], "approaches": [{"code": "А", "first_line": ""}]}, "первая фраза"),
    ({"hooks": [{"n": 1, "title": "x"}], "approaches": [{"code": "А", "first_line": "x"}], "recommended": "Б"}, "рекоменд"),
])
def test_разбор_не_по_шаблону(razbor, word):
    reasons = check_razbor({"summary": "корень", "razbor": razbor})
    assert reasons and any(word in r for r in reasons), reasons


def test_тема_с_названием_компании_и_без_слов_рассылки():
    """18.11: открывают 2 из 15 писем — тема про их дело, с названием, коротко."""
    from backend.services.letter_check import check_subject
    assert check_subject("«Золотой мебельщик»: вопрос про вечерние заявки", "ООО «Золотой мебельщик»") == []
    assert check_subject("Рондо: заявки с сайта ночью", "Рондо") == []
    assert any("нет названия" in r for r in check_subject("Вопрос про вечерние заявки", "Рондо"))
    assert any("рассылка" in r for r in check_subject("Рондо: автоматизация заявок", "Рондо"))
    assert any("рассылка" in r for r in check_subject("Рондо: ИИ для заявок", "Рондо"))
    assert any("рассылка" in r for r in check_subject("Предложение для Рондо", "Рондо"))
    assert any("знаков" in r for r in check_subject("Рондо: " + "очень длинная тема " * 4, "Рондо"))
    assert check_subject("Рондо: заявки", None) == []          # без названия компании — не проверяем


def test_письмо_заказчику_от_имени_михаила(monkeypatch):
    """Имя отправителя письма заказчику — «Михаил Горбунов»; остальные письма — общее имя."""
    from backend.channels import email_smtp
    from backend.core.settings import settings
    monkeypatch.setattr(settings, "email_from", "mikhail@aidigitalservice.ru")
    monkeypatch.setattr(settings, "email_from_name", "AI Digital Service")
    m = email_smtp._собрать("a@b.ru", "Х", "Тема", "Текст", от_кого=settings.prospect_from_name)
    assert m["From"].addresses[0].display_name == "Михаил Горбунов"
    assert email_smtp._собрать("a@b.ru", "Х", "Тема", "Текст")["From"].addresses[0].display_name == "AI Digital Service"
