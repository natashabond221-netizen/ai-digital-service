"""Тесты подписи ссылок на клип: перебор ID не даёт доступа."""
import time

import pytest

from backend.core import clip_signing as cs


@pytest.fixture(autouse=True)
def _secret(monkeypatch):
    monkeypatch.setattr(cs.settings, "audit_hmac_secret", "test-secret-value")


def test_sign_and_verify_roundtrip():
    url = cs.sign_clip_url("abc-123")
    assert "exp=" in url and "sig=" in url
    exp = int(url.split("exp=")[1].split("&")[0])
    sig = url.split("sig=")[1]
    assert cs.verify_clip_sig("abc-123", exp, sig) is True


def test_other_clip_id_rejected():
    """Подпись от одного клипа не открывает другой — защита от перебора."""
    url = cs.sign_clip_url("abc-123")
    exp = int(url.split("exp=")[1].split("&")[0])
    sig = url.split("sig=")[1]
    assert cs.verify_clip_sig("other-999", exp, sig) is False


def test_expired_rejected():
    assert cs.verify_clip_sig("abc-123", int(time.time()) - 10, "x") is False


def test_tampered_sig_rejected():
    url = cs.sign_clip_url("abc-123")
    exp = int(url.split("exp=")[1].split("&")[0])
    assert cs.verify_clip_sig("abc-123", exp, "AAAA") is False


def test_missing_secret_raises_on_sign(monkeypatch):
    """Без секрета подписать нельзя — падаем, а не отдаём без защиты."""
    monkeypatch.setattr(cs.settings, "audit_hmac_secret", "")
    with pytest.raises(RuntimeError):
        cs.sign_clip_url("abc-123")


def test_missing_secret_raises_on_verify(monkeypatch):
    """Отсутствие секрета — ошибка конфигурации, а не «неверная подпись».

    Молчаливый False на проде выглядел бы как «все ссылки битые» без
    единой подсказки о причине.
    """
    monkeypatch.setattr(cs.settings, "audit_hmac_secret", "")
    with pytest.raises(RuntimeError):
        cs.verify_clip_sig("abc-123", int(time.time()) + 60, "whatever")


def test_default_ttl_is_short():
    """Ссылку нельзя отозвать, поэтому срок жизни держим коротким."""
    url = cs.sign_clip_url("abc-123")
    exp = int(url.split("exp=")[1].split("&")[0])
    assert exp - int(time.time()) <= 72 * 3600
