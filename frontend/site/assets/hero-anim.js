// hero-anim.js — hero-анимация «хаос рутины → взрыв-звезда → порядок MAS».
// Механика 1:1 из согласованного прототипа (docs/.../2026-06-19-hero-animation-prototype.html),
// адаптирована под реальный слот .hero-anim внутри .hero-visual.
//
// Контракт fallback (ТЗ):
//   - prefers-reduced-motion ИЛИ нет IntersectionObserver/WAAPI/JS → модуль ничего не создаёт,
//     .hero-anim остаётся :empty (display:none по CSS) → пользователь видит статичный hero.webp.
//   - при готовности оверлей перекрывает картинку и проигрывает сценарий ОДИН раз по входу в вьюпорт.
(function () {
  'use strict';

  if (window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  if (!('IntersectionObserver' in window)) return;

  var host = document.querySelector('.hero-visual .hero-anim');
  if (!host) return;
  // WAAPI обязателен для лучей/капель; нет — оставляем статичную картинку.
  if (typeof host.animate !== 'function') return;

  // ─── Стили анимационного слоя (инжектим из модуля — декоративные, принадлежат анимации) ───
  var css =
    '.hero-anim{pointer-events:none}' +
    '.hero-visual.hero-anim-on img{opacity:0}' +   // анимация играет → fallback-картинку прячем
    '.hero-anim .stage{position:absolute;inset:0;overflow:hidden;' +
      'background:radial-gradient(ellipse at 50% 50%, rgba(45,27,78,.45) 0%, rgba(11,5,24,.0) 72%)}' +
    '.hero-anim .particle{position:absolute;left:0;top:0;width:30px;height:30px;' +
      'display:flex;align-items:center;justify-content:center;will-change:transform,opacity;' +
      'filter:drop-shadow(0 0 6px var(--violet))}' +
    '.hero-anim .particle svg{width:100%;height:100%}' +
    '.hero-anim .net-line{position:absolute;height:1.5px;left:0;top:0;transform-origin:left center;' +
      'background:linear-gradient(90deg,rgba(96,165,250,0),rgba(96,165,250,.7),rgba(139,92,246,0));' +
      'opacity:0;will-change:opacity;z-index:1}' +
    '.hero-anim .flash{position:absolute;inset:0;z-index:4;opacity:0;will-change:opacity,transform;' +
      'background:radial-gradient(circle at 50% 50%, rgba(255,255,255,.95) 0%, rgba(217,70,239,.6) 18%, rgba(139,92,246,.25) 35%, transparent 60%)}' +
    '.hero-anim .ray{position:absolute;left:50%;top:50%;z-index:3;transform-origin:center bottom;' +
      'opacity:0;width:10px;height:160px;will-change:transform,opacity;' +
      'background:linear-gradient(to top,rgba(255,255,255,.95) 0%,rgba(217,70,239,.85) 20%,rgba(139,92,246,.5) 55%,transparent 100%);' +
      'clip-path:polygon(50% 0,100% 100%,0 100%);filter:drop-shadow(0 0 8px var(--pink))}' +
    '.hero-anim .drop{position:absolute;left:50%;top:50%;z-index:3;width:10px;height:10px;opacity:0;' +
      'will-change:transform,opacity;' +
      'background:radial-gradient(circle at 50% 35%, #fff 0%, var(--pink) 55%, rgba(217,70,239,0) 100%);' +
      'border-radius:50% 50% 50% 50% / 60% 60% 40% 40%;box-shadow:0 0 12px 3px rgba(217,70,239,.8)}';
  // --pink нет в палитре сайта (только во внутренних правилах) — объявим локально для слоя.
  var styleEl = document.createElement('style');
  styleEl.textContent = '.hero-anim{--pink:#d946ef}' + css;
  document.head.appendChild(styleEl);

  var stage = document.createElement('div');
  stage.className = 'stage';
  var flash = document.createElement('div');
  flash.className = 'flash';
  stage.appendChild(flash);
  host.appendChild(stage);

  var W = function () { return stage.clientWidth; };
  var H = function () { return stage.clientHeight; };

  // Единый цвет всех иконок — бренд-виолет (одинаковый размер задаёт CSS .particle).
  var IC = '#8b5cf6';

  // Иконки рутины (10) — формы из прототипа, цвет унифицирован.
  var ICONS = [
    '<svg viewBox="0 0 24 24" fill="none" stroke="' + IC + '" stroke-width="1.6"><rect x="5" y="3" width="14" height="18" rx="2"/><line x1="8" y1="8" x2="16" y2="8"/><line x1="8" y1="12" x2="16" y2="12"/><line x1="8" y1="16" x2="13" y2="16"/></svg>',
    '<svg viewBox="0 0 24 24" fill="none" stroke="' + IC + '" stroke-width="1.6"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h6a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg>',
    '<svg viewBox="0 0 24 24" fill="none" stroke="' + IC + '" stroke-width="1.5"><circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M5 5l2 2M17 17l2 2M19 5l-2 2M7 17l-2 2"/></svg>',
    '<svg viewBox="0 0 24 24" fill="none" stroke="' + IC + '" stroke-width="1.5"><path d="M12 3v18M7 21h10M5 7h14M12 5l-6 2 3 5a3 3 0 0 1-6 0M12 5l6 2-3 5a3 3 0 0 0 6 0"/></svg>',
    '<svg viewBox="0 0 24 24" fill="none" stroke="' + IC + '" stroke-width="1.5"><rect x="5" y="3" width="14" height="18" rx="2"/><line x1="8" y1="7" x2="16" y2="7"/><circle cx="8.5" cy="12" r=".6" fill="' + IC + '"/><circle cx="12" cy="12" r=".6" fill="' + IC + '"/><circle cx="15.5" cy="12" r=".6" fill="' + IC + '"/><circle cx="8.5" cy="16" r=".6" fill="' + IC + '"/><circle cx="12" cy="16" r=".6" fill="' + IC + '"/><circle cx="15.5" cy="16" r=".6" fill="' + IC + '"/></svg>',
    '<svg viewBox="0 0 24 24" fill="none" stroke="' + IC + '" stroke-width="1.6"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>',
    '<svg viewBox="0 0 24 24" fill="none" stroke="' + IC + '" stroke-width="1.5"><path d="M3 8l9-5 9 5v8l-9 5-9-5z"/><path d="M3 8l9 5 9-5M12 13v8"/></svg>',
    '<svg viewBox="0 0 24 24" fill="none" stroke="' + IC + '" stroke-width="1.6"><path d="M4 19V5M4 19h16"/><path d="M7 15l4-4 3 3 5-6"/></svg>',
    '<svg viewBox="0 0 24 24" fill="none" stroke="' + IC + '" stroke-width="1.6"><path d="M9 11l2 2 4-4"/><rect x="4" y="4" width="16" height="16" rx="2"/></svg>',
    '<svg viewBox="0 0 24 24" fill="none" stroke="' + IC + '" stroke-width="1.5"><path d="M4 5h16v11H9l-4 4z"/><line x1="8" y1="9" x2="16" y2="9"/><line x1="8" y1="12.5" x2="13" y2="12.5"/></svg>'
  ];

  // Агенты-ядра (3) — формы из прототипа, цвет/размер унифицированы с рутиной.
  var AGENTS = [
    '<svg viewBox="0 0 24 24" fill="none" stroke="' + IC + '" stroke-width="1.4"><path d="M12 2l8.5 5v10L12 22l-8.5-5V7z"/><circle cx="12" cy="12" r="3.2" fill="' + IC + '" fill-opacity=".25"/><circle cx="12" cy="12" r="3.2"/><circle cx="12" cy="12" r="1" fill="' + IC + '"/></svg>',
    '<svg viewBox="0 0 24 24" fill="none" stroke="' + IC + '" stroke-width="1.3"><circle cx="12" cy="12" r="2.6" fill="' + IC + '" fill-opacity=".3"/><circle cx="12" cy="12" r="2.6"/><ellipse cx="12" cy="12" rx="9" ry="3.4"/><ellipse cx="12" cy="12" rx="9" ry="3.4" transform="rotate(60 12 12)"/><ellipse cx="12" cy="12" rx="9" ry="3.4" transform="rotate(120 12 12)"/></svg>',
    '<svg viewBox="0 0 24 24" fill="none" stroke="' + IC + '" stroke-width="1.3"><circle cx="12" cy="12" r="3.4" fill="' + IC + '" fill-opacity=".25"/><circle cx="12" cy="12" r="3.4"/><circle cx="4.5" cy="6" r="1.5"/><circle cx="19.5" cy="6" r="1.5"/><circle cx="5" cy="19" r="1.5"/><circle cx="19" cy="19" r="1.5"/><path d="M9.5 9.8L6 7M14.5 9.8L18 7M9.7 14.3L6.2 17.5M14.3 14.3l3.5 3.2"/></svg>'
  ];

  var particles = [];

  function buildParticles() {
    particles.forEach(function (p) { p.el.remove(); });
    particles = [];
    var cx0 = W() / 2, cy0 = H() / 2;
    var N_AGENTS = 5, N_ROUTINE = 12, total = N_AGENTS + N_ROUTINE;

    var gw = Math.min(W() * 0.5, 580);
    var topY = cy0 - Math.min(H() * 0.22, 110);
    var rcols = 6, rrows = 2;
    var rgw = gw, rgh = Math.min(H() * 0.26, 130);
    var rX0 = cx0 - rgw / 2, rX1 = cx0 + rgw / 2;
    var rY0 = cy0 + Math.min(H() * 0.02, 10);
    var rY1 = rY0 + rgh;

    for (var i = 0; i < total; i++) {
      var isAgent = i < N_AGENTS;
      var el = document.createElement('div');
      el.className = 'particle' + (isAgent ? ' agent' : '');
      el.innerHTML = isAgent ? AGENTS[i % AGENTS.length] : ICONS[(i - N_AGENTS) % ICONS.length];
      stage.appendChild(el);

      var sy = Math.random() * (H() - 60) + 15, sx;
      if (isAgent) sx = W() * 0.58 + Math.random() * W() * 0.40;
      else         sx = Math.random() * W() * 0.42 + 10;

      var tx, ty;
      if (isAgent) {
        tx = cx0 - gw / 2 + gw * (i / (N_AGENTS - 1));
        ty = topY;
      } else {
        var k = i - N_AGENTS, c = k % rcols, r = Math.floor(k / rcols);
        tx = rX0 + (rX1 - rX0) * (c / (rcols - 1));
        ty = rY0 + (rrows > 1 ? (rY1 - rY0) * (r / (rrows - 1)) : 0);
      }
      particles.push({ el: el, sx: sx, sy: sy, tx: tx, ty: ty, isAgent: isAgent,
        wob: Math.random() * 6 + 2, ph: Math.random() * Math.PI * 2 });
    }
  }

  function at(p, x, y, s, o, rot) {
    p.el.style.transform = 'translate(' + x + 'px,' + y + 'px) scale(' + s + ') rotate(' + rot + 'deg)';
    p.el.style.opacity = o;
  }

  var raf, t0;
  var DUR = { chaos: 1600, gather: 1200, blast: 500, settle: 1500 };
  var TOTAL = DUR.chaos + DUR.gather + DUR.blast + DUR.settle;

  function ease(t) { return t < .5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2; }
  function easeOut(t) { return 1 - Math.pow(1 - t, 3); }

  var DIRS = [
    { ang: 0, main: true }, { ang: 90, main: true }, { ang: 180, main: true }, { ang: 270, main: true },
    { ang: 45, main: false }, { ang: 135, main: false }, { ang: 225, main: false }, { ang: 315, main: false }
  ];

  function spawnRays() {
    DIRS.forEach(function (d) {
      var ray = document.createElement('div'); ray.className = 'ray'; stage.appendChild(ray);
      var len = d.main ? (Math.max(W(), H()) * 0.55) : (Math.max(W(), H()) * 0.30);
      var w = d.main ? 14 : 8;
      ray.style.height = len + 'px';
      ray.style.width = w + 'px';
      if (!d.main) ray.style.opacity = '.55';
      ray.animate([
        { transform: 'translate(-50%,-100%) rotate(' + d.ang + 'deg) scaleY(0)', opacity: d.main ? 1 : .6, offset: 0 },
        { transform: 'translate(-50%,-100%) rotate(' + d.ang + 'deg) scaleY(1)', opacity: d.main ? 1 : .55, offset: 0.35 },
        { transform: 'translate(-50%,-100%) rotate(' + d.ang + 'deg) scaleY(1.05)', opacity: 0, offset: 1 }
      ], { duration: d.main ? 620 : 480, easing: 'cubic-bezier(.15,.7,.2,1)', fill: 'forwards' });
      setTimeout(function () { ray.remove(); }, 800);
    });
  }

  function spawnDrops() {
    DIRS.forEach(function (d) {
      var count = d.main ? 4 : 2;
      var reach = d.main ? Math.max(W(), H()) * 0.5 : Math.max(W(), H()) * 0.28;
      for (var k = 0; k < count; k++) {
        var drop = document.createElement('div'); drop.className = 'drop'; stage.appendChild(drop);
        var rad = (d.ang - 90) * Math.PI / 180;
        var dist = reach * (0.55 + Math.random() * 0.55);
        var jitter = (Math.random() - 0.5) * 0.18;
        var tx = Math.cos(rad + jitter) * dist;
        var ty = Math.sin(rad + jitter) * dist;
        var sz = d.main ? (8 + Math.random() * 8) : (5 + Math.random() * 4);
        drop.style.width = sz + 'px'; drop.style.height = sz + 'px';
        var tailAng = d.ang + 'deg';
        (function (drop) {
          drop.animate([
            { transform: 'translate(-50%,-50%) rotate(' + tailAng + ') translate(0,0) scale(.6,.6)', opacity: 1, offset: 0 },
            { transform: 'translate(-50%,-50%) rotate(' + tailAng + ') translate(' + (tx * 0.5) + 'px,' + (ty * 0.5) + 'px) scale(.9,1.6)', opacity: 1, offset: 0.4 },
            { transform: 'translate(-50%,-50%) rotate(' + tailAng + ') translate(' + tx + 'px,' + ty + 'px) scale(.3,.8)', opacity: 0, offset: 1 }
          ], { duration: 600 + Math.random() * 300, easing: 'cubic-bezier(.2,.75,.25,1)', fill: 'forwards', delay: Math.random() * 80 });
          setTimeout(function () { drop.remove(); }, 1050);
        })(drop);
      }
    });
  }

  var blasted = false;
  function fireBlast() {
    flash.animate([
      { opacity: 0, transform: 'scale(.5)' },
      { opacity: 1, transform: 'scale(1)' },
      { opacity: 0, transform: 'scale(1.3)' }
    ], { duration: 450, easing: 'ease-out' });
    spawnRays();
    spawnDrops();
  }

  function frame(now) {
    if (!t0) t0 = now;
    var e = now - t0;
    if (e > TOTAL) e = TOTAL;
    var cx = W() / 2, cy = H() / 2, t;

    if (e < DUR.chaos) {
      particles.forEach(function (p) {
        var dx = Math.sin(e / 300 + p.ph) * p.wob, dy = Math.cos(e / 260 + p.ph) * p.wob;
        at(p, p.sx + dx, p.sy + dy, 1, 1, dx * 0.6);
      });
    } else if (e < DUR.chaos + DUR.gather) {
      t = ease((e - DUR.chaos) / DUR.gather);
      particles.forEach(function (p) {
        var x = p.sx + (cx - p.sx) * t, y = p.sy + (cy - p.sy) * t, s = 1 - 0.45 * t;
        at(p, x, y, s, 1, t * 180);
      });
    } else if (e < DUR.chaos + DUR.gather + DUR.blast) {
      if (!blasted) { blasted = true; fireBlast(); }
      t = (e - DUR.chaos - DUR.gather) / DUR.blast;
      particles.forEach(function (p) { at(p, cx, cy, 0.55, 1 - t, 180 + t * 120); });
    } else {
      t = easeOut((e - DUR.chaos - DUR.gather - DUR.blast) / DUR.settle);
      particles.forEach(function (p) {
        var x = cx + (p.tx - cx) * t, y = cy + (p.ty - cy) * t;
        at(p, x, y, 0.55 + 0.45 * t, t, 120 - 120 * t);
      });
      drawNet(t);
    }

    if (e < TOTAL) raf = requestAnimationFrame(frame);
  }

  var links = [], lines = [];
  function buildLines() {
    lines.forEach(function (l) { l.remove(); }); lines = []; links = [];
    var agents = particles.filter(function (p) { return p.isAgent; });
    var routine = particles.filter(function (p) { return !p.isAgent; });
    routine.forEach(function (r) {
      var best = agents[0], bd = Infinity;
      agents.forEach(function (a) { var d = Math.abs(a.tx - r.tx); if (d < bd) { bd = d; best = a; } });
      links.push({ a: best, b: r });
      var el = document.createElement('div'); el.className = 'net-line'; stage.appendChild(el);
      lines.push(el);
    });
  }
  function drawNet(t) {
    var o = (t > 0.5 ? (t - 0.5) * 2 : 0) * 0.55;
    links.forEach(function (lk, i) {
      var el = lines[i]; if (!el) return;
      var ax = lk.a.tx + 21, ay = lk.a.ty + 21, bx = lk.b.tx + 15, by = lk.b.ty + 15;
      var dx = bx - ax, dy = by - ay, len = Math.hypot(dx, dy), ang = Math.atan2(dy, dx) * 180 / Math.PI;
      el.style.width = len + 'px';
      el.style.transform = 'translate(' + ax + 'px,' + ay + 'px) rotate(' + ang + 'deg)';
      el.style.opacity = o;
    });
  }

  function play() {
    cancelAnimationFrame(raf);
    blasted = false; t0 = null;
    // Анимация активна → прячем fallback-картинку, чтобы не просвечивала из-под сцены.
    var visual = host.parentNode;
    if (visual) visual.classList.add('hero-anim-on');
    buildParticles(); buildLines();
    raf = requestAnimationFrame(frame);
  }

  // Триггер: один проигрыш по входу hero в вьюпорт. Без зацикливания.
  var played = false;
  var io = new IntersectionObserver(function (entries) {
    entries.forEach(function (en) {
      if (en.isIntersecting && !played) {
        played = true;
        io.unobserve(en.target);
        play();
      }
    });
  }, { threshold: 0.35 });
  io.observe(host);
})();
