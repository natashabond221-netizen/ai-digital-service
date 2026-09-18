"""Выдать доступ в Studio руками: человек заплатил переводом на карту.

Нужен, пока платёжка не подключена: Продамус ещё не ответил, а продавать
можно уже сейчас. Скрипт делает ровно то же, что сделает вебхук платежа —
заводит человека, начисляет квоту тарифа и шлёт письмо со ссылкой.

Запуск:

    python3 -m scripts.grant_access --email ivan@mail.ru --name Иван \
        --tariff bundle

    # посмотреть, что будет, ничего не меняя и не отправляя письмо
    python3 -m scripts.grant_access --email ivan@mail.ru --tariff song --dry-run

    # выдать доступ, но письмо не слать (ссылку показать в консоли)
    python3 -m scripts.grant_access --email ivan@mail.ru --tariff song --no-email

⚠ Согласия. Человек, заплативший переводом, оферту и политику в форме не
отмечал. Запускать скрипт можно, только если он подтвердил согласие
перепиской (письмо, сообщение) — её надо сохранить. Иначе мы обрабатываем
персональные данные без основания.
"""
from __future__ import annotations

import argparse
import asyncio
import sys

from backend.core import access, access_email
from backend.core.settings import settings
from backend.db.session import get_session


def main() -> int:
    """Разбирает аргументы и выдаёт доступ.

    Returns:
        Код возврата процесса: 0 — успех, 1 — ошибка.
    """
    p = argparse.ArgumentParser(
        description="Выдать доступ в Studio после оплаты переводом")
    p.add_argument("--email", required=True, help="почта покупателя")
    p.add_argument("--name", default="", help="как обращаться в письме")
    p.add_argument("--tariff", required=True, choices=sorted(access.TARIFFS),
                   help="что куплено")
    p.add_argument("--docs-version", default="",
                   help="редакция оферты и политики, которую принял человек")
    p.add_argument("--dry-run", action="store_true",
                   help="показать, что будет, ничего не меняя")
    p.add_argument("--no-email", action="store_true",
                   help="выдать доступ, но письмо не слать")
    args = p.parse_args()

    limits = access.TARIFFS[args.tariff]
    print(f"Тариф {args.tariff}: песен {limits['songs']}, "
          f"клипов {limits['clips']}")

    if args.dry_run:
        print(f"[проба] доступ для {args.email} НЕ выдан, письмо НЕ отправлено")
        return 0

    # Согласия проставляются вручную: человек подтвердил их перепиской, а
    # не формой. Это осознанное отступление, поэтому оно видно в консоли.
    print("⚠ Согласия проставляются как подтверждённые перепиской — "
          "сохраните её")

    with get_session() as db:
        try:
            user, token = access.grant_access(
                db, email=args.email, name=args.name, tariff=args.tariff,
                consents={"oferta": True, "pd": True, "cross_border": True},
                ip="", docs_version=args.docs_version)
        except ValueError as e:
            print(f"ОШИБКА: {e}", file=sys.stderr)
            return 1
        # Поля снимаем ВНУТРИ сессии: после выхода из блока объект
        # отвязывается, и обращение к нему падает DetachedInstanceError.
        email, name = user.email, user.name

    link = f"{settings.api_base_url}/auth/enter?token={token}"
    print(f"Доступ выдан: {email}")
    print(f"Ссылка (одноразовая, 7 дней):\n{link}")

    if args.no_email:
        print("Письмо не отправлено — передайте ссылку сами")
        return 0

    ok = asyncio.run(access_email.send_access_email(
        email=email, name=name, link=link, tariff=args.tariff))
    if ok:
        print("Письмо отправлено")
        return 0
    print("⚠ Письмо НЕ отправлено — передайте ссылку выше вручную",
          file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
