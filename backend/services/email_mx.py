"""MX-валидация домена email для холодной формы.

fail-open: при сбое DNS (таймаут/сеть) пропускаем заявку — не теряем
живого клиента из-за нашего DNS-сбоя; спам тогда ловит rate-limit.
"""
from __future__ import annotations

import dns.resolver
from loguru import logger


def has_mx_record(email: str) -> bool:
    """True если у домена есть MX (или при сбое DNS — fail-open).

    False только при уверенном отсутствии MX (NXDOMAIN/NoAnswer) или
    явно битом email.
    """
    if not email or "@" not in email:
        return False
    domain = email.rsplit("@", 1)[1].strip().lower()
    if not domain:
        return False
    try:
        answers = dns.resolver.resolve(domain, "MX")
        return bool(answers)
    except (dns.resolver.NoAnswer, dns.resolver.NXDOMAIN, dns.resolver.NoNameservers):
        return False
    except Exception as exc:  # таймаут, сеть, всё прочее — fail-open
        logger.warning("MX-проверка fail-open для {}: {}", domain, exc)
        return True
