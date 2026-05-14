# Tilda ROI-калькулятор — чеклист сборки MVP

> Цель: одна Tilda-страница, которая:
>
> 1. Принимает `?utm_inn=...&utm_source=ai_sdr` из ссылки в pitch'е.
> 2. Спрашивает 4 числа у клиента.
> 3. Считает экономию часов и доп. выручку в рублях.
> 4. По кнопке «Обсудить внедрение» отправляет webhook в наш `/webhooks/roi-tilda`.
>
> **Без неё нельзя запускать прогрев домена** — клиент кликнет по ссылке в письме, увидит 404, и лид сгорит.

---

## 1. Подготовка Tilda

### Если Tilda ещё нет

- Регистрация: https://tilda.cc → войти через Yandex/Mail/Email.
- Тариф: **«Personal»** (≈ 750 ₽/мес) — нужен для webhook-форм. Бесплатный не подойдёт (формы шлют только на email).

### Если Tilda уже есть

- Войти в кабинет.
- **«Сайты»** → **«Создать новый сайт»** → название: `AI Digital Service — ROI`.

---

## 2. Подключение домена к Tilda (опционально)

> Можно отложить. На MVP-этапе Tilda даёт URL вида `https://project12345678.tilda.ws/page67890.html` — он рабочий, на нём можно стартовать прогрев.
>
> Когда дойдёт до боевого режима — привяжем поддомен `roi.aidigitalservice.ru` к Tilda через CNAME-запись в ispmanager.

---

## 3. Создание страницы калькулятора

В кабинете нового сайта:

1. **«Создать новую страницу»** → шаблон **«Пустая страница»**.
2. Название: `ROI калькулятор`.
3. URL-slug: `roi` (получится `.../page-roi.html`).

### Структура страницы — 4 блока

#### Блок 1 — Заголовок и описание

Используйте блок **«CR04N»** (текст 1 заголовок, 1 параграф) или **«CR05N»**.

- **Заголовок:** `Расчёт окупаемости автоматизации продаж`
- **Подзаголовок:** `Узнайте за 1 минуту, сколько часов в месяц и рублей в год освободит для вас связка квалификация + автогенерация КП.`

#### Блок 2 — Форма с 4 полями + калькулятор

Здесь главная магия. Используйте блок **«T1085 / Форма с вертикальным расположением»** (если хочется готовый шаблон) или соберите кастомный через **«T123 / Блок с HTML-кодом»** (рекомендую — даёт полный контроль над JS).

**Подход через T123 (HTML-блок):**

Это самый надёжный способ. Создайте HTML-блок и вставьте код из раздела [4. Код калькулятора](#4-код-калькулятора-html-css-js) ниже.

#### Блок 3 — Результат (показывается после расчёта)

Блок-плейсхолдер. Изначально скрыт через CSS (`display: none`), показывается JS после нажатия «Рассчитать».

Содержание:

- «Внедрение Авто-Сейлз для вашей компании высвободит **150 часов в месяц** (≈ 1 ставка менеджера).»
- «Дополнительная выручка за год: **3 200 000 ₽**.»
- «Окупаемость инвестиций в первые **2.5 месяца**.»

Эти числа подставляются JS, не статика.

#### Блок 4 — Большая кнопка CTA

«Обсудить внедрение» — при клике шлёт данные на webhook.

---

## 4. Код калькулятора (HTML + CSS + JS)

В Tilda **добавьте блок T123** (Tilda → блоки → раздел «Другое» → **«T123 / Блок с HTML-кодом»**).

Вставьте этот код целиком:

```html
<style>
  .roi-calc {
    max-width: 600px;
    margin: 0 auto;
    font-family: -apple-system, BlinkMacSystemFont, sans-serif;
  }
  .roi-calc label {
    display: block;
    margin: 16px 0 6px;
    font-weight: 500;
    color: #333;
  }
  .roi-calc input {
    width: 100%;
    padding: 12px;
    font-size: 16px;
    border: 1px solid #d0d0d0;
    border-radius: 6px;
    box-sizing: border-box;
  }
  .roi-calc .btn {
    margin-top: 24px;
    background: #2962ff;
    color: #fff;
    padding: 14px 32px;
    border: none;
    border-radius: 6px;
    font-size: 16px;
    cursor: pointer;
    width: 100%;
  }
  .roi-calc .btn:hover {
    background: #1e4dd1;
  }
  .roi-result {
    display: none;
    margin-top: 32px;
    padding: 24px;
    background: #f0f7ff;
    border-left: 4px solid #2962ff;
    border-radius: 6px;
  }
  .roi-result h3 {
    margin: 0 0 16px;
    color: #1e4dd1;
  }
  .roi-result .big {
    font-size: 28px;
    font-weight: 700;
    color: #1e4dd1;
  }
  .roi-result .cta {
    margin-top: 24px;
    background: #2e7d32;
    color: #fff;
    padding: 16px 32px;
    border: none;
    border-radius: 6px;
    font-size: 18px;
    cursor: pointer;
    width: 100%;
  }
  .roi-result .cta:hover {
    background: #1b5e20;
  }
  .roi-thanks {
    display: none;
    margin-top: 24px;
    padding: 20px;
    background: #e8f5e9;
    border-radius: 6px;
    color: #1b5e20;
    text-align: center;
  }
</style>

<div class="roi-calc">
  <label>Сколько входящих заявок вы получаете в месяц?</label>
  <input type="number" id="roi_leads" min="0" placeholder="например, 120">

  <label>Сколько минут в среднем уходит на одну квалификацию + КП?</label>
  <input type="number" id="roi_minutes" min="0" placeholder="например, 90">

  <label>Какая средняя маржа на сделке (в рублях)?</label>
  <input type="number" id="roi_margin" min="0" placeholder="например, 80000">

  <label>Какая конверсия из заявки в сделку (%)?</label>
  <input type="number" id="roi_conv" min="0" max="100" placeholder="например, 8">

  <button class="btn" onclick="calcRoi()">Рассчитать</button>

  <div class="roi-result" id="roi_result">
    <h3>Что даст внедрение Авто-Сейлз для вашей компании:</h3>
    <p>Освобождение времени менеджеров: <span class="big" id="roi_hours">— ч/мес</span></p>
    <p>Дополнительная выручка за год: <span class="big" id="roi_revenue">— ₽</span></p>
    <p>Срок окупаемости setup-инвестиции: <span class="big" id="roi_payback">— мес</span></p>
    <button class="cta" onclick="sendRoi(true)">Хочу обсудить внедрение</button>
    <button class="cta" style="background:#757575;margin-top:12px" onclick="sendRoi(false)">Просто сохранить расчёт</button>
  </div>

  <div class="roi-thanks" id="roi_thanks">
    <h3>✅ Спасибо!</h3>
    <p>Мы свяжемся с вами в течение рабочего дня.</p>
  </div>
</div>

<script>
  // Достаём utm_inn из URL — это и есть привязка к лиду в нашей БД.
  function getUrlParam(name) {
    const m = new URLSearchParams(window.location.search).get(name);
    return m || null;
  }

  // Setup-стоимость Авто-Сейлз — используется для расчёта payback.
  // Если меняем тариф — обновлять только здесь.
  const SETUP_RUB = 350000;
  // Коэффициенты модели:
  // - 80% рутины квалификации + КП автоматизируется
  // - При освобождении часов менеджер успевает закрыть дополнительные сделки
  //   с той же конверсией, что у текущего потока
  const AUTOMATION_RATIO = 0.8;

  let lastCalc = null;

  function calcRoi() {
    const leads = parseInt(document.getElementById('roi_leads').value) || 0;
    const mins = parseInt(document.getElementById('roi_minutes').value) || 0;
    const margin = parseInt(document.getElementById('roi_margin').value) || 0;
    const conv = parseFloat(document.getElementById('roi_conv').value) || 0;

    if (leads <= 0 || mins <= 0 || margin <= 0 || conv <= 0) {
      alert('Заполните все поля числами больше нуля.');
      return;
    }

    const hoursPerMonth = Math.round((leads * mins / 60) * AUTOMATION_RATIO);
    // Освобождённые часы → доп. сделки в месяц (предполагаем, что менеджер
    // тратит то же время на новые квалифицированные заявки):
    const extraDealsPerMonth = (hoursPerMonth * 60 / mins) * (conv / 100);
    const extraRevenuePerYear = Math.round(extraDealsPerMonth * margin * 12);
    const paybackMonths = (extraRevenuePerYear > 0)
      ? (SETUP_RUB / (extraRevenuePerYear / 12)).toFixed(1)
      : '—';

    document.getElementById('roi_hours').textContent = hoursPerMonth + ' ч/мес';
    document.getElementById('roi_revenue').textContent = extraRevenuePerYear.toLocaleString('ru-RU') + ' ₽';
    document.getElementById('roi_payback').textContent = paybackMonths + ' мес';
    document.getElementById('roi_result').style.display = 'block';

    lastCalc = {
      leads, mins, margin, conv,
      hoursPerMonth, extraRevenuePerYear, paybackMonths
    };

    // Плавный скролл к результату
    document.getElementById('roi_result').scrollIntoView({behavior: 'smooth'});
  }

  function sendRoi(wantsMeeting) {
    if (!lastCalc) {
      alert('Сначала нажмите «Рассчитать».');
      return;
    }
    const utmInn = getUrlParam('utm_inn');
    if (!utmInn) {
      // Если человек попал на страницу не по нашей ссылке — нет ИНН.
      // Можно либо запретить, либо собрать в "безадресный" пул.
      // Пока: показываем сообщение и не шлём.
      alert('Ссылка для расчёта индивидуальная. Попросите её у менеджера.');
      return;
    }

    const payload = {
      inn: utmInn,
      utm_source: getUrlParam('utm_source') || 'unknown',
      submitted_at: new Date().toISOString(),
      wants_meeting: wantsMeeting,
      computed_roi_rub: lastCalc.extraRevenuePerYear,
      monthly_leads: lastCalc.leads,
      avg_kp_time_min: lastCalc.mins,
      margin_rub: lastCalc.margin,
      conversion_pct: lastCalc.conv
    };

    // ⚠️ ЗАМЕНИТЬ на ваш реальный URL после ngrok / деплоя backend
    const WEBHOOK_URL = 'https://YOUR-NGROK.ngrok.io/webhooks/roi-tilda';

    fetch(WEBHOOK_URL, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        // HMAC-подпись для Tilda-webhook на стороне Tilda сложно — на MVP
        // временно отключим проверку секрета в backend (TILDA_WEBHOOK_SECRET=)
        // ИЛИ используем простой shared-secret в заголовке.
        'X-Tilda-Signature': 'mvp-skip-hmac'
      },
      body: JSON.stringify(payload)
    }).then(r => {
      document.getElementById('roi_result').style.display = 'none';
      document.getElementById('roi_thanks').style.display = 'block';
      document.getElementById('roi_thanks').scrollIntoView({behavior: 'smooth'});
    }).catch(err => {
      alert('Не удалось отправить. Попробуйте ещё раз через минуту.');
      console.error(err);
    });
  }
</script>
```

> ⚠️ **Перед тем как опубликовать страницу — замените `'https://YOUR-NGROK.ngrok.io/webhooks/roi-tilda'`** на реальный URL вашего backend. Об этом следующий раздел.

---

## 5. Сделать ваш backend доступным из интернета

Tilda живёт в облаке Tilda, наш backend — на вашем Mac (`127.0.0.1:8001`). Tilda не может стучать на ваш Mac напрямую — нужен **публичный туннель**.

### Вариант А — ngrok (для тестирования)

1. Скачать: https://ngrok.com/download → установить.
2. Зарегистрироваться (бесплатный аккаунт) → скопировать `authtoken`.
3. В терминале:
   ```bash
   ngrok config add-authtoken YOUR_TOKEN
   ngrok http 8001
   ```
4. ngrok выдаст URL типа `https://abc-123.ngrok-free.app`.
5. Этот URL вставляете в Tilda-код: `https://abc-123.ngrok-free.app/webhooks/roi-tilda`.

> ⚠️ **Минус ngrok:** при перезапуске процесса URL меняется (на бесплатном тарифе). Платный тариф даёт фиксированный URL.

### Вариант Б — деплой backend на сервер (для боевого режима)

После прогрева, когда воронка работает:

1. Купить VPS (REG.RU / Timeweb / RuVDS) — ≈ 500 ₽/мес.
2. Поставить там backend (или Docker-контейнер из репо).
3. Привязать поддомен `api.aidigitalservice.ru` к серверу.
4. Tilda стучит на `https://api.aidigitalservice.ru/webhooks/roi-tilda`.

Это шаг **«выходим в прод»**. До тех пор хватит ngrok.

### Как настроить ngrok для текущего сеанса

```bash
# Терминал 1: backend
cd /Users/mihailgorbunov/Desktop/Project_AI_gigital_service
source .venv/bin/activate
uvicorn backend.main:app --port 8001

# Терминал 2: ngrok
ngrok http 8001
```

Скопируйте URL из ngrok и подставьте в Tilda. После каждого перезапуска ngrok — обновлять URL в Tilda-коде (минус 1 минута времени).

---

## 6. Публикация и тест

1. В Tilda → **«Опубликовать страницу»**.
2. Скопируйте URL опубликованной страницы (`https://project12345.tilda.ws/page67890.html`).
3. **Обновите `ROI_CALCULATOR_URL` в `backend/.env`** на этот URL:
   ```env
   ROI_CALCULATOR_URL=https://project12345.tilda.ws/page67890.html
   ```
4. Pain-Mapper (v8 — поднимем версию) пересоберёт pitch'и с правильной ссылкой.

### Ручной тест

Откройте в браузере:

```
https://project12345.tilda.ws/page67890.html?utm_inn=7733284010&utm_source=ai_sdr
```

- Введите тестовые числа (120 заявок, 90 мин, 80000 ₽, 8%).
- Должен показаться расчёт: ~144 часа/мес, ~9 200 000 ₽/год.
- Нажать «Хочу обсудить» → должен показаться экран «Спасибо».

После этого в Streamlit Inbox:

- Лид `7733284010` должен быть в стадии **MEETING_REQUESTED**.
- В таймлайне — событие 🧮 ROI-калькулятор с правильными числами.

---

## 7. Финальная проверка перед запуском прогрева

Чеклист «всё готово к боевому запуску»:

- [ ] Tilda-страница опубликована, URL сохранён.
- [ ] Backend запущен (`uvicorn backend.main:app --port 8001`).
- [ ] ngrok туннель поднят, URL вписан в JS-код страницы.
- [ ] `ROI_CALCULATOR_URL` в `.env` указывает на Tilda-страницу.
- [ ] Pain-Mapper версия поднята до `v8` (или сбросили кэш через `use_cache=False`).
- [ ] Ручной тест: открыли страницу → заполнили → нажали «Хочу обсудить» → лид в БД переехал в `MEETING_REQUESTED`.

Только после **всех ✅** запускаем прогрев домена (CLI `python -m backend.agents.outreach.warmup` или ручной режим из Inbox).

---

## 8. Что я сделаю на стороне backend, когда страница будет готова

1. **Bump Pain-Mapper до v8** — комментарий «MVP-калькулятор подключён, кэш v7 инвалидируется».
2. **Подкручу формулу персонализации URL** если выяснится, что Tilda как-то особенно обрабатывает query-params.
3. **Прогон E2E** — реальный лид, реальное письмо, клиент-это-я открываю Tilda, заполняю, проверяю что webhook сработал и лид в Inbox перешёл в `MEETING_REQUESTED`.
4. **После всего этого** — стартуем warmup CLI с 10 писем/день.

---

## 9. Полезные ссылки

- Tilda: https://tilda.cc
- Tilda T123 (HTML-блок): https://help.tilda.cc/blocks/html-block
- ngrok: https://ngrok.com
- ngrok бесплатный тариф: https://dashboard.ngrok.com/get-started/setup
- Документация webhook Tilda: не нужна (наша форма свой кастомный webhook).

---

**Когда страница опубликована — напишите «Tilda готова», пришлите URL опубликованной страницы. Я обновлю `.env`, подниму ngrok вместе с вами и проверим E2E.**
