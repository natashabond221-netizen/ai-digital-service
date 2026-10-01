// Тесты лендинга живут вне frontend/landing: тот каталог копируется на
// сервер целиком. vitest берём из Studio, туда же — его кэш.
// Запуск из frontend/studio: npx vitest run --config ../../tests/landing/vitest.config.mjs
export default {
  root: import.meta.dirname,
  cacheDir: '../../frontend/studio/node_modules/.vite-landing',
  test: { environment: 'jsdom', globals: true },
};
