import { useEffect, useState, useCallback, useRef } from "react";
import { useSongWizard } from "@/state/SongWizardContext";
import * as studioApi from "@/api/studio";
import { Textarea } from "@/components/ui/textarea";
import { Button } from "@/components/ui/button";

export default function LyricsScreen() {
  const { data, setField } = useSongWizard();
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const started = useRef(false);

  const generate = useCallback(async () => {
    setLoading(true); setError(null);
    try {
      const out = await studioApi.createLyrics({
        event: data.event, heroes: data.heroes, guests: data.guests,
        theme: data.theme, genre: data.genre,
      });
      setField("draftId", out.draft_id);
      setField("lyrics", out.lyrics);
    } catch (e) {
      setError(e instanceof studioApi.ApiError && e.status === 503 ? "LLM занят, попробуйте ещё раз" : "Не удалось сгенерировать текст");
    } finally { setLoading(false); }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data.event, data.heroes, data.guests, data.theme, data.genre]);

  // useRef-guard, а не флаги: data.heroes/guests — новые ссылки каждый рендер,
  // а StrictMode монтирует дважды → без гварда 2+ параллельных createLyrics.
  useEffect(() => {
    if (started.current || data.lyrics) return;
    started.current = true;
    void generate();
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data.lyrics]);

  return (
    <div>
      <h2 className="font-display text-xl mb-1">Текст песни</h2>
      <p className="text-muted text-sm mb-4">Проверьте и поправьте — текст можно менять как хотите</p>
      {loading && <p className="text-muted">Пишем текст песни…</p>}
      {error && (
        <div className="space-y-3">
          <p className="text-red-300">{error}</p>
          <Button onClick={() => void generate()}>Повторить</Button>
        </div>
      )}
      {data.lyrics && !loading && (
        <>
          <Textarea className="min-h-[240px] font-sans" value={data.lyrics} onChange={(e) => setField("lyrics", e.target.value)} />
          <Button variant="ghost" className="mt-3" onClick={() => { started.current = false; setField("lyrics", undefined); }}>↻ Перегенерировать</Button>
        </>
      )}
    </div>
  );
}
