# Промпты для генерации ассетов сайта-витрины (nano-banana / Google)

**Дата:** 2026-06-19 (переписано на EN после сравнения генераторов)
**Генератор:** nano-banana (Google, на базе Gemini) — даёт заметно лучшее качество, чем Кандинский
(проверено сравнением: чистый рендер, глубина, читаемая метафора). Промпты на **английском** —
nano-banana лучше отрабатывает EN и термины рендера.

> **⚠️ ЛИЦЕНЗИЯ (критично, до публикации):** бесплатный тир nano-banana имеет лимиты, и условия
> коммерческого использования нужно **проверить перед выкладкой на сайт** — сайт коммерческий.
> Если бесплатная лицензия коммерцию не разрешает → это серая зона (`feedback_no_grey_zone_clients`),
> искать платный тир или другой источник. Зафиксировать условия каждого ассета.

## Принципы (общие)
- **Без роботов, без человеческих лиц, без AI-хайпа.** Продаём разработку MAS под SMB, не AI-чат.
- **Единый стиль:** тёмный фиолетово-чёрный фон, неоновое фиолетово-синее свечение, abstract 3D,
  премиум-минимализм. Все ассеты — одной семьёй.
- **Палитра:** deep purple-black `#0b0518`→`#2d1b4e`, accent violet `#8b5cf6` + blue `#60a5fa`.
- **Метафора:** хаос/рутина → порядок/структура (про продукт, не про «технологии ради технологий»).
- **Формат:** Hero — 16:9; карточки ниш — 1:1 (под «Мягкие карточки»).
- **Negative для всех:** `no robots, no human faces, no text, no letters, no readable words, no logos,
  no watermark, no acid colors, no cartoon style`.

---

## 1. HERO (16:9, главный)

> Abstract 3D render of business automation: scattered glowing paperwork, document sheets, folders
> and routine-task icons on the left flowing and transforming into a clean organized neon network of
> connected glowing nodes and data streams on the right. Deep purple-to-black gradient background,
> electric violet and blue neon glow, soft volumetric lighting, depth of field, premium minimal tech
> aesthetic, professional and trustworthy, high-quality octane render, dark mode, cinematic.

**Negative:** no robots, no human faces, no text, no letters, no readable words, no logos, no watermark.

---

## 2. КАРТОЧКИ НИШ (7 шт, 1:1)

**Базовый шаблон стиля (общий для всех):**
> Square abstract 3D icon-scene, neon violet and blue glow, deep dark purple background, soft
> volumetric lighting, premium minimal tech aesthetic, high-quality render, dark mode, no text, no
> human faces, no robots. Subject:

| Ниша | niche_type | Subject (добавить к шаблону) |
|---|---|---|
| Авто-Юрист | legal | glowing 3D legal documents, stamps and scales of justice, neon |
| Авто-Пилорама | manufacturing | abstract 3D sawmill machines, wooden planks and production line, neon |
| Авто-Опт | wholesale | 3D warehouse, pallets, logistics flows and directional arrows, neon |
| Авто-Сервис | services | 3D gears, service tools, incoming request flow, neon |
| Авто-Селлер | seller | 3D marketplace boxes, sales charts, product cards, neon |
| Авто-Бухгалтер | accountant | 3D calculator, spreadsheets, money flows and growth charts, neon |
| Авто-Помощник | assistant | abstract 3D assistant node, dialogue flows and schedule grid, neon |

---

## Процесс
1. **Hero** уже сгенерён в nano-banana (вариант одобрен по стилю 2026-06-19) — при необходимости
   перегенерить по EN-промпту выше для чистоты (убрать текст-артефакты «A»/значки на иконках).
2. 7 карточек ниш — по базовому шаблону + subject, в том же визуальном ключе.
3. Каждый финал → `frontend/site/assets/` + запись лицензии (см. блок ⚠️ выше).
4. Спека сайта требует «ноль плейсхолдеров» — заменить все заглушки реальными ассетами.

## Связанные материалы
- Дизайн-направление: `docs/superpowers/specs/2026-06-18-showcase-site-design.md` (раздел 3).
- Память: `feedback_no_grey_zone_clients` (юр-риск/лицензия ассетов),
  `project_seller_niche_done_20260602`, `project_assistant_niche_done_20260611`.
