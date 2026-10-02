/*
 * Счётчик событий лендинга.
 *
 * Один слой-посредник между страницей и счётчиком. Страница зовёт
 * track('hero_signup'), и ей всё равно, куда это уедет. Причина: счётчик
 * ещё не выбран окончательно, а когда выберем — менять придётся ОДНО
 * место, а не пятнадцать вызовов по разметке.
 *
 * Событие уходит в Метрику и в пиксель VK Рекламы — в тот, что включён
 * (пустой номер = выключен). До загрузки счётчиков события копятся в
 * очереди и досылаются после. Страница при этом работает целиком:
 * разметка не знает, подключён счётчик или нет, и падать ей не от чего.
 */
(function () {
  'use strict';

  // Номер счётчика Яндекс.Метрики. Пустая строка = счётчик выключен.
  // Числом: так его выдаёт кабинет, и цели сверяются с этим же номером.
  var YM_ID = 113243443;

  // ID пикселя VK Рекламы (кабинет: «Конверсии» → «Пиксели»). Пустая
  // строка = пиксель выключен. Числом — так номер стоит в коде цели,
  // который выдаёт кабинет: _tmr.push({ ..., id: 3798754, ... }).
  var VK_PIXEL_ID = 3798754;

  var queue = [];
  // Метрика инициализирована: события уходят сразу, а не копятся.
  var loaded = false;

  function send(name, payload) {
    // Метрика могла не догрузиться (блокировщик, медленная сеть) —
    // заглушка ym копит вызовы до прихода tag.js.
    if (YM_ID && typeof window.ym === 'function') {
      try {
        window.ym(YM_ID, 'reachGoal', name, payload);
      } catch (e) {
        // Счётчик не должен ронять страницу НИКОГДА. Молча проглатываем:
        // потеря одного события дешевле сломанной кнопки.
      }
    }

    // Пиксель VK: формат цели — из справки Top.Mail.Ru (на нём пиксель и
    // работает). Сумма покупки — в value, она суммируется по цели.
    if (VK_PIXEL_ID) {
      var goal = { id: VK_PIXEL_ID, type: 'reachGoal', goal: name };
      if (payload.order_price) goal.value = payload.order_price;
      (window._tmr = window._tmr || []).push(goal);
    }
  }

  /*
   * Отправить событие.
   *
   * name   — короткое имя в snake_case, например 'plan_click'
   * params — необязательные подробности, например { plan: 'author' }
   */
  function track(name, params) {
    var payload = params || {};

    queue.push({ name: name, params: payload, at: Date.now() });
    if (queue.length > 200) queue.shift();

    // Событие до загрузки счётчика не теряется: load() дошлёт очередь.
    // И само событие — повод грузить: «Спасибо» шлёт покупку сразу при
    // открытии, и ждать 4 с там нельзя — вкладку могут закрыть.
    if (loaded) send(name, payload);
    else start();
  }

  /*
   * Загрузить Метрику.
   *
   * Отложено до первого касания страницы (скролл, клик, движение мыши)
   * или до 4 секунд бездействия. Причина: LCP лендинга 192 мс, внешний
   * скрипт в <head> съел бы этот запас целиком. К моменту, когда человек
   * впервые шевельнулся, первый экран давно отрисован.
   */
  function load() {
    if (VK_PIXEL_ID) {
      (window._tmr = window._tmr || []).push(
        { id: VK_PIXEL_ID, type: 'pageView', start: Number(new Date()) });
      var p = document.createElement('script');
      p.src = 'https://top-fwz1.mail.ru/js/code.js';
      p.async = true;
      p.id = 'tmr-code';
      document.head.appendChild(p);
    }
    loaded = true;
    if (!YM_ID) return flush();

    var s = document.createElement('script');
    s.src = 'https://mc.yandex.ru/metrika/tag.js?id=' + YM_ID;
    s.async = true;
    document.head.appendChild(s);

    window.ym = window.ym || function () {
      (window.ym.a = window.ym.a || []).push(arguments);
    };
    window.ym.l = Number(new Date());

    window.ym(YM_ID, 'init', {
      ssr: true,
      ecommerce: 'dataLayer',
      clickmap: true,
      trackLinks: true,
      accurateTrackBounce: true,
      webvisor: true
    });

    flush();
  }

  // Дослать события, накопленные до загрузки счётчиков.
  function flush() {
    queue.forEach(function (e) { send(e.name, e.params); });
  }

  var started = false;
  function start() {
    if (started) return;
    started = true;
    ['scroll', 'pointerdown', 'keydown'].forEach(function (ev) {
      removeEventListener(ev, start);
    });
    load();
  }

  ['scroll', 'pointerdown', 'keydown'].forEach(function (ev) {
    addEventListener(ev, start, { passive: true, once: true });
  });
  setTimeout(start, 4000);

  window.track = track;
  // Очередь открыта для проверки: в консоли видно, что события летят,
  // даже когда счётчик ещё не подключён.
  window.trackQueue = queue;
})();
