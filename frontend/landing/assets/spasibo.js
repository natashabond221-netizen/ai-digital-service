/*
 * Сигнал покупки со страницы «Спасибо».
 *
 * Оплата подтверждается вебхуком Продамуса на сервере, но у сервера нет
 * cookie посетителя — привязать покупку к рекламе он не может. Поэтому
 * сигнал отдаёт браузер покупателя: Продамус возвращает его сюда по
 * общему адресу успеха (Success URL в настройках платёжной страницы).
 *
 * Тариф: метка ?plan= в адресе, если есть; иначе — запомненный при клике
 * по кнопке оплаты на главной. У статических ссылок своего адреса успеха
 * нет — поле urlSuccess задаётся только при создании ссылки.
 *
 * Своих параметров (номер заказа, сумма) Продамус в адрес успеха не
 * подставляет — сверено по справке 01.10. Отсюда два следствия:
 *  - сумма — из блока тарифов лендинга
 *    (источник истины для цен, см. backend/api/payments.py);
 *  - заход сюда — не доказательство оплаты, а сигнал для рекламы.
 *    Доступ выдаёт только вебхук.
 */
(function () {
  'use strict';

  // Метки адресов успеха трёх платёжных ссылок. Имена — как у целей
  // кнопок plan_song / plan_song_clip / plan_host.
  var PLANS = ['song', 'song_clip', 'host'];
  var SENT = 'purchase_sent';
  var CLICKED = 'checkout_plan';
  // Сколько живёт память клика. Оплата через приложение банка или
  // повторная попытка — дело минут, но не дней.
  var CLICK_TTL = 24 * 60 * 60 * 1000;

  function storage(fn) {
    // sessionStorage может быть закрыт (приватный режим) — не повод
    // ронять страницу.
    try { return fn(window.sessionStorage); } catch (e) { return null; }
  }

  /*
   * Тариф из блока тарифов главной: название и цена карточки, в которой
   * стоит кнопка data-track="plan_<тариф>". null — если не нашлось.
   */
  function offer(html, plan) {
    var doc = new DOMParser().parseFromString(html, 'text/html');
    var btn = doc.querySelector('[data-track="plan_' + plan + '"]');
    var card = btn && btn.closest('.plan');
    var price = card && card.querySelector('.plan__price');
    var digits = price ? price.textContent.replace(/\D/g, '') : '';
    if (!digits) return null;
    return { name: card.querySelector('h3').textContent.trim(),
             price: Number(digits) };
  }

  function report(plan, o) {
    var params = { plan: plan };
    if (o) {
      params.order_price = o.price;
      params.currency = 'RUB';
      // E-commerce Метрики: номер заказа обязателен, а Продамус его сюда
      // не отдаёт — свой, уникальный на заход.
      (window.dataLayer = window.dataLayer || []).push({
        ecommerce: {
          currencyCode: 'RUB',
          purchase: {
            actionField: { id: 'web-' + Date.now() + '-' +
                           Math.random().toString(36).slice(2, 8) },
            products: [{ id: plan, name: o.name, price: o.price, quantity: 1 }]
          }
        }
      });
    }
    if (typeof window.track === 'function') window.track('purchase', params);
  }

  /*
   * Тариф, запомненный при клике по кнопке оплаты. Память стирается при
   * чтении: следующий заход на «Спасибо» её не повторит.
   */
  function clickedPlan() {
    try {
      var saved = JSON.parse(localStorage.getItem(CLICKED));
      localStorage.removeItem(CLICKED);
      return saved && Date.now() - saved.at < CLICK_TTL ? saved.plan : null;
    } catch (e) { return null; }
  }

  var url = new URL(window.location.href);
  var fromClick = clickedPlan();
  var plan = url.searchParams.get('plan') || fromClick;
  if (url.searchParams.has('plan')) {
    // Метку стираем сразу: обновление страницы не должно дать вторую покупку.
    url.searchParams.delete('plan');
    history.replaceState(history.state, '', url.pathname + url.search + url.hash);
  }

  if (PLANS.indexOf(plan) < 0 || storage(function (s) { return s.getItem(SENT); })) {
    window.spasiboReady = Promise.resolve();
    return;
  }
  // Один раз за визит: открытие из истории в той же вкладке не считается.
  storage(function (s) { s.setItem(SENT, plan); });

  window.spasiboReady = fetch('/', { credentials: 'same-origin' })
    .then(function (r) { return r.ok ? r.text() : ''; })
    .then(function (html) { return html ? offer(html, plan) : null; })
    .catch(function () { return null; })
    // Цены не достали — покупку всё равно засчитываем, без суммы:
    // факт оплаты для рекламы важнее суммы.
    .then(function (o) { report(plan, o); });
})();
