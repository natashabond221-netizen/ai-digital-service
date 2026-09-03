"""Управление подписчиками Studio: выдать код, продлить, отключить, показать расход.

Полноценной авторизации в проекте нет — личностью служит персональный код
доступа (`subscribers`), и выдаётся он вручную, ровно как обещает лендинг
(«после регистрации активируем доступ вручную»). Этот скрипт — весь
интерфейс администрирования подписок.

Лимиты по умолчанию берутся из тарифа (docs/product/CLAUDE_CODE_HANDOFF.md,
раздел 5), но их можно переопределить: разовые исключения («докупил два
клипа») решаются правкой строки, а не кода.

Запуск:
    PYTHONPATH=. python3 scripts/subscribers.py add "Пётр Ведущий" --tariff tamada
    PYTHONPATH=. python3 scripts/subscribers.py list
    PYTHONPATH=. python3 scripts/subscribers.py show tamada-a3f9c1
    PYTHONPATH=. python3 scripts/subscribers.py extend tamada-a3f9c1 --months 1
    PYTHONPATH=. python3 scripts/subscribers.py off tamada-a3f9c1
"""
from __future__ import annotations

import argparse
import secrets
import sys
from datetime import datetime, timezone

from sqlalchemy import select

from backend.core import quotas
from backend.db.models import Subscriber
from backend.db.session import get_session

# Лимиты тарифов — раздел 5.3 handoff-документа. Цифры выведены из
# себестоимости (клип ≈ 334 ₽) при целевой марже 70%.
TARIFFS = {
    "start":  {"songs": 3,   "clips": 0},
    "author": {"songs": 10,  "clips": 1},
    "studio": {"songs": 50,  "clips": 3},
    "tamada": {"songs": 100, "clips": 6},
}


def _new_code(tariff: str) -> str:
    """Придумывает код доступа: тариф плюс случайный хвост.

    Тариф в коде — чтобы по одному взгляду на строку было видно, кому он
    выдан. Хвост из `secrets`, а не из имени: код подбираемым быть не
    должен, за ним чужие деньги.

    Args:
        tariff: имя тарифа.

    Returns:
        Код вида `tamada-a3f9c1`.
    """
    return f"{tariff}-{secrets.token_hex(3)}"


def cmd_add(args: argparse.Namespace) -> None:
    """Заводит подписчика и печатает выданный код."""
    if args.tariff not in TARIFFS:
        sys.exit(f"неизвестный тариф {args.tariff}; есть: {', '.join(TARIFFS)}")
    limits = TARIFFS[args.tariff]
    code = args.code or _new_code(args.tariff)
    with get_session() as s:
        if s.execute(select(Subscriber)
                     .where(Subscriber.invite_code == code)).scalars().first():
            sys.exit(f"код {code} уже занят")
        sub = Subscriber(
            invite_code=code, name=args.name, tariff=args.tariff,
            clips_limit=args.clips if args.clips is not None else limits["clips"],
            songs_limit=args.songs if args.songs is not None else limits["songs"],
            expires_at=quotas.shift_months(datetime.now(timezone.utc),
                                            args.months) if args.months else None,
            note=args.note)
        s.add(sub)
        s.commit()
        print(f"выдан код: {code}")
        print(f"  {sub.name} · тариф {sub.tariff} · "
              f"песен {sub.songs_limit}, клипов {sub.clips_limit}/мес")
        print(f"  действует до: {sub.expires_at or 'бессрочно'}")


def cmd_list(args: argparse.Namespace) -> None:
    """Показывает подписчиков с расходом за текущий период."""
    with get_session() as s:
        subs = s.execute(select(Subscriber)
                         .order_by(Subscriber.created_at.desc())).scalars().all()
        if not subs:
            print("подписчиков нет")
            return
        for sub in subs:
            mark = " " if sub.is_active else "×"
            clips = quotas.clips_used(s, sub)
            songs = quotas.songs_used(s, sub)
            until = sub.expires_at.date() if sub.expires_at else "бессрочно"
            print(f"{mark} {sub.invite_code:<20} {sub.name[:20]:<20} "
                  f"{sub.tariff:<8} клипы {clips}/{sub.clips_limit}  "
                  f"песни {songs}/{sub.songs_limit}  до {until}")


def cmd_show(args: argparse.Namespace) -> None:
    """Печатает подробности по одному подписчику."""
    with get_session() as s:
        sub = _find(s, args.code)
        print(f"{sub.name} · {sub.invite_code}")
        print(f"  тариф:      {sub.tariff}")
        print(f"  активен:    {'да' if sub.is_active else 'НЕТ'}")
        print(f"  активирован:{sub.activated_at}")
        print(f"  до:         {sub.expires_at or 'бессрочно'}")
        print(f"  период с:   {quotas.period_start(sub)}")
        print(f"  клипы:      {quotas.clips_used(s, sub)} из {sub.clips_limit}")
        print(f"  песни:      {quotas.songs_used(s, sub)} из {sub.songs_limit}")
        if sub.note:
            print(f"  заметка:    {sub.note}")


def cmd_extend(args: argparse.Namespace) -> None:
    """Продлевает подписку на N месяцев от текущей даты окончания.

    Отсчёт ведётся от `expires_at`, а не от «сейчас»: продление за неделю
    до конца не должно съедать оплаченный остаток.
    """
    with get_session() as s:
        sub = _find(s, args.code)
        base = sub.expires_at or datetime.now(timezone.utc)
        if base < datetime.now(timezone.utc):
            base = datetime.now(timezone.utc)
        sub.expires_at = quotas.shift_months(base, args.months)
        sub.is_active = True
        s.commit()
        print(f"{sub.invite_code}: продлён до {sub.expires_at}")


def cmd_off(args: argparse.Namespace) -> None:
    """Отключает код, не удаляя историю генераций."""
    with get_session() as s:
        sub = _find(s, args.code)
        sub.is_active = False
        s.commit()
        print(f"{sub.invite_code}: отключён")


def _find(s, code: str) -> Subscriber:
    """Находит подписчика по коду или завершает работу с ошибкой."""
    sub = s.execute(select(Subscriber)
                    .where(Subscriber.invite_code == code)).scalars().first()
    if sub is None:
        sys.exit(f"код {code} не найден")
    return sub


def main() -> None:
    """Разбирает аргументы и выполняет команду."""
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("add", help="выдать код")
    a.add_argument("name", help="кому выдан (для вас, наружу не отдаётся)")
    a.add_argument("--tariff", default="tamada", help=f"один из {', '.join(TARIFFS)}")
    a.add_argument("--months", type=int, default=1, help="на сколько месяцев (0 — бессрочно)")
    a.add_argument("--code", help="задать код вручную")
    a.add_argument("--clips", type=int, help="переопределить лимит клипов")
    a.add_argument("--songs", type=int, help="переопределить лимит песен")
    a.add_argument("--note", default="", help="заметка")
    a.set_defaults(func=cmd_add)

    l = sub.add_parser("list", help="все подписчики с расходом")
    l.set_defaults(func=cmd_list)

    sh = sub.add_parser("show", help="подробности по коду")
    sh.add_argument("code")
    sh.set_defaults(func=cmd_show)

    e = sub.add_parser("extend", help="продлить подписку")
    e.add_argument("code")
    e.add_argument("--months", type=int, default=1)
    e.set_defaults(func=cmd_extend)

    o = sub.add_parser("off", help="отключить код")
    o.add_argument("code")
    o.set_defaults(func=cmd_off)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
