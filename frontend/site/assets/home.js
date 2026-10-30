// home.js — главная: шапка, сцена «путь заявки» по прокрутке, карусель отраслей, форма заявки.
(function () {
  var reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  var opened = Date.now();  // ft: бэк отсеивает заявки без него и быстрее 3 с — это боты
  var $ = function (s, r) { return (r || document).querySelector(s); };
  var $$ = function (s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); };

  // Шапка темнеет, когда страница прокручена.
  var top = $('#top');
  function onTopScroll() { top.classList.toggle('scrolled', scrollY > 40); }

  // ---- Сцена: прогресс 0..1 по высоте секции → шаг 1..5, в конце итог (6).
  var scene = $('#put'), dev = $('#dev'), title = $('#devTitle');
  var caps = $$('.cap', scene), bars = $$('.steps i', scene), layers = $$('.layer', dev);
  var msgs = $$('.l2 .m', dev), pills = $$('.pill', dev), cols = $$('.col', dev);
  var deal = $('#deal'), l3 = $('.l3', dev), tgn = $('.tgn', dev), vkn = $('.vkn', dev);
  var TITLES = { 1: 'kuhni-perm.ru', 2: 'AI-помощник · Кухни на заказ', 3: 'AI-помощник · Кухни на заказ', 4: 'amoCRM · Воронка «Кухни»', 5: 'amoCRM · Воронка «Кухни»' };
  // Пороги шагов (доля прокрутки сцены): 1 сайт, 2 бот, 3 перенос, 4 воронка, 5 уведомление, 6 итог.
  var EDGES = [0, .14, .38, .54, .72, .9];

  function render(p) {
    var s = 1;
    for (var i = 0; i < EDGES.length; i++) if (p >= EDGES[i]) s = i + 1;
    var screen = Math.min(s, 5);
    caps.forEach(function (c) { c.classList.toggle('on', +c.dataset.s === s); });
    bars.forEach(function (b, i) { b.classList.toggle('on', i < screen); });
    layers.forEach(function (l) { l.classList.toggle('on', +l.dataset.l === Math.min(screen, 4)); });
    title.textContent = TITLES[screen];

    // Шаг 2: реплики и метки появляются по ходу прокрутки внутри шага.
    var t2 = s < 2 ? 0 : s > 2 ? 1 : (p - EDGES[1]) / (EDGES[2] - EDGES[1]);
    var shown = Math.ceil(t2 * msgs.length + .001);
    msgs.forEach(function (m, i) { m.classList.toggle('on', i < shown); });
    pills.forEach(function (pl, i) { pl.classList.toggle('on', s === 2 && shown >= 2 + i * 2); });

    // Шаг 3: вторая половина шага — карточка «падает» в папку.
    l3.classList.toggle('drop', s > 3 || (s === 3 && (p - EDGES[2]) / (EDGES[3] - EDGES[2]) > .5));

    // Шаг 4: сделка едет «Новая заявка» → «Квалифицирован» → «Замер назначен».
    var t4 = s < 4 ? 0 : s > 4 ? 1 : (p - EDGES[3]) / (EDGES[4] - EDGES[3]);
    var stage = t4 < .33 ? 0 : t4 < .66 ? 1 : 2;
    deal.style.left = 'calc(' + stage + ' * ((100% - 32px) / 5 + 8px))';
    cols.forEach(function (c, i) { c.classList.toggle('done', i < stage); c.classList.toggle('cur', i === stage); });

    // Шаг 5 и итог: уведомления, монитор приглушён.
    tgn.classList.toggle('on', s >= 5); vkn.classList.toggle('on', s >= 5);
    dev.classList.toggle('dim', s >= 5);
  }

  function onSceneScroll() {
    var r = scene.getBoundingClientRect();
    var p = Math.min(1, Math.max(0, -r.top / (r.height - innerHeight)));
    render(p);
  }

  // ---- Карусель отраслей: по две карточки, стрелками (на телефоне — свайп).
  var track = $('#track'), prev = $('#prev'), next = $('#next'), cnt = $('#cnt'), dots = $$('#dots i');
  var cards = $$('.nc', track), page = 0, PER = 2, pages = Math.ceil(cards.length / PER);
  function go(n) {
    page = Math.max(0, Math.min(pages - 1, n));
    track.style.transform = 'translateX(calc(' + (-page * 100) + '% - ' + (page * 24) + 'px))';
    cnt.textContent = (page * PER + 1) + '–' + Math.min(cards.length, page * PER + PER) + ' из ' + cards.length;
    dots.forEach(function (d, i) { d.classList.toggle('on', i === page); });
    prev.disabled = page === 0; next.disabled = page === pages - 1;
  }
  prev.addEventListener('click', function () { go(page - 1); });
  next.addEventListener('click', function () { go(page + 1); });
  go(0);

  // ---- Клик по услуге отмечает её в форме.
  $$('[data-need]').forEach(function (a) {
    a.addEventListener('click', function () {
      var box = $('#need input[value="' + a.dataset.need + '"]');
      if (box) box.checked = true;
    });
  });

  // ---- Форма → /webhooks/cold-lead (email обязателен, остальное бэк сохранит в анкету).
  var form = $('#lead'), msg = $('#formmsg');
  function say(text) { msg.textContent = text; msg.className = 'formmsg on err'; }
  form.addEventListener('submit', function (e) {
    e.preventDefault();
    msg.className = 'formmsg';
    var el = form.elements;
    if (!el.name.value.trim()) return say('Напишите, как вас зовут.');
    if (!el.email.value || !el.email.checkValidity()) return say('Проверьте email.');
    if (!el.agree.checked) return say('Нужно согласие на обработку персональных данных.');
    var fd = new FormData(form);
    var need = fd.getAll('need'); fd.delete('need'); fd.delete('agree');
    if (need.length) fd.append('need', need.join(', '));
    fd.append('utm_source', new URL(location.href).searchParams.get('utm_source') || 'site_home');
    fd.append('ft', String(Date.now() - opened));
    var btn = form.querySelector('button'); btn.disabled = true;
    fetch(form.action, { method: 'POST', body: fd })
      .then(function (r) { return r.json(); })
      .then(function (res) {
        var st = res && res.status;
        if (st === 'rejected_mx') return say('Похоже, в email опечатка. Проверьте адрес.');
        if (st === 'rejected_rate_limit') return say('Слишком много попыток. Попробуйте через минуту.');
        $('#formbox').classList.add('sent');
      })
      .catch(function () { say('Не получилось отправить. Напишите нам: m.gorbunov@aidigitalservice.ru'); })
      .then(function () { btn.disabled = false; });
  });

  // Без анимации сцена не закрепляется и сразу показывает итог.
  if (reduce) render(1);
  else { addEventListener('scroll', onSceneScroll, { passive: true }); onSceneScroll(); }
  addEventListener('scroll', onTopScroll, { passive: true });
  onTopScroll();
})();
