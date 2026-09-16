/*
 * Счётчик событий лендинга.
 *
 * Один слой-посредник между страницей и счётчиком. Страница зовёт
 * track('hero_signup'), и ей всё равно, куда это уедет. Причина: счётчик
 * ещё не выбран окончательно, а когда выберем — менять придётся ОДНО
 * место, а не пятнадцать вызовов по разметке.
 *
 * Пока YM_ID пуст, события копятся в очереди и никуда не уходят.
 * Страница при этом работает целиком: разметка не знает, подключён
 * счётчик или нет, и падать ей не от чего.
 */
(function () {
  'use strict';

  // Номер счётчика Яндекс.Метрики. Пустая строка = счётчик выключен.
  // Вписать сюда номер после регистрации — больше ничего менять не надо.
  var YM_ID = '';

  var queue = [];

  /*
   * Отправить событие.
   *
   * name   — короткое имя в snake_case, например 'plan_click'
   * params — необязательные подробности, например { plan: 'author' }
   */
  function track(name, params) {
    var payload = params || {};

    // Метрика могла не догрузиться (блокировщик, медленная сеть).
    // Тогда событие просто ложится в очередь, а страница живёт дальше.
    if (YM_ID && typeof window.ym === 'function') {
      try {
        window.ym(YM_ID, 'reachGoal', name, payload);
      } catch (e) {
        // Счётчик не должен ронять страницу НИКОГДА. Молча проглатываем:
        // потеря одного события дешевле сломанной кнопки.
      }
    }

    queue.push({ name: name, params: payload, at: Date.now() });
    if (queue.length > 200) queue.shift();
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
    if (!YM_ID) return;

    var s = document.createElement('script');
    s.src = 'https://mc.yandex.ru/metrika/tag.js';
    s.async = true;
    document.head.appendChild(s);

    window.ym = window.ym || function () {
      (window.ym.a = window.ym.a || []).push(arguments);
    };
    window.ym.l = Number(new Date());

    window.ym(YM_ID, 'init', {
      clickmap: true,
      trackLinks: true,
      accurateTrackBounce: true,
      webvisor: true
    });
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
