// site.js — анимации уровня 2: scroll-reveal через IntersectionObserver.
// Hover и парение иконок — на CSS. При prefers-reduced-motion reveal не
// применяем (контент сразу виден).
(function () {
  if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  var els = document.querySelectorAll('.reveal');
  if (!('IntersectionObserver' in window) || !els.length) return;
  var io = new IntersectionObserver(function (entries) {
    entries.forEach(function (e) {
      if (e.isIntersecting) {
        e.target.classList.add('revealed');
        io.unobserve(e.target);
      }
    });
  }, { threshold: 0.12 });
  els.forEach(function (el) { el.classList.add('reveal-armed'); io.observe(el); });
})();
