/**
 * Cloudflare Worker — обратный прокси к OpenRouter.
 *
 * Зачем: VPS (Timeweb, РФ-IP) не может установить TCP-соединение с
 * openrouter.ai — маршрут к их IP режется ТСПУ-фильтрацией (connect=0.000s,
 * timeout). Worker крутится на инфраструктуре Cloudflare (не РФ) → достаёт
 * OpenRouter свободно. Backend бьёт в этот Worker как в обычный OpenRouter.
 *
 * Что делает: проксирует ЛЮБОЙ путь на https://openrouter.ai/api/v1/<path>,
 * сохраняя метод, тело и заголовки (включая Authorization: Bearer <ключ>).
 * Ключ OpenRouter в Worker НЕ хранится — он приходит от backend в заголовке
 * и просто пробрасывается дальше. Worker секретов не знает.
 *
 * Деплой:
 *   1) Cloudflare dashboard → Workers & Pages → Create Worker → вставить этот код.
 *   2) Имя воркера задаёт поддомен: <name>.<account>.workers.dev
 *   3) Прописать полученный URL в OPENROUTER_BASE_URL backend'а (см. settings.py).
 *
 * Backend зовёт:  POST  https://<name>.<account>.workers.dev/chat/completions
 * Worker шлёт:    POST  https://openrouter.ai/api/v1/chat/completions
 */

const UPSTREAM = "https://openrouter.ai/api/v1";

export default {
  async fetch(request) {
    const url = new URL(request.url);
    // Всё после origin'а воркера дописываем к /api/v1 апстрима.
    // /chat/completions → https://openrouter.ai/api/v1/chat/completions
    const target = UPSTREAM + url.pathname + url.search;

    // Пробрасываем запрос как есть: метод, тело, заголовки (в т.ч. Authorization).
    // Host из исходного запроса (worker-домен) убираем — fetch выставит верный.
    const headers = new Headers(request.headers);
    headers.delete("host");

    const upstreamReq = new Request(target, {
      method: request.method,
      headers,
      body: request.method === "GET" || request.method === "HEAD" ? undefined : request.body,
      redirect: "follow",
    });

    const resp = await fetch(upstreamReq);

    // Отдаём ответ OpenRouter без изменений (статус, тело, заголовки).
    return new Response(resp.body, {
      status: resp.status,
      statusText: resp.statusText,
      headers: resp.headers,
    });
  },
};
