# Свой фронт вместо Tilda — формы (ROI + анкета) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Перенести две Tilda-формы (ROI-калькулятор + audit-анкета) на собственные статические страницы под `api.aidigitalservice.ru/f/`, добавить недостающие ниши (seller, assistant), убрать Tilda из воронки.

**Architecture:** Адаптируем УЖЕ существующие отлаженные формы `deploy/tilda/roi_calculator_form.html` и `deploy/tilda/audit_form.html` под собственный хостинг. На своём домене (same-origin, без ограничений Tilda-тарифа) убираем Tilda-костыли (`sendBeacon`, запрет `location`, блокировка редиректов). nginx отдаёт статику с диска по `location ^~ /f/`. Бэкенд не трогаем (только 2 env-URL).

**Tech Stack:** статичный HTML + CSS + vanilla JS (без сборки), nginx, FastAPI (не меняется).

## Global Constraints

- **Бэкенд НЕ меняется** — только env `ROI_CALCULATOR_URL`/`AUDIT_URL`. Webhook-контракт неизменен.
- **Поля анкеты ДОСЛОВНО** из `backend/agents/pain_mapper/prompts.py::NICHE_QUESTIONS` — иначе Briefer не поймёт ответы.
- **qa1_routine_hours (assistant):** варианты радио ДОСЛОВНО `до 1 часа` / `1–3 часа` / `4–5 часов` / `5+ часов` (тире — длинное `–`). Скоринг матчит подстроки `5+`/`4`/`1`.
- **type whitelist:** `manufacturing | legal | wholesale | services | seller | assistant` (6 ниш; accountant — отдельная задача, не здесь).
- **Путь форм:** `/f/roi`, `/f/audit`, ассеты `/f/assets/*`. nginx `location ^~ /f/ { root /var/www/forms/; }`.
- **Исходники в репо:** `frontend/forms/`. Деплой-копия: `/var/www/forms/` на VPS.
- **Никаких секретов в HTML/JS.** HMAC-секрет только на backend. JS форвардит `exp`/`sig` из URL.
- **Стиль кода JS:** vanilla, IIFE-обёртка, как в существующих формах. Без фреймворков.

---

## File Structure

```
frontend/forms/                  (исходники в репо; деплой-копия → /var/www/forms/)
├── roi.html         ROI-калькулятор: 6 блоков ниш, формула по type, кнопка → /f/audit
├── audit.html       анкета: 6 блоков вопросов, переключение по type, fetch на webhook
└── assets/
    ├── style.css    общий фирменный стиль (из существующих форм + палитра PDF)
    └── form.js      ОБЩИЙ движок: парс URL, переключение блоков, отправка, экраны
```

**Решение по декомпозиции form.js:** общая логика (парс URL `utm_inn/type/exp/sig`,
переключение `.niche-block` по `type`, экраны успех/ошибка) выносится в `form.js`.
ROI-специфика (расчёт формул, кнопка на audit) и audit-специфика (submit fetch)
живут в инлайн-скрипте своей страницы, вызывая хелперы из `form.js`. Это убирает
дублирование парсинга URL между двумя формами.

---

## Task 1: Каркас — папка, общий CSS, движок form.js (парс URL + переключение блоков)

**Files:**
- Create: `frontend/forms/assets/style.css`
- Create: `frontend/forms/assets/form.js`
- Test: ручная проверка в браузере (статика, автотестов нет — см. спека)

**Interfaces:**
- Produces: глобальный объект `FormCore` с методами:
  - `FormCore.parseParams()` → `{inn, type, exp, sig}` (читает из `new URL(document.URL).searchParams`, type валидируется по whitelist, дефолт `manufacturing`)
  - `FormCore.activateBlock(type)` → переключает `.niche-block[data-niche]` (ставит `data-active="true"` нужному, остальным `false`)
  - `FormCore.VALID` → `['manufacturing','legal','wholesale','services','seller','assistant']`

- [ ] **Step 1: Создать style.css** (взять из существующих форм, объединить ROI+audit стили)

```css
/* frontend/forms/assets/style.css — общий стиль форм ROI + audit */
.niche-block { display: none; }
.niche-block[data-active="true"] { display: block; }
.form-wrap { max-width: 640px; margin: 0 auto; padding: 24px 16px; font-family: -apple-system, "Segoe UI", Roboto, sans-serif; }
.form-wrap label { display: block; margin: 20px 0 6px; font-weight: 600; color: #1a1a1a; }
.form-wrap input[type="text"], .form-wrap input[type="number"],
.form-wrap select, .form-wrap textarea {
  width: 100%; padding: 12px 14px; border: 1px solid #d0d0d0;
  border-radius: 8px; font-size: 15px; box-sizing: border-box;
}
.form-wrap textarea { min-height: 80px; resize: vertical; }
.btn-primary, .btn-success {
  display: block; width: 100%; margin-top: 28px; padding: 16px;
  color: #fff; border: 0; border-radius: 8px; font-size: 16px;
  font-weight: 600; cursor: pointer; text-align: center;
  text-decoration: none; box-sizing: border-box;
}
.btn-primary { background: #2b5cff; } .btn-primary:hover { background: #1a4cee; }
.btn-success { background: #1f8e3d; } .btn-success:hover { background: #176c2e; color: #fff; }
.niche-heading { font-size: 22px; color: #1a1a1a; margin-bottom: 8px; font-weight: 600; }
.niche-sub { font-size: 14px; color: #666; margin-bottom: 12px; }
.roi-result { display: none; margin-top: 28px; padding: 24px; background: #f3f7ff; border-radius: 12px; border: 1px solid #c8d6ff; }
.roi-amount { font-size: 32px; font-weight: 700; color: #1a4cee; margin: 8px 0; }
.roi-note { font-size: 14px; color: #555; margin-top: 8px; }
.msg-ok { display: none; padding: 24px; background: #e8f5e9; border-radius: 8px; margin-top: 20px; }
.msg-err { display: none; padding: 16px; background: #ffebee; border-radius: 8px; margin-top: 20px; color: #b71c1c; }
```

- [ ] **Step 2: Создать form.js — общий движок**

```javascript
/* frontend/forms/assets/form.js — общий движок форм (parse URL, переключение блоков) */
(function (global) {
  var VALID = ['manufacturing', 'legal', 'wholesale', 'services', 'seller', 'assistant'];

  function parseParams() {
    var p = new URL(document.URL).searchParams;
    var raw = (p.get('type') || '').trim().toLowerCase();
    return {
      inn: (p.get('utm_inn') || p.get('inn') || '').trim(),
      type: VALID.indexOf(raw) >= 0 ? raw : 'manufacturing',
      exp: (p.get('exp') || '').trim(),
      sig: (p.get('sig') || '').trim()
    };
  }

  function activateBlock(type) {
    var blocks = document.querySelectorAll('.niche-block');
    for (var i = 0; i < blocks.length; i++) {
      blocks[i].setAttribute('data-active',
        blocks[i].getAttribute('data-niche') === type ? 'true' : 'false');
    }
  }

  global.FormCore = { VALID: VALID, parseParams: parseParams, activateBlock: activateBlock };
})(window);
```

- [ ] **Step 3: Проверить вручную** — создать временный `frontend/forms/_smoke.html`, подключающий form.js, открыть в браузере с `?type=seller`, в консоли проверить `FormCore.parseParams()` возвращает `{type:'seller',...}`. Удалить `_smoke.html` после проверки.

- [ ] **Step 4: Commit**

```bash
git add frontend/forms/assets/style.css frontend/forms/assets/form.js
git commit -m "feat(frontend): каркас форм — общий CSS + движок form.js (parse URL, переключение блоков)"
```

---

## Task 2: audit.html — 4 существующих ниши (manufacturing/legal/wholesale/services)

**Files:**
- Create: `frontend/forms/audit.html`
- Source: адаптировать `deploy/tilda/audit_form.html` (4 блока, поля и select'ы уже готовы — копировать дословно)

**Interfaces:**
- Consumes: `FormCore.parseParams()`, `FormCore.activateBlock()` из Task 1.
- Produces: рабочая audit-форма для 4 ниш; submit `fetch POST` → `/webhooks/audit-tilda`.

- [ ] **Step 1: Создать audit.html** — скелет + 4 блока (поля ДОСЛОВНО из `deploy/tilda/audit_form.html` строки 92-204, ключи полей `qm*/ql*/qw*/qs*` не менять). `action="https://api.aidigitalservice.ru/webhooks/audit-tilda"`. Hidden-поля `utm_inn/type/exp/sig`. Подключить `assets/style.css`, `assets/form.js`. Обёртка `<div class="form-wrap">`, кнопка `class="btn-primary"`, блоки `msg-ok`/`msg-err`.

- [ ] **Step 2: Инлайн-скрипт audit.html** — упрощённая версия (без Tilda-костылей):

```html
<script>
(function () {
  var prm = FormCore.parseParams();
  document.getElementById('hidden_inn').value = prm.inn;
  document.getElementById('hidden_type').value = prm.type;
  document.getElementById('hidden_exp').value = prm.exp;
  document.getElementById('hidden_sig').value = prm.sig;

  // Защита на фронте: нет подписи → не даём отправлять (бэк всё равно даст 403)
  if (!prm.type || !prm.exp || !prm.sig) {
    document.getElementById('auditForm').innerHTML =
      '<div class="msg-err" style="display:block">Ссылка недействительна. ' +
      'Откройте анкету по ссылке из письма.</div>';
    return;
  }
  FormCore.activateBlock(prm.type);

  var form = document.getElementById('auditForm');
  var ok = document.getElementById('auditThanks');
  var err = document.getElementById('auditError');
  form.addEventListener('submit', function (ev) {
    ev.preventDefault();
    err.style.display = 'none';
    var data = {};
    new FormData(form).forEach(function (v, k) { data[k] = v; });
    data.submitted_at = new Date().toISOString();
    var btn = form.querySelector('.btn-primary');
    btn.disabled = true; btn.textContent = 'Отправляю…';
    fetch(form.action, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data)
    }).then(function (r) {
      if (!r.ok) throw new Error('HTTP ' + r.status);
      form.querySelectorAll('.niche-block, .btn-primary').forEach(function (el) { el.style.display = 'none'; });
      ok.style.display = 'block';
    }).catch(function (e) {
      err.style.display = 'block';
      btn.disabled = false; btn.textContent = 'Получить расчёт';
    });
  });
})();
</script>
```

> Отличие от Tilda-версии: шлём JSON (`Content-Type: application/json`), а не FormData — бэк `_parse_payload` поддерживает оба, JSON чище. Same-origin → CORS не нужен.

- [ ] **Step 3: Проверить вручную** — открыть `frontend/forms/audit.html?type=legal&utm_inn=5957013158&exp=1&sig=1` локально (file:// или `python -m http.server`). Убедиться: показан блок legal, hidden-поля заполнены. Без `?sig` → сообщение «недействительна».

- [ ] **Step 4: Commit**

```bash
git add frontend/forms/audit.html
git commit -m "feat(frontend): audit.html — 4 ниши (manufacturing/legal/wholesale/services)"
```

---

## Task 3: audit.html — добавить ниши seller и assistant

**Files:**
- Modify: `frontend/forms/audit.html` (добавить 2 блока `.niche-block`)

**Interfaces:**
- Consumes: структуру блоков из Task 2.
- Produces: audit-форма на 6 ниш. Поля `qsl*` (seller) и `qa*` (assistant) ДОСЛОВНО из `NICHE_QUESTIONS`.

- [ ] **Step 1: Добавить блок seller** (после блока services, перед кнопкой):

```html
<!-- ════════ SELLER (маркетплейсы) ════════ -->
<div class="niche-block" data-niche="seller">
  <div class="niche-heading">Экспресс-аудит для селлеров маркетплейсов (5 вопросов)</div>
  <label for="qsl1">На каких маркетплейсах продаёте?</label>
  <input type="text" id="qsl1" name="qsl1_marketplaces" placeholder="Wildberries / Ozon / Яндекс.Маркет / несколько">
  <label for="qsl2">Сколько активных карточек товаров?</label>
  <input type="text" id="qsl2" name="qsl2_card_count" placeholder="например, 150">
  <label for="qsl3">Как сейчас следите за ценами конкурентов?</label>
  <select id="qsl3" name="qsl3_price_check">
    <option value="">— выберите —</option>
    <option value="вручную">Вручную</option>
    <option value="через сервис">Через сервис</option>
    <option value="никак">Никак</option>
  </select>
  <label for="qsl4">Как часто теряете первые места в выдаче из-за цены?</label>
  <select id="qsl4" name="qsl4_lost_positions">
    <option value="">— выберите —</option>
    <option value="ежедневно">Ежедневно</option>
    <option value="иногда">Иногда</option>
    <option value="не отслеживаю">Не отслеживаю</option>
  </select>
  <label for="qsl5">Какой оборот на маркетплейсах в месяц?</label>
  <input type="text" id="qsl5" name="qsl5_revenue_mp" placeholder="например, 2 000 000 ₽">
</div>
```

- [ ] **Step 2: Добавить блок assistant** (после seller). КРИТИЧНО: qa1 — радио с дословными вариантами:

```html
<!-- ════════ ASSISTANT (Авто-Помощник, горизонтальная ниша) ════════ -->
<div class="niche-block" data-niche="assistant">
  <div class="niche-heading">Экспресс-аудит: сколько времени съедает рутина (5 вопросов)</div>
  <label>Сколько часов в день у вас лично уходит на рутину?</label>
  <label style="font-weight:400"><input type="radio" name="qa1_routine_hours" value="до 1 часа"> до 1 часа</label>
  <label style="font-weight:400"><input type="radio" name="qa1_routine_hours" value="1–3 часа"> 1–3 часа</label>
  <label style="font-weight:400"><input type="radio" name="qa1_routine_hours" value="4–5 часов"> 4–5 часов</label>
  <label style="font-weight:400"><input type="radio" name="qa1_routine_hours" value="5+ часов"> 5+ часов</label>
  <label for="qa2">Какая рутинная задача бесит больше всего? (своими словами)</label>
  <textarea id="qa2" name="qa2_main_routine" placeholder="одной-двумя фразами"></textarea>
  <label for="qa3">Через сколько каналов общаетесь с клиентами?</label>
  <input type="text" id="qa3" name="qa3_channels" placeholder="мессенджеры / почта / звонки / Telegram">
  <label for="qa4">Сколько человек в команде, не считая вас?</label>
  <input type="text" id="qa4" name="qa4_team_size" placeholder="например, 2">
  <label for="qa5">Какие инструменты используете сейчас?</label>
  <select id="qa5" name="qa5_tools">
    <option value="">— выберите —</option>
    <option value="Excel">Excel</option>
    <option value="CRM">CRM</option>
    <option value="блокнот">Блокнот / на бумаге</option>
    <option value="ничего">Ничего</option>
  </select>
</div>
```

> Маркеры `до 1 часа`/`1–3 часа`/`4–5 часов`/`5+ часов` — ДОСЛОВНО (длинное тире `–`). Скоринг briefer матчит подстроки `5+`/`4`/`1`.

- [ ] **Step 3: Проверить вручную** — открыть `audit.html?type=assistant&utm_inn=5957013158&exp=1&sig=1`, выбрать «4–5 часов», заполнить, в DevTools Network посмотреть, что POST-payload содержит `"qa1_routine_hours":"4–5 часов"`. То же для `?type=seller`.

- [ ] **Step 4: Commit**

```bash
git add frontend/forms/audit.html
git commit -m "feat(frontend): audit.html — ниши seller + assistant (6 ниш всего)"
```

---

## Task 4: roi.html — 4 существующие ниши с формулами

**Files:**
- Create: `frontend/forms/roi.html`
- Source: адаптировать `deploy/tilda/roi_calculator_form.html` (формулы и поля готовы)

**Interfaces:**
- Consumes: `FormCore` из Task 1.
- Produces: ROI-калькулятор для 4 ниш; кнопка «Получить аудит» → `/f/audit?` с пробросом; POST на `/webhooks/roi-tilda`.

- [ ] **Step 1: Создать roi.html** — скелет + 4 блока полей (ДОСЛОВНО из `deploy/tilda/roi_calculator_form.html` строки 131-189, ключи `qrm*/qrl*/qrw*/qrs*`). Hidden-поля `utm_inn/type/exp/sig/wants_meeting/computed_roi_rub`. `action="https://api.aidigitalservice.ru/webhooks/roi-tilda"`. Блок `.roi-result` с `#roiAmount`, кнопка `<a class="btn-success" id="meetingLink">`.

- [ ] **Step 2: Инлайн-скрипт roi.html — формулы 4 ниш + расчёт** (формулы ДОСЛОВНО из Tilda-версии, строки 242-297). На своём домене упрощаем: обычный `fetch` вместо `sendBeacon`, обычный редирект:

```html
<script>
(function () {
  var prm = FormCore.parseParams();
  document.getElementById('hidden_inn').value = prm.inn;
  document.getElementById('hidden_type').value = prm.type;
  document.getElementById('hidden_exp').value = prm.exp;
  document.getElementById('hidden_sig').value = prm.sig;
  if (!prm.type || !prm.exp || !prm.sig) {
    document.getElementById('roiForm').innerHTML =
      '<div class="msg-err" style="display:block">Ссылка недействительна. Откройте по ссылке из письма.</div>';
    return;
  }
  FormCore.activateBlock(prm.type);

  var AUTOMATION_FACTOR = 0.7, WORK_HOURS_PER_MONTH = 160;
  function num(id) { var v = (document.getElementById(id) || {}).value || '';
    var n = parseFloat(String(v).replace(/[^\d.,]/g, '').replace(',', '.')); return isFinite(n) ? n : 0; }
  function calcManufacturing() { var h=num('qrm1'),p=num('qrm2'),s=num('qrm3'); if(!h||!p||!s)return null;
    return Math.round(h*4*p*(s/WORK_HOURS_PER_MONTH)*AUTOMATION_FACTOR); }
  function calcLegal() { var d=num('qrl1'),m=num('qrl2'),r=num('qrl3'); if(!d||!m||!r)return null;
    return Math.round(((d*m)/60)*r*AUTOMATION_FACTOR); }
  function calcWholesale() { var l=num('qrw1'),m=num('qrw2'),mg=num('qrw3'); if(!l||!m||!mg)return null;
    return Math.round(l*0.30*0.05*mg); }
  function calcServices() { var rq=num('qrs1'),m=num('qrs2'),s=num('qrs3'); if(!rq||!m||!s)return null;
    return Math.round(((rq*m*22)/60)*(s/WORK_HOURS_PER_MONTH)*AUTOMATION_FACTOR); }
  function calc() {
    if (prm.type==='manufacturing') return calcManufacturing();
    if (prm.type==='legal') return calcLegal();
    if (prm.type==='wholesale') return calcWholesale();
    if (prm.type==='services') return calcServices();
    return null; // seller/assistant — Task 5
  }
  function fmt(n){ return n.toString().replace(/\B(?=(\d{3})+(?!\d))/g,' ')+' ₽/мес'; }

  var form=document.getElementById('roiForm'), res=document.getElementById('roiResult'),
      amt=document.getElementById('roiAmount'), note=document.getElementById('roiNote'),
      hRoi=document.getElementById('hidden_roi'), link=document.getElementById('meetingLink'),
      hWants=document.getElementById('hidden_wants');

  function buildAuditUrl(){ var qs=new URLSearchParams();
    if(prm.inn)qs.set('utm_inn',prm.inn); qs.set('utm_source','roi_redirect');
    qs.set('type',prm.type); if(prm.exp)qs.set('exp',prm.exp); if(prm.sig)qs.set('sig',prm.sig);
    return '/f/audit?'+qs.toString(); }
  link.href = buildAuditUrl();

  document.getElementById('calcBtn').addEventListener('click', function(){
    var roi=calc();
    if(roi===null){ amt.textContent='Заполните все поля'; note.textContent=''; res.style.display='block'; hRoi.value=''; return; }
    hRoi.value=String(roi); amt.textContent=fmt(roi);
    note.textContent='или '+fmt(roi*12).replace('/мес','/год')+' — сумма, которую сейчас съедает рутина.';
    res.style.display='block';
  });
  link.addEventListener('click', function(){
    hWants.value='true';
    var data={}; new FormData(form).forEach(function(v,k){data[k]=v;}); data.submitted_at=new Date().toISOString();
    // Свой домен — обычный fetch keepalive (без Tilda-костыля sendBeacon). Переход по href.
    try { fetch(form.action,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data),keepalive:true}); } catch(e){}
  });
})();
</script>
```

- [ ] **Step 3: Проверить вручную** — `roi.html?type=manufacturing&utm_inn=5957013158&exp=1&sig=1`, ввести 10/3/80000, «Рассчитать» → сумма (10*4*3*(80000/160)*0.7 = 84000 ₽/мес). Кнопка «Получить аудит» href = `/f/audit?...type=manufacturing...`.

- [ ] **Step 4: Commit**

```bash
git add frontend/forms/roi.html
git commit -m "feat(frontend): roi.html — калькулятор 4 ниши с формулами + переход на /f/audit"
```

---

## Task 5: roi.html — формулы и поля для seller и assistant

**Files:**
- Modify: `frontend/forms/roi.html` (2 блока полей + 2 функции расчёта)

**Interfaces:**
- Consumes: структуру из Task 4.
- Produces: ROI на 6 ниш.

> ПРИМЕЧАНИЕ: для seller/assistant формул в Tilda НЕ было (ниши новее ROI-формы).
> Формулы ниже — НОВЫЕ, по аналогии (экономия времени/упущенная выручка).
> Консервативные, в том же стиле (AUTOMATION_FACTOR=0.7).

- [ ] **Step 1: Добавить блоки полей seller + assistant** (после блока services):

```html
<!-- SELLER -->
<div class="niche-block" data-niche="seller">
  <div class="niche-heading">Сколько теряете на ручном контроле цен?</div>
  <div class="niche-sub">3 вопроса, посчитаем упущенную выручку.</div>
  <label for="qrsl1">Сколько часов в неделю тратите на проверку цен конкурентов?</label>
  <input type="text" id="qrsl1" name="qrsl1_hours_per_week" placeholder="например, 7" inputmode="numeric">
  <label for="qrsl2">Сколько активных карточек?</label>
  <input type="text" id="qrsl2" name="qrsl2_cards" placeholder="например, 150" inputmode="numeric">
  <label for="qrsl3">Средний оборот на маркетплейсах в месяц (руб)?</label>
  <input type="text" id="qrsl3" name="qrsl3_revenue" placeholder="например, 2000000" inputmode="numeric">
</div>
<!-- ASSISTANT -->
<div class="niche-block" data-niche="assistant">
  <div class="niche-heading">Сколько стоит ваше время на рутине?</div>
  <div class="niche-sub">3 вопроса, посчитаем стоимость рутины.</div>
  <label for="qra1">Сколько часов в день лично уходит на рутину?</label>
  <input type="text" id="qra1" name="qra1_hours_per_day" placeholder="например, 4" inputmode="numeric">
  <label for="qra2">Сколько стоит час вашего времени (руб)?</label>
  <input type="text" id="qra2" name="qra2_hour_value" placeholder="например, 2000" inputmode="numeric">
  <label for="qra3">Сколько человек в команде, не считая вас?</label>
  <input type="text" id="qra3" name="qra3_team" placeholder="например, 2" inputmode="numeric">
</div>
```

- [ ] **Step 2: Добавить функции расчёта и ветки в `calc()`**:

```javascript
  // seller: упущенная выручка от ручного контроля цен.
  // Допущение: автоматизация цен возвращает ~2% оборота, теряемого на демпинге/опоздании.
  function calcSeller() { var h=num('qrsl1'),c=num('qrsl2'),rev=num('qrsl3'); if(!h||!c||!rev)return null;
    return Math.round(rev * 0.02 * AUTOMATION_FACTOR); }
  // assistant: стоимость рутины собственника в месяц.
  function calcAssistant() { var h=num('qra1'),val=num('qra2'),t=num('qra3'); if(!h||!val)return null;
    var perMonth = h * 22 * val; return Math.round(perMonth * AUTOMATION_FACTOR); }
```

И в `calc()` заменить `return null; // seller/assistant — Task 5` на:
```javascript
    if (prm.type==='seller') return calcSeller();
    if (prm.type==='assistant') return calcAssistant();
    return null;
```

- [ ] **Step 3: Проверить вручную** — `roi.html?type=assistant&exp=1&sig=1&utm_inn=5957013158`, ввести 4/2000/2 → (4*22*2000*0.7 = 123200 ₽/мес). И `?type=seller` 7/150/2000000 → (2000000*0.02*0.7 = 28000).

- [ ] **Step 4: Commit**

```bash
git add frontend/forms/roi.html
git commit -m "feat(frontend): roi.html — формулы seller + assistant (6 ниш)"
```

---

## Task 6: Деплой на VPS — nginx + env (ручной, на сервере)

**Files:**
- Modify (на VPS): `/etc/nginx/sites-enabled/api.aidigitalservice.ru.conf`
- Modify (на VPS): `/etc/ai-sdr/.env`
- Create (на VPS): `/var/www/forms/` (копия `frontend/forms/`)

> Это РУЧНЫЕ действия Михаила в веб-консоли Timeweb (VPS). Не автотестируется.
> Бэкенд-код НЕ трогаем — только конфиг и статика.

- [ ] **Step 1: Залить статику на VPS**

```bash
sudo mkdir -p /var/www/forms
# скопировать frontend/forms/* в /var/www/forms/ (git pull в /home/aisdr/app + cp, или scp)
sudo cp -r /home/aisdr/app/frontend/forms/* /var/www/forms/
```

- [ ] **Step 2: Добавить location в nginx** — в HTTPS-блоке (443) `api.aidigitalservice.ru.conf`, ПЕРЕД `location /`:

```nginx
    # Статика форм (свой фронт вместо Tilda). Отдаём с диска, НЕ в FastAPI.
    location ^~ /f/ {
        root /var/www/forms;
        try_files $uri $uri/ =404;
    }
```

> root /var/www/forms → запрос /f/roi ищет файл /var/www/forms/f/roi. Поэтому
> внутри /var/www/forms создать подпапку f/ ЛИБО использовать alias. Решение:
> положить файлы в /var/www/forms/f/ (roi.html, audit.html, assets/) — тогда
> `/f/roi.html` → `/var/www/forms/f/roi.html`. Уточнить: ссылки в env должны
> вести на `/f/roi.html` и `/f/audit.html` (с .html) ЛИБО добавить
> `try_files $uri $uri.html` для красивых URL без расширения.

- [ ] **Step 3: Проверить и перезагрузить nginx**

```bash
sudo nginx -t && sudo systemctl reload nginx
curl -sI https://api.aidigitalservice.ru/f/audit.html | head -1   # ожидаем 200
```

- [ ] **Step 4: Поменять env и рестарт backend**

```bash
# в /etc/ai-sdr/.env:
#   ROI_CALCULATOR_URL=https://api.aidigitalservice.ru/f/roi.html
#   AUDIT_URL=https://api.aidigitalservice.ru/f/audit.html
cd /home/aisdr/app && docker compose -f docker-compose.prod.yml up -d backend
docker compose -f docker-compose.prod.yml exec -T backend printenv | grep -iE "ROI_CALC|AUDIT_URL"
```

- [ ] **Step 5: Commit** (фиксируем факт деплоя в репо — переносим исходники форм; на VPS изменения не в git)

```bash
git add frontend/forms/
git commit -m "chore(frontend): формы готовы к деплою (nginx /f/ + env на свой домен)"
```

---

## Task 7: E2E-проверка на живой подписанной ссылке (Салават)

**Files:** нет (ручная проверка через прод)

- [ ] **Step 1: Сгенерить живой pitch** для лида Салавата (ИНН 5957013158, уже в БД, stage QUALIFIED):

```bash
docker compose -f docker-compose.prod.yml exec -T backend python -m scripts.dry_run_pitch 5957013158
```
Ожидаем: ссылка ведёт на `api.aidigitalservice.ru/f/roi.html?...type=assistant...` (НЕ tilda.ws).

- [ ] **Step 2: Открыть ссылку в браузере** — проверить: показан блок assistant, калькулятор считает, кнопка ведёт на `/f/audit.html` с теми же exp/sig.

- [ ] **Step 3: Пройти анкету** — заполнить 5 вопросов assistant (qa1=«4–5 часов»), отправить. Ожидаем экран «Спасибо».

- [ ] **Step 4: Проверить в БД**, что submission записался и Briefer отскорил:

```bash
docker compose -f docker-compose.prod.yml exec -T backend python -c "
from backend.db.session import SessionLocal
from backend.db.models import Lead
db=SessionLocal(); l=db.query(Lead).filter(Lead.inn=='5957013158').first()
print('stage:', l.stage)
print('briefer:', (l.enrichment or {}).get('briefer_verdict'))
db.close()"
```
Ожидаем: briefer_verdict с recommended_package=Авто-Помощник, score>0.

- [ ] **Step 5: Подтвердить Tilda исключена** — в pitch-ссылке нет `tilda.ws`. Tilda-аккаунт можно гасить (после готовности лендинга — Спека 2).

---

## Self-Review (выполнено при написании плана)

- **Spec coverage:** формы ROI+audit (T2-T5), 6 ниш (T3,T5), /f/ путь + env (T6),
  same-origin/HMAC (T2 инлайн), тестирование ручное (T7). Лендинг и accountant —
  вне скоупа (отдельные задачи), как в спеке. ✓
- **Placeholder scan:** формулы, поля, JS — все приведены дословно. seller/assistant
  ROI-формулы помечены как НОВЫЕ с обоснованием. ✓
- **Type consistency:** ключи полей `qm*/ql*/qw*/qs*/qsl*/qa*` сверены с NICHE_QUESTIONS;
  ROI-ключи `qr*` отдельные (другая форма, не идут в Briefer). `FormCore` API
  одинаков в Task 1/2/4. ✓
- **Открытый момент (T6 Step 2):** точная nginx-директива (`/f/roi.html` с .html
  vs красивый URL через try_files) — решается при деплое, оба варианта расписаны.
