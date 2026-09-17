/**
 * Базовый путь Studio.
 *
 * Studio живёт не на корне домена, а под /app/ — корень отдан публичному
 * лендингу (платёжная система требует открытый сайт с описанием и тарифами,
 * а сама Studio остаётся за basic-auth). Путь приходит из BASE_URL, который
 * vite подставляет из поля `base` при сборке: в коде адрес /app не зашит.
 */
const BASE = import.meta.env.BASE_URL.replace(/\/$/, "");

/**
 * Приклеивает базовый путь к внутреннему адресу Studio.
 *
 * Args:
 *   path: адрес от корня приложения, начинается со слэша («/song/d1»).
 *
 * Returns:
 *   Адрес с базовым путём («/app/song/d1»).
 */
export function appPath(path: string): string {
  return `${BASE}${path}`;
}

/**
 * Достаёт id черновика песни из адреса страницы (deep-link из истории).
 *
 * Args:
 *   pathname: window.location.pathname.
 *
 * Returns:
 *   Id черновика или null, если адрес не ведёт на песню.
 */
export function songIdFromPath(pathname: string): string | null {
  const m = pathname.match(new RegExp(`^${BASE}/song/([^/]+)$`));
  return m ? m[1] : null;
}
