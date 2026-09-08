"""Ранжирование карточек 2ГИС под холодный обзвон.

Читает CSV-выгрузку датасета Apify и раскладывает компании по приоритету
для звонка. Приоритет — не «без сайта» (в мебели таких меньшинства), а
сочетание видимой боли и платёжеспособности.

Запуск:
    python scripts/rank_leads_2gis.py ~/Downloads/dataset_....csv
"""
from __future__ import annotations

import csv
import json
import re
import sys
from collections import Counter

# Сети и федералы — не наши клиенты: решение принимают не в Перми.
CHAIN_MIN_BRANCHES = 3
# Мало отзывов = мало данных, судить не о чем; много при низком рейтинге = боль.
PAIN_MIN_REVIEWS = 10
PAIN_MAX_SCORE = 4.3


def _f(value: str) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _i(value: str) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def _site(row: dict) -> str | None:
    """Настоящий сайт компании. Отсеиваем суррогаты.

    ⚠ `2gis.biz`, `tilda.ws`, `taplink.cc`, `max.ru`, `vk.link` — это НЕ сайт,
    а визитка-заглушка. `jivo.chat` — вообще виджет чата, попавший в поле сайта.
    Для оффера «у вас нет сайта» они равны отсутствию сайта.
    """
    fake = ("2gis.biz", "jivo.chat", "tilda.ws", "taplink.cc", "max.ru",
            "vk.link", "pulscen.ru", "2gis.tilda")
    for key in ("website/0", "website/1", "website/2", "website"):
        url = (row.get(key) or "").strip()
        if url and not any(f in url for f in fake):
            return url
    return None


def _phone(row: dict) -> str | None:
    for key in ("phoneValue/0", "phoneValue/1", "phoneValue"):
        v = (row.get(key) or "").strip()
        if v:
            return v.split(",")[0]
    return None


def _messengers(row: dict) -> list[str]:
    out = []
    for key, label in (("socials/whatsapp/0", "WA"), ("socials/telegram/0", "TG"),
                       ("socials/vk/0", "VK")):
        if (row.get(key) or "").strip():
            out.append(label)
    return out


def _rubrics(row: dict) -> list[str]:
    return [row[f"rubrics/{i}"] for i in range(6)
            if row.get(f"rubrics/{i}", "").strip()]


def classify(row: dict) -> dict | None:
    """Разобрать карточку в лид. None — если это не наш клиент."""
    branches = _i(row.get("brand/branchCount", ""))
    title = (row.get("title") or "").strip()
    if not title:
        return None

    site = _site(row)
    phone = _phone(row)
    score = _f(row.get("totalScore", ""))
    reviews = _i(row.get("reviewsCount", ""))
    is_chain = branches >= CHAIN_MIN_BRANCHES

    # Видимая боль: люди идут, а довольных мало.
    painful = bool(score and score < PAIN_MAX_SCORE and reviews >= PAIN_MIN_REVIEWS)

    if is_chain:
        bucket = "chain"          # сеть — решают не здесь
    elif not phone:
        bucket = "no_phone"       # звонить некуда
    elif painful and not site:
        bucket = "hot"            # боль видна + сайта нет
    elif painful:
        bucket = "pain"           # боль видна, сайт есть
    elif not site:
        bucket = "no_site"        # сайта нет, репутация в порядке
    else:
        bucket = "ok"             # всё есть — заходить нечем

    return {
        "title": title,
        "phone": phone,
        "site": site,
        "score": score,
        "reviews": reviews,
        "branches": branches,
        "address": (row.get("address") or "").strip(),
        "messengers": _messengers(row),
        "rubrics": _rubrics(row),
        "hours_sat": (row.get("working_hours/Sat/from") or "").strip(),
        "url": (row.get("url") or "").strip(),
        "bucket": bucket,
        "painful": painful,
    }


def main() -> None:
    path = sys.argv[1] if len(sys.argv) > 1 else None
    if not path:
        print(__doc__)
        sys.exit(1)

    with open(path, encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))

    leads, seen = [], set()
    for row in rows:
        lead = classify(row)
        if not lead:
            continue
        # Один бизнес = один звонок, даже если у него несколько точек в выдаче.
        key = lead["phone"] or lead["title"]
        if key in seen:
            continue
        seen.add(key)
        leads.append(lead)

    stats = Counter(l["bucket"] for l in leads)
    print(f"Строк в CSV: {len(rows)} | уникальных бизнесов: {len(leads)}")
    for k, v in stats.most_common():
        print(f"  {k:10} {v}")

    order = {"hot": 0, "pain": 1, "no_site": 2, "ok": 3, "chain": 4, "no_phone": 5}
    leads.sort(key=lambda l: (order[l["bucket"]], -(l["reviews"] or 0)))

    out = "/Users/mihailgorbunov/Desktop/Project_AI_gigital_service/scratchpad/leads_perm.json"
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(leads, fh, ensure_ascii=False, indent=1)
    print(f"\n→ {out}")

    for b in ("hot", "pain", "no_site"):
        sel = [l for l in leads if l["bucket"] == b]
        print(f"\n{'=' * 66}\n{b.upper()} ({len(sel)})")
        for l in sel[:15]:
            mark = f"★{l['score']} ({l['reviews']})" if l["score"] else ""
            print(f"  {l['title'][:40]:40} {l['phone'] or '—':16} {mark}")


if __name__ == "__main__":
    main()
