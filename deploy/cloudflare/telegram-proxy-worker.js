/**
 * Cloudflare Worker — обратный прокси к Telegram Bot API.
 *
 * Зачем: VPS (Timeweb, РФ-IP) не может установить соединение с
 * api.telegram.org — маршрут режется ТСПУ (connect=0.000s, timeout). Worker
 * крутится на инфраструктуре Cloudflare (не РФ) → достаёт Telegram свободно.
 *
 * Что делает: проксирует ЛЮБОЙ путь на https://api.telegram.org/<path>,
 * сохраняя метод, тело и заголовки. Токен бота в URL пути
 * (/bot<TOKEN>/sendMessage) пробрасывается как есть — Worker его не хранит.
 *
 * Деплой: Workers & Pages → Create Worker → вставить этот код → Deploy.
 * Полученный URL <name>.<account>.workers.dev прописать в TELEGRAM_BASE_URL
 * backend'а (см. settings.py). Backend зовёт:
 *   POST https://<name>.<account>.workers.dev/bot<TOKEN>/sendMessage
 * Worker шлёт:
 *   POST https://api.telegram.org/bot<TOKEN>/sendMessage
 */

const UPSTREAM = "https://api.telegram.org";

export default {
  async fetch(request) {
    const url = new URL(request.url);
    const target = UPSTREAM + url.pathname + url.search;

    const headers = new Headers(request.headers);
    headers.delete("host");

    const upstreamReq = new Request(target, {
      method: request.method,
      headers,
      body: request.method === "GET" || request.method === "HEAD" ? undefined : request.body,
      redirect: "follow",
    });

    const resp = await fetch(upstreamReq);

    return new Response(resp.body, {
      status: resp.status,
      statusText: resp.statusText,
      headers: resp.headers,
    });
  },
};
