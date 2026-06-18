/* form.js — общий движок форм (parse URL, переключение блоков ниш, отправка). */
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

  // Заполнить hidden-поля из URL. Если type/exp/sig нет — вернуть false (форма
  // открыта не по подписанной ссылке → webhook всё равно даст 403).
  function fillHidden(prm) {
    var ids = { utm_inn: prm.inn, type: prm.type, exp: prm.exp, sig: prm.sig };
    for (var k in ids) {
      var el = document.getElementById('hidden_' + k);
      if (el) el.value = ids[k];
    }
    return !!(prm.type && prm.exp && prm.sig);
  }

  // Собрать значения видимого блока + hidden в plain-объект для JSON.
  function collect(form) {
    var data = {};
    var fd = new FormData(form);
    fd.forEach(function (v, k) { data[k] = v; });
    data.submitted_at = new Date().toISOString();
    return data;
  }

  global.FormCore = {
    VALID: VALID,
    parseParams: parseParams,
    activateBlock: activateBlock,
    fillHidden: fillHidden,
    collect: collect
  };
})(window);
