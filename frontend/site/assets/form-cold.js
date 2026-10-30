// form-cold.js — холодная форма сайта-витрины.
// Тонкий клиент: НЕ считает ROI (это делает бэк). Собирает поля + UTM, шлёт
// в /webhooks/cold-lead, показывает computed_roi_rub из ответа (обе ветки A/B).
(function () {
  var form = document.getElementById('coldForm');
  var typeSel = document.getElementById('type');
  var modal = document.getElementById('roiModal');
  var amountEl = document.getElementById('roiAmount');
  var noteEl = document.getElementById('roiNote');
  var errBox = document.getElementById('formErr');
  var okBox = document.getElementById('formOk');

  // Переключение блока полей по выбранной нише.
  function activateNiche(type) {
    var blocks = document.querySelectorAll('.niche-fields');
    for (var i = 0; i < blocks.length; i++) {
      blocks[i].setAttribute(
        'data-active',
        blocks[i].getAttribute('data-niche') === type ? 'true' : 'false'
      );
    }
  }
  typeSel.addEventListener('change', function () { activateNiche(typeSel.value); });
  activateNiche(typeSel.value);

  // UTM из URL → собираем для отправки (аналитика рекламы с первого дня).
  function parseUtm() {
    var p = new URL(document.URL).searchParams, out = {};
    ['utm_source', 'utm_medium', 'utm_campaign', 'utm_content', 'utm_term'].forEach(function (k) {
      var v = (p.get(k) || '').trim();
      if (v) out[k] = v;
    });
    return out;
  }

  function formatRub(n) {
    return String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ' ') + ' ₽/мес';
  }

  modal.addEventListener('click', function (e) {
    if (e.target === modal || e.target.id === 'modalClose') {
      modal.setAttribute('data-open', 'false');
    }
  });

  var opened = Date.now();
  form.addEventListener('submit', function (ev) {
    ev.preventDefault();
    errBox.classList.remove('err'); errBox.style.display = 'none';
    okBox.classList.remove('ok'); okBox.style.display = 'none';

    var fd = new FormData(form);
    var utm = parseUtm();
    Object.keys(utm).forEach(function (k) { fd.append(k, utm[k]); });
    fd.append('ft', String(Date.now() - opened));  // бэк отсеивает ботов без ft

    fetch(form.action, { method: 'POST', body: fd })
      .then(function (r) { return r.json(); })
      .then(function (res) {
        var st = res && res.status;
        if (st === 'rejected_mx' || st === 'rejected_rate_limit') {
          errBox.textContent = 'Проверьте корректность email и попробуйте ещё раз.';
          errBox.classList.add('err');
          return;
        }
        if (res && res.computed_roi_rub != null) {
          // Показ цифры — для ОБЕИХ веток (A и B), как в тёплом roi.html.
          amountEl.textContent = formatRub(res.computed_roi_rub);
          noteEl.textContent = 'или ' + formatRub(res.computed_roi_rub * 12).replace('/мес', '/год');
          var toAudit = document.getElementById('roiToAudit');
          if (toAudit) {
            var niche = (typeSel && typeSel.value) ? encodeURIComponent(typeSel.value) : '';
            toAudit.href = 'audit.html' + (niche ? ('?type=' + niche) : '');
          }
          modal.setAttribute('data-open', 'true');
        } else {
          // Заявка принята, но ROI не посчитан (мало данных) — мягкое подтверждение.
          okBox.classList.add('ok');
        }
      })
      .catch(function () { errBox.classList.add('err'); });
  });
})();
