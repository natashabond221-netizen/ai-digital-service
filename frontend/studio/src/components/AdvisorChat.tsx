import { useCallback, useRef, useState } from "react";
import * as contestsApi from "@/api/contests";
import type { ChatMessage } from "@/api/contests";
import { ApiError } from "@/api/studio";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";

/** Чат-помощник ведущего: совет в моменте.
 *
 * Открывается и до сборки программы (общие вопросы ремесла), и рядом с
 * готовой — тогда помощник видит бриф и конкурсы и правит конкретный
 * номер. Переписка живёт только в этой вкладке: разговор нужен на время
 * подготовки к вечеру, а на сервере он был бы ещё одним носителем
 * персональных данных гостей. */

const ПОДСКАЗКИ_С_ПРОГРАММОЙ = [
  "Придумай три выдумки для конкурса-угадайки",
  "Замени третий конкурс — гости устали",
  "Как перейти от второго конкурса к тостам",
];

const ПОДСКАЗКИ_БЕЗ = [
  "Никто не идёт участвовать — что делать",
  "Как объявить конкурс, чтобы поняли с первого раза",
  "Гость пьяный лезет к микрофону",
];

export function AdvisorChat({ programId, invite }: {
  programId?: string; invite?: string;
}) {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [text, setText] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const низ = useRef<HTMLDivElement>(null);

  const спросить = useCallback(async (вопрос: string) => {
    const чистый = вопрос.trim();
    if (!чистый || loading) return;
    const свежие: ChatMessage[] = [...messages, { role: "user", content: чистый }];
    setMessages(свежие);
    setText("");
    setLoading(true);
    setError(null);
    try {
      const ответ = await contestsApi.askAdvisor(свежие, { programId, invite });
      setMessages([...свежие, { role: "assistant", content: ответ }]);
      // Прокрутка после ответа: ведущий читает с телефона, и новый текст
      // должен оказаться перед глазами сам.
      setTimeout(() => низ.current?.scrollIntoView({ behavior: "smooth" }), 50);
    } catch (e) {
      if (e instanceof ApiError && e.status === 503)
        setError("Модель занята — спросите ещё раз через минуту");
      else if (e instanceof ApiError && e.status === 401)
        setError("Нужен доступ: войдите по ссылке из письма");
      else setError("Не удалось получить ответ");
    } finally { setLoading(false); }
  }, [messages, loading, programId, invite]);

  const подсказки = programId ? ПОДСКАЗКИ_С_ПРОГРАММОЙ : ПОДСКАЗКИ_БЕЗ;

  return (
    <div className="space-y-3">
      <div>
        <h3 className="font-display text-lg mb-1">Спросить помощника</h3>
        <p className="text-xs text-muted">
          {programId
            ? "Он видит вашу программу и факты о гостях — можно просить править конкретный конкурс"
            : "Ответит на вопросы о ведении: как объявить, кого звать, что делать, если не идут"}
        </p>
      </div>

      {messages.length === 0 && (
        <div className="grid gap-1.5">
          {подсказки.map((п) => (
            <button key={п} onClick={() => void спросить(п)}
              className="text-left text-xs rounded-xl border border-white/10 bg-card px-3 py-2 text-muted hover:border-violet transition">
              {п}
            </button>
          ))}
        </div>
      )}

      {messages.length > 0 && (
        <div className="space-y-2 max-h-[420px] overflow-y-auto">
          {messages.map((m, i) => (
            <div key={i}
              className={m.role === "user"
                ? "rounded-xl bg-violet/15 border border-violet/30 px-3 py-2 text-sm ml-6"
                : "rounded-xl bg-card border border-white/10 px-3 py-2 text-sm whitespace-pre-wrap"}>
              {m.content}
            </div>
          ))}
          <div ref={низ} />
        </div>
      )}

      <div className="flex gap-2 items-end">
        <Textarea className="min-h-[44px] flex-1" value={text}
          aria-label="Вопрос помощнику"
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            // Enter отправляет, Shift+Enter — перенос строки: так привычнее
            // в чате, а длинный вопрос всё равно можно набрать в несколько строк.
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              void спросить(text);
            }
          }}
          placeholder="Спросите о чём угодно по ведению вечера" />
        <Button onClick={() => void спросить(text)} disabled={loading || !text.trim()}>
          {loading ? "…" : "Спросить"}
        </Button>
      </div>
      {error && <p className="text-red-300 text-sm">{error}</p>}
    </div>
  );
}
