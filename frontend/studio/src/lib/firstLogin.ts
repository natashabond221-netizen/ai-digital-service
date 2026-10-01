/**
 * Цель «первый вход» для Метрики.
 *
 * Бэкенд перебрасывает из письма на /app/?first_login=<тариф> (ссылка
 * одноразовая — метка приходит один раз на покупку). Это страховка
 * сигнала покупки: на страницу «Спасибо» возвращаются не все, а по ссылке
 * из письма входят все оплатившие.
 *
 * track() приходит из analytics.js лендинга (подключён в index.html).
 */
const PARAM = "first_login";

type Track = (name: string, params?: Record<string, unknown>) => void;

/**
 * Шлёт цель first_login, если в адресе есть метка, и стирает метку.
 *
 * Метка стирается всегда — даже если счётчик не загрузился: иначе
 * обновление страницы посчитало бы вход второй раз.
 */
export function reportFirstLogin(): void {
  const url = new URL(window.location.href);
  if (!url.searchParams.has(PARAM)) return;

  const plan = url.searchParams.get(PARAM) ?? "";
  url.searchParams.delete(PARAM);
  window.history.replaceState(window.history.state, "",
    url.pathname + url.search + url.hash);

  const track = (window as unknown as { track?: Track }).track;
  if (typeof track === "function") track("first_login", { plan });
}
