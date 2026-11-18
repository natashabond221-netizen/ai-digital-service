/**
 * Cloudflare Worker — обратный прокси к Meta Graph API (публикация в Instagram).
 *
 * Зачем: прод (Timeweb, РФ-IP) до graph.facebook.com, вероятно, не достаёт —
 * Meta заблокирована в РФ, как и Telegram (см. telegram-proxy-worker.js).
 * Worker крутится на инфраструктуре Cloudflare (не РФ).
 *
 * Что делает: проксирует ЛЮБОЙ путь на https://graph.facebook.com/<path>,
 * сохраняя метод, тело и заголовки. Ключ доступа в параметрах запроса
 * пробрасывается как есть — Worker его не хранит и не пишет в лог.
 *
 * Деплой: Workers & Pages → Create Worker → вставить этот код → Deploy.
 * Полученный URL <name>.<account>.workers.dev прописать в META_GRAPH_BASE_URL
 * backend'а (см. settings.py). Откат = убрать переменную из .env.
 */

const UPSTREAM = "https://graph.facebook.com";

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
