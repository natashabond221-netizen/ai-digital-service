# Sprint 5 — Briefer + Tilda-аудит: чеклист сборки

> Цель: вторая Tilda-страница (рядом с ROI-калькулятором), которая:
>
> 1. Принимает `?utm_inn=...` из ссылки в письме / из кнопки на ROI-калькуляторе.
> 2. Задаёт клиенту 5-7 вопросов о его процессах.
> 3. По кнопке «Получить рекомендацию» шлёт webhook в наш `/webhooks/audit-tilda`.
> 4. Сервер: Briefer считает score, поднимает стадию (`briefed` или `under_qualified`), шлёт авто-письмо.

---

## 1. Backend: что уже готово

- `backend/agents/briefer/runner.py` — детерминированный скоринг + авто-письма.
- `backend/api/webhooks.py` → `POST /webhooks/audit-tilda` с защитой `X-Audit-Token`.
- `backend/db/models.py` — стадии `briefed` и `under_qualified`.
- Миграция: `alembic/versions/20260512_1700_sprint5_briefer_stages.py`.

**Применить миграцию:**

```bash
source .venv/bin/activate
alembic upgrade head
```

## 2. .env — что добавить

```bash
# Secret для X-Audit-Token (любая случайная строка длиной 24+ символов)
AUDIT_WEBHOOK_SECRET=сгенерируй_python_secrets_token_urlsafe_24

# URL новой Tilda-страницы — Briefer подставит его в письма и в pitch
AUDIT_URL=https://start-nascent-ram.tilda.ws/audit

# Порог: score ≥ → BRIEFED, иначе UNDER_QUALIFIED
BRIEFER_SCORE_THRESHOLD=6
```

Сгенерировать секрет:
```bash
python -c "import secrets; print(secrets.token_urlsafe(24))"
```

## 3. Tilda-страница: 5-7 вопросов

Создаём в том же кабинете Tilda **новую страницу** на сайте `AI Digital Service — ROI`.

- Адрес страницы: `/audit` (URL получится `https://start-nascent-ram.tilda.ws/audit`).
- Заголовок страницы: «Экспресс-диагностика — 3 минуты, и я скажу, окупится ли автоматизация».

### Состав страницы (3 блока)

**Блок 1 — обложка (CR04 или CR07):**
- Заголовок: «За 3 минуты вы получите персональный план автоматизации».
- Подзаголовок: «Без анкеты на 50 пунктов. 7 вопросов, по которым я понимаю, где у вас лежат деньги».

**Блок 2 — форма (FR01 или FR05 «Свободная форма»):**

Поля формы:

| Поле Tilda | Тип | Значения | Имя поля (важно!) |
|---|---|---|---|
| Каналы входящих лидов | checkbox (multi) | Звонки / WhatsApp / Сайт-форма / Авито / Telegram / Соцсети | `q1_channel` |
| Время на ручной ввод в CRM | radio | <5 мин / 5-15 мин / 15-30 мин / >30 мин / Нет CRM | `q2_crm_time` |
| Документы вручную | checkbox (multi) | Договоры / КП / Акты / Счета / Отчёты / Нет | `q3_docs` |
| Складской учёт | radio | Excel / 1С / Спецсофт / Нет учёта / Неприменимо | `q4_inventory` |
| Удвоение потока — отдел ляжет? | radio | Да, ляжет / Выживем / Уже легли / Не знаю | `q5_scale` |
| Сколько менеджеров в продажах | radio | 1 / 2-5 / 5-15 / >15 | `q6_managers` |
| Контакт для созвона (опц.) | text | свободный ввод | `q7_contact` |

**Скрытые поля (hidden):**
- `utm_inn` — Tilda сама подхватит из URL `?utm_inn=...`
- `utm_source` — поставить дефолтом `audit_briefer`

**Кнопка submit:** «Получить рекомендацию по пакету».

**Блок 3 — благодарность (TE201 или похожий):**
- Текст: «Спасибо! Я уже считаю результат, в течение минуты пришлю на почту.»

### Настройка webhook в Tilda

В настройках формы → **«Сервисы приёма данных»** → **«Webhook»**.

- URL: `https://<ngrok-host>/webhooks/audit-tilda` (как и для roi-tilda — пока сидим на ngrok).
- Метод: `POST`.
- Формат: `JSON` (так проще на сервере).
- **Кастомные заголовки** (важно!): добавить `X-Audit-Token` = тот же секрет из `AUDIT_WEBHOOK_SECRET`.
  - В Tilda это делается через **«JS-код»** на странице, см. ниже.

### JS-код в Tilda для добавления X-Audit-Token

Tilda нативно не умеет ставить кастомные заголовки в webhook'е формы. Обходим через перехват submit:

```html
<script>
document.addEventListener('DOMContentLoaded', function() {
  // Ловим момент перед отправкой формы Tilda
  $(document).on('tildaform:beforesubmit', function(e, form) {
    // Tilda сама пошлёт POST на свой бэк, мы НЕ можем добавить header в её запрос.
    // Поэтому делаем параллельный POST на наш webhook вручную.
    var data = {};
    $(form).find('input, select, textarea').each(function() {
      var name = $(this).attr('name');
      if (!name) return;
      if ($(this).attr('type') === 'checkbox') {
        if ($(this).is(':checked')) {
          data[name] = (data[name] ? data[name] + ', ' : '') + $(this).val();
        }
      } else {
        data[name] = $(this).val();
      }
    });
    // utm_inn из URL
    var params = new URLSearchParams(window.location.search);
    if (params.get('utm_inn')) data['utm_inn'] = params.get('utm_inn');
    if (params.get('utm_source')) data['utm_source'] = params.get('utm_source');

    fetch('https://<ngrok-host>/webhooks/audit-tilda', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-Audit-Token': '<СЮДА_ЗНАЧЕНИЕ_AUDIT_WEBHOOK_SECRET>'
      },
      body: JSON.stringify(data)
    }).catch(function(err) { console.error('Briefer webhook error:', err); });
  });
});
</script>
```

Положить этот блок в **T123 HTML-блок** в самый низ страницы.

⚠️ **Важно:** значение `X-Audit-Token` лежит в JS публично — это «защита от случайного спама», не криптография. Для прода надо проксировать через серверный endpoint. Пока MVP — оставляем так (как и `mvp-skip-hmac` в `/webhooks/roi-tilda`).

## 4. Связь с ROI-калькулятором

На странице ROI-калькулятора в финальном блоке (после расчёта) добавить **вторую кнопку**:

- Текст: «Получить персональный план — 7 вопросов»
- Ссылка: `https://start-nascent-ram.tilda.ws/audit?utm_inn={inn}` (Tilda сама пробросит utm).

Это даёт пользователю выбор: «обсудить встречу» (старый поток) или «получить расширенную диагностику» (Briefer).

## 5. Тестирование

После применения миграции и настройки .env:

```bash
# 1. Стартуем backend
source .venv/bin/activate
uvicorn backend.main:app --port 8001

# 2. Стартуем ngrok в отдельном окне
ngrok http 8001

# 3. Получаем ngrok-URL → обновляем в Tilda-форме JS-блок
# (URL ngrok меняется при каждом перезапуске на free-тарифе)

# 4. Тестовый POST на проверку (на лиде 7733284010, тот же что для ROI-e2e):
curl -X POST 'https://<ngrok-host>/webhooks/audit-tilda' \
  -H 'Content-Type: application/json' \
  -H 'X-Audit-Token: <твой_AUDIT_WEBHOOK_SECRET>' \
  -d '{
    "utm_inn": "7733284010",
    "q1_channel": "WhatsApp, Звонки",
    "q2_crm_time": ">30 мин",
    "q3_docs": "Договоры, КП",
    "q4_inventory": "Excel",
    "q5_scale": "Уже легли",
    "q6_managers": "2-5"
  }'
```

Ожидаемый результат:
- HTTP 200, `{"status":"accepted","new_stage":"briefed","score":8+,"recommended_package":"Авто-Юрист"}`
- В Streamlit Inbox у лида `7733284010` — стадия `briefed`, в шапке карточки появилась плашка «🩺 Briefer: Рекомендовано: ...».
- На `m.gorbunov@aidigitalservice.ru` пришла копия письма (если у лида был email).

## 6. Чего НЕ делаем в Sprint 5

- Click-tracker `/r/{token}` с короткими ссылками — Sprint 6.
- PDF-рендер ТЗ с водяным знаком — Sprint 6.
- LLM-критик ответов аудита — Sprint 6 (когда наберём 30+ реальных submissions).
- HMAC вместо Basic-Auth для `X-Audit-Token` — после деплоя backend в прод.
