import pytest
from backend.agents.hunter.email_classifier import classify_email, classify_all, EmailClass


@pytest.mark.parametrize("email,expected_class,expected_score", [
    ("petrov@company.ru", EmailClass.PERSONAL, 100),
    ("s.ivanov@company.ru", EmailClass.PERSONAL, 100),
    ("ivanov_s@company.ru", EmailClass.PERSONAL, 100),
    ("ceo@company.ru", EmailClass.EXECUTIVE, 80),
    ("director@company.ru", EmailClass.EXECUTIVE, 80),
    ("founder@company.ru", EmailClass.EXECUTIVE, 80),
    ("sales@company.ru", EmailClass.ROLE_WARM, 50),
    ("office@company.ru", EmailClass.ROLE_WARM, 50),
    ("info@company.ru", EmailClass.ROLE_COLD, 20),
    ("contact@company.ru", EmailClass.ROLE_COLD, 20),
    ("support@company.ru", EmailClass.ROLE_COLD, 20),
    ("noreply@company.ru", EmailClass.NOREPLY, 0),
    ("no-reply@company.ru", EmailClass.NOREPLY, 0),
    ("newsletter@company.ru", EmailClass.NOREPLY, 0),
    ("ivanov_sales@company.ru", EmailClass.PERSONAL, 100),
    ("sales_manager@company.ru", EmailClass.ROLE_WARM, 50),
    ("ceo_office@company.ru", EmailClass.EXECUTIVE, 80),
    ("a@company.ru", EmailClass.ROLE_COLD, 20),
    ("12345@company.ru", EmailClass.ROLE_COLD, 20),
])
def test_classify_email(email, expected_class, expected_score):
    res = classify_email(email)
    assert res.email_class == expected_class
    assert res.score == expected_score


@pytest.mark.parametrize("bad", [None, "", 123, []])
def test_classify_email_invalid_input_is_role_cold(bad):
    res = classify_email(bad)
    assert res.email_class == EmailClass.ROLE_COLD
    assert res.score == 20
    assert res.is_public_provider is False


def test_is_public_provider():
    assert classify_email("ivanov@gmail.com").is_public_provider is True
    assert classify_email("ivanov@yandex.ru").is_public_provider is True
    assert classify_email("ivanov@company.ru").is_public_provider is False


def test_classify_all_picks_best_and_drops_noreply():
    emails = ["info@company.ru", "noreply@company.ru", "s.ivanov@company.ru", "sales@company.ru"]
    res = classify_all(emails)
    assert res.chosen_email == "s.ivanov@company.ru"
    assert res.chosen_class == EmailClass.PERSONAL
    assert "noreply@company.ru" not in res.classified[EmailClass.ROLE_COLD]
    assert "info@company.ru" in res.classified[EmailClass.ROLE_COLD]


def test_classify_all_prefers_corporate_over_public_at_equal_score():
    res = classify_all(["ivanov@gmail.com", "petrov@company.ru"])
    assert res.chosen_email == "petrov@company.ru"


def test_classify_all_empty_returns_none():
    res = classify_all([])
    assert res.chosen_email is None
    assert res.chosen_class is None


# --- Sprint 15.1: website_from_email fallback ---

@pytest.mark.parametrize("email,expected", [
    ("ekbsales@fiera.ru", "https://fiera.ru"),
    ("info@company.ru", "https://company.ru"),
    ("a.petrov@sub.domain.com", "https://sub.domain.com"),
    # freemail-провайдеры -> не сайт компании
    ("ivanov@gmail.com", None),
    ("petrov@mail.ru", None),
    ("user@yandex.ru", None),
    # мусор -> None
    ("", None),
    ("no-at-sign", None),
    (None, None),
])
def test_website_from_email(email, expected):
    from backend.agents.hunter.email_classifier import website_from_email
    assert website_from_email(email) == expected
