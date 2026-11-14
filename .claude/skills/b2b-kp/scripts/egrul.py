"""Юрлицо по ЕГРЮЛ/ЕГРИП ФНС: название, ИНН, ОГРН, руководитель — по названию или ИНН.

    python3 -I egrul.py "<название или ИНН>" [--city Пермь]

Открытый поиск egrul.nalog.ru (то, что видит посетитель сайта ФНС), без капчи. Нужен для
обращения в письме по И.О. руководителя (правило тона 05.11). Поиск по названию находит
однофамильцев: совпадение подтверждать ИНН с сайта или городом. Только стандартная библиотека.
"""
from __future__ import annotations

import argparse
import json
import time
import urllib.error
import urllib.parse
import urllib.request

UA = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}
# Коды регионов ФНС для городов, где мы ищем; нет города — поиск по всей России.
REGIONS = {"пермь": "59", "москва": "77", "санкт-петербург": "78", "екатеринбург": "66",
           "казань": "16", "новосибирск": "54", "тюмень": "72", "уфа": "02", "челябинск": "74",
           "нижний новгород": "52", "самара": "63", "краснодар": "23", "ижевск": "18",
           "киров": "43", "омск": "55", "ростов-на-дону": "61", "воронеж": "36"}


def region(city: str | None) -> str | None:
    """Код региона ФНС по городу или None."""
    return REGIONS.get((city or "").strip().lower())


def active(rows: list[dict]) -> list[dict]:
    """Только действующие (без даты прекращения), с руководителем; у ИП руководитель — «ИП».

    Args:
        rows: строки ответа поиска ФНС (n, c, i, o, g, r, e, k).
    """
    out = []
    for r in rows:
        if r.get("e"):
            continue
        out.append({"name": r.get("c") or r.get("n"), "inn": r.get("i"), "ogrn": r.get("o"),
                    "head": r.get("g") or ("ИП" if r.get("k") == "fl" else "не указан"),
                    "registered": r.get("r")})
    return out


def search(query: str, city: str | None = None) -> list[dict]:
    """Поиск в ЕГРЮЛ/ЕГРИП.

    Raises:
        urllib.error.URLError: ФНС недоступна.
        RuntimeError: ФНС попросила капчу.
    """
    form = {"query": query, "PreventChromeAutocomplete": ""}
    if region(city) and not query.isdigit():
        form["region"] = region(city)
    req = urllib.request.Request("https://egrul.nalog.ru/", data=urllib.parse.urlencode(form).encode(),
                                 headers=UA)
    token = json.loads(urllib.request.urlopen(req, timeout=20).read())
    if token.get("captchaRequired"):
        raise RuntimeError("ФНС просит капчу")
    time.sleep(1)
    res = urllib.request.urlopen(urllib.request.Request(
        f"https://egrul.nalog.ru/search-result/{token['t']}", headers=UA), timeout=20)
    return json.loads(res.read()).get("rows", [])


def main() -> None:
    """Печатает до 8 действующих юрлиц; сбой — строка «не получено»."""
    ap = argparse.ArgumentParser()
    ap.add_argument("query")
    ap.add_argument("--city")
    a = ap.parse_args()
    try:
        found = active(search(a.query, a.city))
    except (urllib.error.URLError, TimeoutError, RuntimeError, ValueError, KeyError) as e:
        print(f"не получено ({e})")
        return
    print(f"ЕГРЮЛ/ЕГРИП «{a.query}»" + (f", регион {region(a.city)}" if region(a.city) else "") +
          f": действующих {len(found)}")
    for f in found[:8]:
        print(f"- {f['name']} · ИНН {f['inn']} · ОГРН {f['ogrn']} · {f['head']} · рег. {f['registered']}")


if __name__ == "__main__":
    main()
