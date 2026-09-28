import { useCallback, useState } from "react";
import * as contestsApi from "@/api/contests";
import type { ToastBlock } from "@/api/contests";
import { ApiError } from "@/api/studio";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";

/** Блок поздравлений: кого зовут и что ведущий говорит перед ним.
 *
 * Подводка — главное на карточке, как и в конкурсах: её произносят вслух.
 * Передача слова выделена отдельно: без неё гость не понимает, что
 * настала его очередь. */

export function ToastBlockView({ programId, invite, initial, initialWarnings }: {
  programId: string;
  invite?: string;
  initial?: ToastBlock | null;
  initialWarnings?: string[];
}) {
  const [block, setBlock] = useState<ToastBlock | null>(initial ?? null);
  const [warnings, setWarnings] = useState<string[]>(initialWarnings ?? []);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const собрать = useCallback(async () => {
    setLoading(true); setError(null);
    try {
      const out = await contestsApi.createToasts(programId, { invite });
      setBlock(out.toasts);
      setWarnings(out.warnings ?? []);
    } catch (e) {
      if (e instanceof ApiError && e.status === 503)
        setError("Модель занята — попробуйте ещё раз через минуту");
      else if (e instanceof ApiError && e.status === 429)
        setError("На сегодня лимит сборок исчерпан");
      else setError("Не удалось собрать поздравления");
    } finally { setLoading(false); }
  }, [programId, invite]);

  if (!block) return (
    <div className="space-y-2">
      <h3 className="font-display text-lg">Поздравления и тосты</h3>
      <p className="text-xs text-muted">
        Кому и когда давать слово, что говорить перед каждым — подводки
        ведущего под этот же вечер
      </p>
      <Button onClick={() => void собрать()} disabled={loading}>
        {loading ? "Пишем подводки…" : "🥂 Собрать поздравления"}
      </Button>
      {error && <p className="text-red-300 text-sm">{error}</p>}
    </div>
  );

  return (
    <div className="space-y-4">
      <div>
        <h3 className="font-display text-lg mb-1">Поздравления и тосты</h3>
        <p className="text-xs text-muted">
          {block.toasts.length} слов · {block.total_minutes} мин всего
        </p>
      </div>

      {warnings.length > 0 && (
        <div className="rounded-card border border-yellow-500/40 bg-yellow-500/10 p-3">
          <div className="text-sm font-semibold mb-1">Согласуйте заранее</div>
          <ul className="text-xs space-y-1">
            {warnings.map((w, i) => <li key={i}>— {w}</li>)}
          </ul>
        </div>
      )}

      <div className="space-y-3">
        {block.toasts.map((t) => (
          <Card key={t.position} className="space-y-2">
            <div className="flex items-baseline justify-between gap-2 flex-wrap">
              <div className="font-semibold text-sm">
                {t.position}. {t.speaker}
              </div>
              <div className="text-xs text-muted shrink-0">
                {t.moment} · {t.minutes} мин
              </div>
            </div>

            <div className="rounded-xl border border-violet/40 bg-violet/10 p-3">
              <div className="text-xs text-muted mb-1">Говорите так:</div>
              <div className="text-[15px] leading-relaxed">{t.announce}</div>
              <div className="text-sm mt-2 font-semibold">{t.handover}</div>
            </div>

            <div className="text-xs text-muted">
              Если растеряется — подскажите тему: {t.theme}
            </div>
            {t.personal_hook && (
              <div className="text-xs text-muted border-t border-white/10 pt-2">
                ✨ Про этих людей: {t.personal_hook}
              </div>
            )}
          </Card>
        ))}
      </div>

      {block.closing && (
        <Card className="space-y-1">
          <div className="text-xs text-muted">Закрываете официальную часть:</div>
          <div className="text-[15px] leading-relaxed">{block.closing}</div>
        </Card>
      )}

      {block.warnings.length > 0 && (
        <div className="text-xs text-muted space-y-1">
          <div className="font-semibold">Что согласовать с заказчиком:</div>
          {block.warnings.map((w, i) => <div key={i}>— {w}</div>)}
        </div>
      )}
    </div>
  );
}
