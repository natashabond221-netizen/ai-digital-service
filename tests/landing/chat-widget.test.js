/*
 * Чат-виджет сайта студии: разметка ответов бота.
 * 10.11: бот писал «*Оставьте заявку…*» курсивом, а виджет понимал только
 * **жирный** — посетитель видел звёздочки.
 */
const fs = require('fs');
const path = require('path');

const SRC = fs.readFileSync(
  path.join(__dirname, '../../frontend/site/assets/chat-widget.js'), 'utf8');

async function botMessage(content) {
  document.body.innerHTML = '';
  localStorage.setItem('chat_session_id_v2', 's1');
  global.fetch = vi.fn(() => Promise.resolve({
    ok: true, json: () => Promise.resolve([{ role: 'assistant', content }]),
  }));
  new Function(SRC)();
  await new Promise((r) => setTimeout(r, 0));
  return document.querySelector('.chat-msg.bot');
}

test('курсив *…* показывается курсивом, без звёздочек', async () => {
  const msg = await botMessage('Цена от **30 000 ₽**.\n\n*Обсудим детали на созвоне!*');
  expect(msg.querySelector('em').textContent).toBe('Обсудим детали на созвоне!');
  expect(msg.querySelector('strong').textContent).toBe('30 000 ₽');
  expect(msg.textContent).not.toContain('*');
});

test('строки «* пункт» по-прежнему список', async () => {
  const msg = await botMessage('Что входит:\n* сайт\n* бот');
  expect([...msg.querySelectorAll('li')].map((li) => li.textContent)).toEqual(['сайт', 'бот']);
});
