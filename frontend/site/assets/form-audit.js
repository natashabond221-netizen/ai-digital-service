// form-audit.js — страница аудита сайта-витрины (без HMAC).
// Тонкий клиент: читает ?type=, показывает нужный блок ниши, шлёт FormData
// на /webhooks/audit-site. ИНН необязателен, email обязателен.
(function () {
  var form = document.getElementById('auditForm');
  if (!form) return;

  var params = new URL(document.URL).searchParams;
  var niche = (params.get('type') || '').trim().toLowerCase();

  var typeField = form.querySelector('[name="type"]');
  if (typeField) typeField.value = niche;

  var blocks = document.querySelectorAll('.niche-fields');
  for (var i = 0; i < blocks.length; i++) {
    blocks[i].setAttribute(
      'data-active',
      blocks[i].getAttribute('data-niche') === niche ? 'true' : 'false'
    );
  }

  var errBox = document.getElementById('auditErr');
  var okBox = document.getElementById('auditOk');

  form.addEventListener('submit', function (ev) {
    ev.preventDefault();
    if (errBox) errBox.classList.remove('err');
    if (okBox) okBox.classList.remove('ok');

    var fd = new FormData(form);
    var btn = form.querySelector('.btn');
    if (btn) { btn.disabled = true; btn.textContent = 'Отправляю…'; }

    fetch(form.action, { method: 'POST', body: fd })
      .then(function (r) {
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json();
      })
      .then(function () {
        form.innerHTML =
          '<h2>Готовим план 🚀</h2><p>Спасибо! Разберём ответы и пришлём ' +
          'расчёт и план на вашу почту.</p>';
      })
      .catch(function () {
        if (errBox) errBox.classList.add('err');
        if (btn) { btn.disabled = false; btn.textContent = 'Получить разбор и ТЗ'; }
      });
  });
})();
