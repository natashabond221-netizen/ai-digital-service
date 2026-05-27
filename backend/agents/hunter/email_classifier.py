"""Классификация email по качеству контакта для Hunter (Sprint 14).

Чистые функции, без I/O. personal/executive — пишем сразу; role_cold — карантин.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum


class EmailClass(str, Enum):
    PERSONAL = "personal"
    EXECUTIVE = "executive"
    ROLE_WARM = "role_warm"
    ROLE_COLD = "role_cold"
    NOREPLY = "noreply"


CLASS_SCORE = {
    EmailClass.PERSONAL: 100,
    EmailClass.EXECUTIVE: 80,
    EmailClass.ROLE_WARM: 50,
    EmailClass.ROLE_COLD: 20,
    EmailClass.NOREPLY: 0,
}

EXECUTIVE_TOKENS = ("ceo", "director", "gendir", "gd", "founder", "owner",
                    "boss", "head", "rukovoditel", "dir")
ROLE_WARM_TOKENS = ("sales", "partners", "partner", "business", "b2b",
                    "manager", "office", "clients", "client", "dogovor")
ROLE_COLD_TOKENS = ("info", "mail", "contact", "contacts", "hello", "feedback",
                    "support", "help", "welcome", "secretary", "reception")
NOREPLY_TOKENS = ("noreply", "no-reply", "donotreply", "do-not-reply",
                  "notification", "notifications", "news", "newsletter",
                  "auto", "robot")

PUBLIC_PROVIDERS = ("gmail.com", "yandex.ru", "ya.ru", "mail.ru", "bk.ru",
                    "inbox.ru", "list.ru", "rambler.ru", "outlook.com", "hotmail.com")

# Имя/фамилия: только буквы, опционально один разделитель (. или _).
_PERSONAL_RE = re.compile(r"^[a-z]+[._]?[a-z]*$")


@dataclass
class EmailClassification:
    email: str
    email_class: EmailClass
    score: int
    is_public_provider: bool


@dataclass
class ClassifyAllResult:
    chosen_email: str | None = None
    chosen_class: EmailClass | None = None
    chosen_score: int = 0
    chosen_is_public_provider: bool = False
    classified: dict[EmailClass, list[str]] = field(default_factory=dict)


def _local_and_domain(email: str) -> tuple[str, str]:
    low = email.strip().lower()
    local, _, domain = low.partition("@")
    return local, domain


def classify_email(email: str) -> EmailClassification:
    local, domain = _local_and_domain(email)
    is_public = domain in PUBLIC_PROVIDERS

    if any(tok in local for tok in NOREPLY_TOKENS):
        cls = EmailClass.NOREPLY
    elif _is_personal_with_suffix(local):
        # name_role or role_name patterns like ivanov_sales, s_manager — personal wins
        cls = EmailClass.PERSONAL
    elif any(_token_match(local, t) for t in EXECUTIVE_TOKENS):
        cls = EmailClass.EXECUTIVE
    elif any(_token_match(local, t) for t in ROLE_WARM_TOKENS):
        cls = EmailClass.ROLE_WARM
    elif any(_token_match(local, t) for t in ROLE_COLD_TOKENS):
        cls = EmailClass.ROLE_COLD
    elif _PERSONAL_RE.match(local) and not local.isdigit() and len(local) >= 3:
        cls = EmailClass.PERSONAL
    else:
        cls = EmailClass.ROLE_COLD

    return EmailClassification(
        email=email.strip().lower(),
        email_class=cls,
        score=CLASS_SCORE[cls],
        is_public_provider=is_public,
    )


def _is_personal_with_suffix(local: str) -> bool:
    """True if local has separator and at least one part looks like a personal name.

    Example: ivanov_sales -> ['ivanov', 'sales'] -> 'ivanov' is not a known role token.
    Single-part locals are NOT handled here (handled by PERSONAL_RE branch).
    """
    if "." not in local and "_" not in local:
        return False
    parts = re.split(r"[._]", local)
    if len(parts) < 2:
        return False
    all_role_tokens = EXECUTIVE_TOKENS + ROLE_WARM_TOKENS + ROLE_COLD_TOKENS + NOREPLY_TOKENS
    # A part is a "name part" if: only letters, >=2 chars, not a known role token
    for part in parts:
        if re.match(r"^[a-z]{2,}$", part) and part not in all_role_tokens:
            return True
    return False


def _token_match(local: str, token: str) -> bool:
    """Токен встречается как целое слово или с разделителем."""
    return local == token or local.startswith(token + ".") or local.startswith(token + "_") \
        or local.startswith(token + "-") or local.endswith("." + token) or local.endswith("_" + token)


def classify_all(emails: list[str]) -> ClassifyAllResult:
    seen: set[str] = set()
    classifications: list[EmailClassification] = []
    for e in emails:
        norm = e.strip().lower()
        if not norm or "@" not in norm or norm in seen:
            continue
        seen.add(norm)
        classifications.append(classify_email(norm))

    result = ClassifyAllResult(classified={c: [] for c in EmailClass})
    for c in classifications:
        result.classified[c.email_class].append(c.email)

    candidates = [c for c in classifications if c.email_class != EmailClass.NOREPLY]
    if not candidates:
        return result

    candidates.sort(key=lambda c: (-c.score, c.is_public_provider))
    best = candidates[0]
    result.chosen_email = best.email
    result.chosen_class = best.email_class
    result.chosen_score = best.score
    result.chosen_is_public_provider = best.is_public_provider
    return result
