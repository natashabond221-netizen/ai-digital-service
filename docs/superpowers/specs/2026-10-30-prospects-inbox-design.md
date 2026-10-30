# Разборы заказчиков в Inbox (prospects) — схема

30.10.2026. Шаги 2–4 плана «разбор → Inbox → письмо → отклики».

## Зачем
Скилл `/b2b-kp` разбирает бизнес из 2ГИС/Яндекса и пишет `razbor.md`. Михаил хочет видеть разборы
в панели и выбирать зацепки с телефона, а дальше — письмо, отправка, отклики. Таблица `leads`
не подходит: её ключ — ИНН, а в карточках 2ГИС ИНН нет (выверено 06.08).

## Поток
```
skill /b2b-kp ──POST /leads/prospects──▶ prospects(status=researched) ──▶ Telegram-резюме
                                              │
Михаил: вкладка «Разборы» / кнопка Telegram ──▶ POST /leads/prospects/{id}/choice (status=chosen)
                                              │
skill пишет письмо+КП ──PUT──▶ letters, status=drafted ──▶ «Отправить» (стоп-точка, шаг 5)
```
Заявки с сайта и чата позже получают строку в этой же таблице (source=site_form|chat) —
одна очередь входящих (шаг 4 плана).

## Таблица `prospects`
| поле | тип | смысл |
|---|---|---|
| id | uuid PK | |
| source, source_id | str, str; unique вместе | `2gis` + id карточки, `yandex` + oid, `site` + домен |
| name, city, website, email, phone | str | карточка |
| inn | str null | если нашли в реквизитах |
| status | enum | researched → chosen → drafted → approved → sent → replied / skipped |
| summary | text | резюме в 3–5 строк для Telegram и списка |
| razbor | JSONB | `{dynamics, root, hooks:[{n,title,evidence:[{url,date,quote}],benefit,measure}], approaches:[{code,first_line}], recommended, not_sell[], not_mention[], unverified[]}` |
| razbor_md | text | полный разбор как есть |
| choice | JSONB | `{hooks:[1,3], approach:"А", note}` |
| letters | JSONB | `{variants:[{approach,subject,body}], kp_url}` |
| created_at, updated_at | ts | |

## API (под префиксом `/leads` — его уже закрывает basic auth nginx, прод-конфиг не трогаем)
- `POST /leads/prospects` — upsert по (source, source_id); повторный разбор обновляет, не дублирует.
- `GET /leads/prospects?status=` — список для вкладки.
- `POST /leads/prospects/{id}/choice` — выбор зацепок и захода; status=chosen.

Скилл ходит в API с VPS vibe по https с basic auth из `.env` (`PANEL_USER`, `PANEL_PASSWORD`).

## Вне этого шага
Telegram-кнопки (шаг 3), генерация письма/КП по выбору и отправка (шаг 4–5), связь с
inbound_leads и чатом, ночной прогон.
