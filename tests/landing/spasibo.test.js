/*
 * Страница «Спасибо» — сигнал покупки. Продамус возвращает сюда по
 * urlSuccess ссылки: /spasibo.html?plan=song|song_clip|host (своих
 * параметров в адрес успеха он не подставляет — сверено по справке).
 * Сумма — из блока тарифов лендинга: он источник истины для цен.
 */
const fs = require('fs');
const path = require('path');

const LANDING = path.join(__dirname, '../../frontend/landing');
const SRC = fs.readFileSync(path.join(LANDING, 'assets/spasibo.js'), 'utf8');
const INDEX = fs.readFileSync(path.join(LANDING, 'index.html'), 'utf8');

let track;

function open(search, { indexOk = true } = {}) {
  window.history.replaceState(null, '', '/spasibo.html' + search);
  track = vi.fn();
  window.track = track;
  delete window.dataLayer;
  global.fetch = vi.fn(() => indexOk
    ? Promise.resolve({ ok: true, text: () => Promise.resolve(INDEX) })
    : Promise.reject(new Error('сеть')));
  new Function(SRC)();
  return window.spasiboReady;
}

beforeEach(() => { sessionStorage.clear(); localStorage.clear(); });

test.each([
  ['song', 490], ['song_clip', 3490], ['host', 7900],
])('тариф %s → цель purchase с суммой %d из блока тарифов', async (plan, price) => {
  await open('?plan=' + plan);
  expect(track).toHaveBeenCalledTimes(1);
  expect(track).toHaveBeenCalledWith('purchase',
    { plan: plan, order_price: price, currency: 'RUB' });
});

test('ecommerce-покупка в dataLayer: id заказа, товар, цена', async () => {
  await open('?plan=song_clip');
  const ec = window.dataLayer[0].ecommerce;
  expect(ec.currencyCode).toBe('RUB');
  expect(ec.purchase.actionField.id).toBeTruthy();
  expect(ec.purchase.products).toEqual([
    { id: 'song_clip', name: 'Песня и клип', price: 3490, quantity: 1 },
  ]);
});

test('метка стирается из адреса — F5 вторую покупку не даст', async () => {
  await open('?plan=song&utm_source=vk');
  expect(window.location.search).toBe('?utm_source=vk');
});

test('повторное открытие в том же визите — без второй покупки', async () => {
  await open('?plan=song');
  await open('?plan=song');
  expect(track).not.toHaveBeenCalled();
  expect(window.dataLayer).toBeUndefined();
});

test('без тарифа или с чужим тарифом — не покупка', async () => {
  await open('');
  expect(track).not.toHaveBeenCalled();
  await open('?plan=free');
  expect(track).not.toHaveBeenCalled();
});

test('цены не достать — покупка всё равно засчитана, без суммы', async () => {
  await open('?plan=song', { indexOk: false });
  expect(track).toHaveBeenCalledWith('purchase', { plan: 'song' });
});

// --- Общий Success URL: тариф из памяти клика по кнопке оплаты ---

function remember(plan, agoMs) {
  localStorage.setItem('checkout_plan',
    JSON.stringify({ plan: plan, at: Date.now() - agoMs }));
}

test('без метки в адресе тариф берётся из клика по кнопке оплаты', async () => {
  remember('host', 10 * 60 * 1000);
  await open('');
  expect(track).toHaveBeenCalledWith('purchase',
    { plan: 'host', order_price: 7900, currency: 'RUB' });
  // Использованная память стирается: следующий визит её не повторит.
  expect(localStorage.getItem('checkout_plan')).toBeNull();
});

test('клик старше суток — не покупка', async () => {
  remember('host', 25 * 60 * 60 * 1000);
  await open('');
  expect(track).not.toHaveBeenCalled();
});

test('метка в адресе главнее памяти клика', async () => {
  remember('host', 1000);
  await open('?plan=song');
  expect(track).toHaveBeenCalledWith('purchase',
    { plan: 'song', order_price: 490, currency: 'RUB' });
});
