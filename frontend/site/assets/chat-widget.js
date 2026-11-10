// chat-widget.js — чат-виджет сайта-витрины AI Digital Service.
// Тонкий клиент: НЕ содержит бизнес-логики, только fetch + рендер.
// Глобальная window.openWidget() вызывается Task 12 (кнопка карточки).
(function () {
  'use strict';

  // API base — то же, что в form.html (action="https://api.aidigitalservice.ru/...")
  var API_BASE = 'https://api.aidigitalservice.ru';

  // v2 (28.10): сессии старого сайта были без согласия на ПДн — заводим заново.
  var STORAGE_KEY = 'chat_session_id_v2';

  // ─── Состояние ───────────────────────────────────────────────────────────────
  var sessionId = null;
  var panelOpen = false;

  // ─── DOM-элементы (создаются при инициализации) ────────────────────────────
  var fab, panel, regScreen, chatScreen, regForm, regName, regEmail, regPhone, regAgree, regErr;
  var chatLog, chatInput, sendBtn, typingEl;

  // ─── Инициализация ─────────────────────────────────────────────────────────
  function init() {
    buildDOM();
    restoreFromStorage();
  }

  function buildDOM() {
    // FAB — плавающая кнопка
    fab = document.createElement('button');
    fab.type = 'button';
    fab.className = 'chat-fab';
    fab.setAttribute('aria-label', 'Открыть чат с консультантом');
    fab.innerHTML = '<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"></path></svg>';
    fab.addEventListener('click', toggleWidget);

    // Панель чата
    panel = document.createElement('div');
    panel.className = 'chat-panel';
    panel.setAttribute('role', 'dialog');
    panel.setAttribute('aria-label', 'Чат с консультантом');
    panel.setAttribute('aria-modal', 'true');

    // Шапка панели
    var header = document.createElement('div');
    header.className = 'chat-header';
    var title = document.createElement('span');
    title.className = 'chat-title';
    title.textContent = 'Консультант';
    var closeBtn = document.createElement('button');
    closeBtn.type = 'button';
    closeBtn.className = 'chat-close';
    closeBtn.setAttribute('aria-label', 'Закрыть чат');
    closeBtn.textContent = '✕';
    closeBtn.addEventListener('click', closeWidget);
    header.appendChild(title);
    header.appendChild(closeBtn);

    // Экран регистрации
    regScreen = document.createElement('div');
    regScreen.className = 'chat-reg';

    var regHeading = document.createElement('p');
    regHeading.className = 'chat-reg-hint';
    regHeading.textContent = 'Представьтесь, чтобы начать диалог. Email или телефон — хотя бы одно поле.';

    regForm = document.createElement('form');
    regForm.noValidate = true;

    regName = makeInput('text', 'chat-name', 'Ваше имя', false);
    regEmail = makeInput('email', 'chat-email', 'Email', false);
    regPhone = makeInput('tel', 'chat-phone', 'Телефон', false);

    // Согласие на обработку ПДн: без него диалог не начинается (152-ФЗ).
    var regAgreeWrap = document.createElement('label');
    regAgreeWrap.className = 'chat-agree';
    regAgree = document.createElement('input');
    regAgree.type = 'checkbox';
    regAgreeWrap.appendChild(regAgree);
    var regAgreeText = document.createElement('span');
    regAgreeText.innerHTML = 'Согласен на обработку персональных данных и передачу переписки сервису нейросети по <a href="politika.html" target="_blank">политике</a>';
    regAgreeWrap.appendChild(regAgreeText);

    regErr = document.createElement('div');
    regErr.className = 'chat-reg-err';
    regErr.setAttribute('role', 'alert');
    regErr.setAttribute('aria-live', 'polite');

    var regSubmit = document.createElement('button');
    regSubmit.type = 'submit';
    regSubmit.className = 'btn btn-primary chat-reg-btn';
    regSubmit.textContent = 'Начать →';

    regForm.appendChild(regName.wrap);
    regForm.appendChild(regEmail.wrap);
    regForm.appendChild(regPhone.wrap);
    regForm.appendChild(regAgreeWrap);
    regForm.appendChild(regErr);
    regForm.appendChild(regSubmit);
    regForm.addEventListener('submit', function (ev) { ev.preventDefault(); submitRegister(); });

    regScreen.appendChild(regHeading);
    regScreen.appendChild(regForm);

    // Экран чата
    chatScreen = document.createElement('div');
    chatScreen.className = 'chat-main';
    chatScreen.style.display = 'none';

    chatLog = document.createElement('div');
    chatLog.className = 'chat-log';
    chatLog.setAttribute('aria-live', 'polite');
    chatLog.setAttribute('aria-label', 'История переписки');

    var inputRow = document.createElement('div');
    inputRow.className = 'chat-input-row';

    chatInput = document.createElement('input');
    chatInput.type = 'text';
    chatInput.className = 'chat-input';
    chatInput.placeholder = 'Напишите вопрос…';
    chatInput.setAttribute('aria-label', 'Текст сообщения');
    chatInput.addEventListener('keydown', function (ev) {
      if (ev.key === 'Enter' && !ev.shiftKey) { ev.preventDefault(); sendMessage(); }
    });

    sendBtn = document.createElement('button');
    sendBtn.type = 'button';
    sendBtn.className = 'chat-send-btn';
    sendBtn.setAttribute('aria-label', 'Отправить');
    sendBtn.textContent = '→';
    sendBtn.addEventListener('click', sendMessage);

    inputRow.appendChild(chatInput);
    inputRow.appendChild(sendBtn);

    chatScreen.appendChild(chatLog);
    chatScreen.appendChild(inputRow);

    // Сборка панели
    panel.appendChild(header);
    panel.appendChild(regScreen);
    panel.appendChild(chatScreen);

    document.body.appendChild(fab);
    document.body.appendChild(panel);
  }

  function makeInput(type, id, placeholder, required) {
    var wrap = document.createElement('div');
    wrap.className = 'chat-field';
    var inp = document.createElement('input');
    inp.type = type;
    inp.id = id;
    inp.placeholder = placeholder;
    inp.required = required;
    inp.className = 'chat-inp';
    wrap.appendChild(inp);
    return { wrap: wrap, el: inp };
  }

  // ─── Тоггл виджета ─────────────────────────────────────────────────────────
  function toggleWidget() {
    if (panelOpen) { closeWidget(); } else { openWidget(); }
  }

  window.openWidget = function openWidget() {
    panelOpen = true;
    panel.classList.add('open');
    fab.setAttribute('aria-expanded', 'true');
    // Фокус на первое поле
    if (regScreen.style.display !== 'none') {
      regName.el.focus();
    } else {
      chatInput.focus();
    }
  };

  function closeWidget() {
    panelOpen = false;
    panel.classList.remove('open');
    fab.setAttribute('aria-expanded', 'false');
  }

  // ─── Регистрация ───────────────────────────────────────────────────────────
  function submitRegister() {
    var name = regName.el.value.trim();
    var email = regEmail.el.value.trim();
    var phone = regPhone.el.value.trim();

    // Хотя бы один из email/phone обязателен
    if (!email && !phone) {
      showRegErr('Укажите email или телефон — хотя бы одно поле.');
      return;
    }
    if (!regAgree.checked) {
      showRegErr('Нужно согласие на обработку персональных данных.');
      return;
    }
    hideRegErr();

    var payload = { name: name, email: email, phone: phone };

    setRegLoading(true);
    fetch(API_BASE + '/chat/register', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    })
      .then(function (r) { return r.json(); })
      .then(function (res) {
        setRegLoading(false);
        if (res && res.session_id) {
          sessionId = res.session_id;
          try { localStorage.setItem(STORAGE_KEY, sessionId); } catch (e) { /* private mode */ }
          switchToChat();
          if (res.greeting) {
            renderMessage('bot', res.greeting);
          }
        } else {
          showRegErr('Не удалось создать сессию. Попробуйте ещё раз.');
        }
      })
      .catch(function () {
        setRegLoading(false);
        showRegErr('Ошибка соединения. Проверьте интернет и попробуйте ещё раз.');
      });
  }

  function setRegLoading(on) {
    var btn = regForm.querySelector('.chat-reg-btn');
    if (btn) { btn.disabled = on; btn.textContent = on ? 'Отправка…' : 'Начать →'; }
  }

  function showRegErr(msg) {
    regErr.textContent = msg;
    regErr.classList.add('visible');
  }

  function hideRegErr() {
    regErr.textContent = '';
    regErr.classList.remove('visible');
  }

  // ─── Переключение экранов ──────────────────────────────────────────────────
  function switchToChat() {
    regScreen.style.display = 'none';
    chatScreen.style.display = 'flex';
    chatInput.focus();
  }

  function switchToReg() {
    chatScreen.style.display = 'none';
    regScreen.style.display = '';
  }

  // ─── Отправка сообщения ────────────────────────────────────────────────────
  function sendMessage() {
    var text = chatInput.value.trim();
    if (!text || !sessionId) return;

    chatInput.value = '';
    renderMessage('user', text);
    showTyping();
    setSendLoading(true);

    fetch(API_BASE + '/chat/message', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session_id: sessionId, text: text })
    })
      .then(function (r) { return r.json(); })
      .then(function (res) {
        setSendLoading(false);
        hideTyping();
        var reply = (res && res.reply) ? res.reply : null;
        if (reply) {
          renderMessage('bot', reply);
        } else {
          renderMessage('bot', 'Извините, временные неполадки. Оставьте заявку — ответим лично.');
        }
      })
      .catch(function (err) {
        setSendLoading(false);
        hideTyping();
        // лог в консоль для отладки (CF-таймаут / сеть / 5xx) — пользователю показываем мягкий fallback
        if (window.console) { console.warn('chat-widget: /chat/message failed', err); }
        renderMessage('bot', 'Извините, временные неполадки. Оставьте заявку — ответим лично.');
      });
  }

  function setSendLoading(on) {
    if (sendBtn) { sendBtn.disabled = on; }
    if (chatInput) { chatInput.disabled = on; }
  }

  // ─── Индикатор «печатает…» ─────────────────────────────────────────────────
  function showTyping() {
    if (typingEl) return;
    typingEl = document.createElement('div');
    typingEl.className = 'chat-msg bot chat-typing';
    typingEl.setAttribute('aria-label', 'Консультант печатает');
    var d = document.createElement('span');
    d.className = 'typing-dots';
    // три точки как отдельные span для анимации
    for (var i = 0; i < 3; i++) {
      var dot = document.createElement('span');
      dot.textContent = '•';
      d.appendChild(dot);
    }
    typingEl.appendChild(d);
    chatLog.appendChild(typingEl);
    scrollBottom();
  }

  function hideTyping() {
    if (typingEl && typingEl.parentNode) {
      typingEl.parentNode.removeChild(typingEl);
    }
    typingEl = null;
  }

  // ─── Рендер пузыря ─────────────────────────────────────────────────────────
  // Ссылки, которые бот шлёт клиенту: полные https://… и относительные пути
  // вида /form.html. Относительные превращаем в абсолютные на текущем origin.
  var LINK_RE = /(https?:\/\/[^\s]+|\/[A-Za-z0-9_\-]+\.html\b)/g;

  // Кладём текст в узел, превращая ссылки в кликабельные <a>. XSS-безопасно:
  // и текст, и href ставятся через textContent/href-свойство (не innerHTML),
  // href дополнительно ограничен схемами http/https/относительный путь.
  function appendLinkified(node, text) {
    var last = 0, m;
    LINK_RE.lastIndex = 0;
    while ((m = LINK_RE.exec(text)) !== null) {
      if (m.index > last) {
        node.appendChild(document.createTextNode(text.slice(last, m.index)));
      }
      var raw = m[0];
      // Хвостовая пунктуация (точка/запятая/скобка) — не часть ссылки.
      var trail = '';
      while (raw.length && '.,;:!?)]}'.indexOf(raw.charAt(raw.length - 1)) !== -1) {
        trail = raw.charAt(raw.length - 1) + trail;
        raw = raw.slice(0, -1);
      }
      var href = raw.charAt(0) === '/' ? (window.location.origin + raw) : raw;
      if (/^https?:\/\//.test(href)) {
        var a = document.createElement('a');
        a.href = href;
        a.textContent = raw;
        a.target = '_blank';
        a.rel = 'noopener noreferrer';
        node.appendChild(a);
      } else {
        node.appendChild(document.createTextNode(raw));
      }
      if (trail) node.appendChild(document.createTextNode(trail));
      last = m.index + m[0].length;
    }
    if (last < text.length) {
      node.appendChild(document.createTextNode(text.slice(last)));
    }
  }

  // Inline-разметка внутри строки: **жирный** + ссылки. Разбиваем по **…**,
  // жирные куски кладём в <strong>, остальное — через appendLinkified.
  // XSS-safe: только createElement/textContent, никакого innerHTML.
  function appendInline(node, text) {
    var parts = text.split(/\*\*(.+?)\*\*/g); // нечётные индексы = содержимое **…**
    for (var i = 0; i < parts.length; i++) {
      if (!parts[i]) continue;
      if (i % 2 === 1) {
        var strong = document.createElement('strong');
        appendLinkified(strong, parts[i]);
        node.appendChild(strong);
      } else {
        appendItalic(node, parts[i]);
      }
    }
  }

  // *курсив*: бот им выделяет призыв в конце ответа — без этого видны звёздочки.
  function appendItalic(node, text) {
    var parts = text.split(/\*([^*\s][^*]*?)\*/g); // нечётные индексы = содержимое *…*
    for (var i = 0; i < parts.length; i++) {
      if (!parts[i]) continue;
      if (i % 2 === 1) {
        var em = document.createElement('em');
        appendLinkified(em, parts[i]);
        node.appendChild(em);
      } else {
        appendLinkified(node, parts[i]);
      }
    }
  }

  // Разбор ответа бота на блоки: пустая строка → новый абзац <p>; строки
  // «* », «- », «• » → пункты списка <ul><li>. Внутри блоков — appendInline
  // (жирный + кликабельные ссылки). Так простыня превращается в читаемую
  // структуру. Всё XSS-safe (createElement/textContent).
  function renderRichText(container, text) {
    var lines = text.replace(/\r\n/g, '\n').split('\n');
    var para = null; // накопитель строк текущего абзаца
    var list = null;  // текущий <ul>

    function flushPara() {
      if (!para) return;
      var p = document.createElement('p');
      p.className = 'chat-p';
      para.forEach(function (l, idx) {
        if (idx > 0) p.appendChild(document.createElement('br'));
        appendInline(p, l);
      });
      container.appendChild(p);
      para = null;
    }
    function flushList() {
      if (list) { container.appendChild(list); list = null; }
    }

    lines.forEach(function (raw) {
      var l = raw.trim();
      if (!l) { flushPara(); flushList(); return; } // пустая строка = разрыв блока
      if (/^[*\-•]\s+/.test(l)) {                    // пункт списка
        flushPara();
        if (!list) { list = document.createElement('ul'); list.className = 'chat-list'; }
        var li = document.createElement('li');
        appendInline(li, l.replace(/^[*\-•]\s+/, ''));
        list.appendChild(li);
      } else {                                        // обычная строка абзаца
        flushList();
        if (!para) para = [];
        para.push(l);
      }
    });
    flushPara();
    flushList();
  }

  function renderMessage(role, text) {
    var msg = document.createElement('div');
    // whitelist роли — сервер не должен влиять на className произвольной строкой
    var safeRole = (role === 'user' || role === 'bot') ? role : 'bot';
    msg.className = 'chat-msg ' + safeRole;
    // Бот отвечает структурой (абзацы, списки, **жирный**) — рендерим её
    // читаемо. Реплики пользователя — простой текст (без разметки).
    if (safeRole === 'bot') {
      renderRichText(msg, text);
    } else {
      appendLinkified(msg, text);
    }
    chatLog.appendChild(msg);
    scrollBottom();
  }

  function scrollBottom() {
    chatLog.scrollTop = chatLog.scrollHeight;
  }

  // ─── Восстановление из localStorage ───────────────────────────────────────
  function restoreFromStorage() {
    var stored;
    try { stored = localStorage.getItem(STORAGE_KEY); } catch (e) { stored = null; }
    if (!stored) return;

    sessionId = stored;
    // Пробуем подтянуть историю (опционально — не блокирует работу при ошибке)
    fetch(API_BASE + '/chat/history/' + encodeURIComponent(sessionId))
      .then(function (r) {
        if (!r.ok) throw new Error('history not found');
        return r.json();
      })
      .then(function (res) {
        // /chat/history отдаёт голый массив [{role, content}], НЕ {messages:[...]}
        if (!Array.isArray(res) || res.length === 0) {
          // Сессия пустая или невалидна — остаёмся на экране регистрации
          sessionId = null;
          try { localStorage.removeItem(STORAGE_KEY); } catch (e) { /* ignore */ }
          return;
        }
        // Восстанавливаем переписку (поле content; роль assistant → bot для класса пузыря)
        switchToChat();
        res.forEach(function (m) {
          if (m && m.role && m.content) {
            renderMessage(m.role === 'assistant' ? 'bot' : m.role, m.content);
          }
        });
      })
      .catch(function () {
        // История недоступна — не пускаем в чат мимо регистрации и согласия:
        // забываем сессию, человек представится заново (бэк узнает его по почте).
        sessionId = null;
        try { localStorage.removeItem(STORAGE_KEY); } catch (e) { /* ignore */ }
      });
  }

  // ─── Старт ────────────────────────────────────────────────────────────────
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
