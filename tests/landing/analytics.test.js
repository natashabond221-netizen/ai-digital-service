/*
 * Слой track() лендинга. Запуск (из frontend/studio, там стоит vitest):
 *   npx vitest run --config ../../tests/landing/vitest.config.mjs
 */
const fs = require('fs');
const path = require('path');

const SRC = fs.readFileSync(path.join(__dirname, '../../frontend/landing/assets/analytics.js'), 'utf8');

function boot(pixelId) {
  // Каждый тест — с чистого листа: свежий head, без ym и пикселя.
  document.head.innerHTML = '';
  delete window.ym;
  delete window._tmr;
  delete window.dataLayer;
  delete window.track;
  // Номер пикселя подменяем: тесты проверяют поведение и с выключенным
  // пикселем (пустой номер), и с включённым — независимо от боевого.
  var src = SRC.replace(/var VK_PIXEL_ID = [^;]*;/, 'var VK_PIXEL_ID = ' + (pixelId || "''") + ';');
  // Скрипт — IIFE на глобальном окне, как в браузере.
  new Function(src)();
}

function scripts() {
  return Array.from(document.head.querySelectorAll('script')).map((s) => s.src);
}

// Вызовы ym, накопленные заглушкой до загрузки tag.js.
function ymCalls() {
  return (window.ym && window.ym.a ? window.ym.a : []).map((a) => Array.from(a));
}

beforeEach(() => { vi.useFakeTimers(); });
afterEach(() => { vi.useRealTimers(); });

test('до первого касания внешних скриптов нет — LCP не трогаем', () => {
  boot();
  expect(scripts()).toEqual([]);
});

test('Метрика грузится по адресу с номером счётчика', () => {
  boot();
  vi.advanceTimersByTime(4000);
  expect(scripts()).toContain('https://mc.yandex.ru/metrika/tag.js?id=113243443');
});

test('init с ssr и ecommerce из кода кабинета, номер — числом', () => {
  boot();
  vi.advanceTimersByTime(4000);
  const init = ymCalls().find((c) => c[1] === 'init');
  expect(init[0]).toBe(113243443);
  expect(init[2]).toMatchObject({
    ssr: true, ecommerce: 'dataLayer', webvisor: true,
    clickmap: true, trackLinks: true, accurateTrackBounce: true,
  });
});

test('событие до загрузки не теряется: досылается после init', () => {
  boot();
  window.track('purchase', { plan: 'song', value: 490 });
  vi.advanceTimersByTime(4000);
  const calls = ymCalls();
  const i = calls.findIndex((c) => c[1] === 'init');
  const goal = calls.findIndex((c) => c[1] === 'reachGoal' && c[2] === 'purchase');
  expect(goal).toBeGreaterThan(i);
  expect(calls[goal][3]).toEqual({ plan: 'song', value: 490 });
  // И ровно один раз — без дубля из очереди.
  expect(calls.filter((c) => c[2] === 'purchase')).toHaveLength(1);
});

test('track() сам запускает загрузку — «Спасибо» не ждёт 4 с', () => {
  boot();
  window.track('purchase', { plan: 'song', value: 490 });
  expect(scripts()).toContain('https://mc.yandex.ru/metrika/tag.js?id=113243443');
});

test('после загрузки событие уходит сразу, один раз', () => {
  boot();
  vi.advanceTimersByTime(4000);
  window.track('plan_song');
  expect(ymCalls().filter((c) => c[2] === 'plan_song')).toHaveLength(1);
});

test('очередь для отладки остаётся', () => {
  boot();
  window.track('plan_host');
  expect(window.trackQueue.map((e) => e.name)).toEqual(['plan_host']);
});

// --- Пиксель VK Рекламы (Top.Mail.Ru): формат из справки top.mail.ru ---

test('пиксель выключен пустым ID — его скрипта нет', () => {
  boot();
  vi.advanceTimersByTime(4000);
  expect(scripts().some((u) => u.includes('mail.ru'))).toBe(false);
  expect(window._tmr).toBeUndefined();
});

test('пиксель с ID грузится отложенно и шлёт pageView', () => {
  boot(3600000);
  expect(scripts().some((u) => u.includes('mail.ru'))).toBe(false);
  vi.advanceTimersByTime(4000);
  expect(scripts()).toContain('https://top-fwz1.mail.ru/js/code.js');
  expect(window._tmr[0]).toMatchObject({ id: 3600000, type: 'pageView' });
});

test('track() шлёт ту же цель и в пиксель, сумма — в value', () => {
  boot(3600000);
  window.track('purchase', { plan: 'song', order_price: 490, currency: 'RUB' });
  const goals = window._tmr.filter((e) => e.type === 'reachGoal');
  expect(goals).toEqual([
    { id: 3600000, type: 'reachGoal', goal: 'purchase', value: 490 },
  ]);
});

test('цель без суммы уходит в пиксель без value', () => {
  boot(3600000);
  vi.advanceTimersByTime(4000);
  window.track('plan_song');
  const goal = window._tmr.find((e) => e.type === 'reachGoal');
  expect(goal).toEqual({ id: 3600000, type: 'reachGoal', goal: 'plan_song' });
});

test('боевой номер пикселя VK — 3798754, числом, как в коде кабинета', () => {
  expect(SRC).toContain('var VK_PIXEL_ID = 3798754;');
});
