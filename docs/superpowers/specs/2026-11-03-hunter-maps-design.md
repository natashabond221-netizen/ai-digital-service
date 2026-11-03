# Hunter «Найти по картам» — схема

03.11.2026, решение Михаила. DaData-режим Hunter (ОКВЭД → ИНН → поиск в 2ГИС по названию)
признан тупиком 06.08; нужны списки живых бизнесов **с сайтами**, чтобы скилл /b2b-kp
разбирал их и писал письма.

## Поток
```
Панель «🔎 Hunter» → «Найти по картам»: ниша (слова), города, карточек на город
  → POST /hunter/maps-jobs (кнопка = разрешение на трату, сверху дневной лимит Apify)
  → фон: на каждый город один запуск актора 2ГИС (query=[ниша], locationQuery=город)
  → карточки → фильтр: сеть (brand.branchCount ≥ 3) — мимо; заглушка вместо сайта = нет сайта;
    уже есть в prospects (source=2gis, source_id=id) — мимо
  → prospects со статусом queued (без Telegram), карта в razbor.card
  → итог прогона в hunter_jobs.stats: найдено / с сайтом / только телефон / сети / дубли / $.
Скилл /b2b-kp берёт очередь: GET /leads/prospects?status=queued — сначала с сайтом.
```

## Данные карточки → prospects
`source="2gis"`, `source_id=id`, `name=title`, `city=city|region`, `website` — первый
настоящий из `website[]` (заглушки: 2gis.biz, tilda.ws, taplink.cc, max.ru, vk.link,
pulscen.ru, jivo.chat), `email` — первый из `email`, `phone` — первый из `phoneValue`.
`razbor = {"card": {rating: totalScore, reviews: reviewsCount, rubrics, socials, url, niche,
has_site, stub_site}}`, `summary` — одна строка («★4.2 · 36 отзывов · сайт есть · WA, VK»).

## Деньги
~$0.03 за запуск + ~$0.0045 за карточку с контактами. Потолок на запуск —
`maxTotalChargeUsd` = карточек × 0.006 + 0.05; суммарно не больше дневного бюджета
(`apify_budget`). Оценку панель показывает до кнопки.

## Вне шага
Яндекс Карты (другой актор — разведка контракта и цены), СНГ (домены 2gis.kz и т. п.).
