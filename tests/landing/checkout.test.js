/*
 * Тариф запоминается при клике по кнопке оплаты. У статических ссылок
 * Продамуса нет своего адреса успеха (поле urlSuccess задаётся только при
 * создании ссылки), поэтому все три возвращают на ОДИН общий Success URL
 * /spasibo.html — и тариф «Спасибо» узнаёт из этой памяти браузера.
 */
const fs = require('fs');
const path = require('path');

const INDEX = fs.readFileSync(
  path.join(__dirname, '../../frontend/landing/index.html'), 'utf8');

// Ссылка Продамуса → тариф. Сверено с ценами карточек 01.10.
const BY_LINK = {
  '140b6ff8-f92f-4e32-b592-eef08f9d7d6c': 'song',
  '24354896-87f5-44c1-8762-9b9b5a05273e': 'song_clip',
  'e9b42061-0d28-45fa-a2c0-840837769d35': 'host',
};

function payLinks(doc) {
  return Array.from(doc.querySelectorAll('a[href*="payform.ru"]'));
}

test('у каждой кнопки оплаты тариф совпадает со ссылкой', () => {
  const doc = new DOMParser().parseFromString(INDEX, 'text/html');
  const links = payLinks(doc);
  expect(links).toHaveLength(6);
  for (const a of links) {
    const id = new URL(a.href).searchParams.get('paymentLinkId');
    expect(a.getAttribute('data-plan')).toBe(BY_LINK[id]);
  }
});

test('клик по кнопке оплаты запоминает тариф', () => {
  document.documentElement.innerHTML = INDEX;
  // Встроенный скрипт счётчика событий — тот, что ловит data-track.
  const code = Array.from(document.querySelectorAll('script:not([src])'))
    .map((s) => s.textContent).find((t) => t.includes("closest('[data-track]')"));
  localStorage.clear();
  new Function(code)();

  const btn = document.querySelector('[data-track="plan_host"]');
  btn.addEventListener('click', (e) => e.preventDefault());
  btn.click();

  const saved = JSON.parse(localStorage.getItem('checkout_plan'));
  expect(saved.plan).toBe('host');
  expect(Date.now() - saved.at).toBeLessThan(1000);
});
