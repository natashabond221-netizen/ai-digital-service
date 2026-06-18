from __future__ import annotations

from unittest.mock import patch

import dns.resolver

from backend.services.email_mx import has_mx_record


def test_valid_domain_has_mx():
    with patch("backend.services.email_mx.dns.resolver.resolve", return_value=["mx"]):
        assert has_mx_record("user@example.ru") is True


def test_no_mx_returns_false():
    with patch(
        "backend.services.email_mx.dns.resolver.resolve",
        side_effect=dns.resolver.NoAnswer,
    ):
        assert has_mx_record("user@nodomain.tld") is False


def test_nxdomain_returns_false():
    with patch(
        "backend.services.email_mx.dns.resolver.resolve",
        side_effect=dns.resolver.NXDOMAIN,
    ):
        assert has_mx_record("user@doesnotexist.tld") is False


def test_dns_timeout_fail_open():
    # DNS-сбой на НАШЕЙ стороне → не теряем живого клиента → True
    with patch(
        "backend.services.email_mx.dns.resolver.resolve",
        side_effect=dns.resolver.Timeout,
    ):
        assert has_mx_record("user@example.ru") is True


def test_malformed_email_false():
    assert has_mx_record("not-an-email") is False
    assert has_mx_record("") is False
