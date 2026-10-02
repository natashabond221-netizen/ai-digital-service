import { useState, useCallback } from "react";
import { useSongWizard } from "@/state/SongWizardContext";
import * as studioApi from "@/api/studio";
import { Textarea } from "@/components/ui/textarea";
import { Button } from "@/components/ui/button";

export default function LyricsScreen() {
  const { data, setField } = useSongWizard();
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const generate = useCallback(async () => {
    setLoading(true); setError(null);
    try {
      const out = await studioApi.createLyrics({
        event: data.event, heroes: data.heroes, guests: data.guests,
        theme: data.theme, genre: data.genre,
        mood: data.mood, about: data.about, special: data.special,
        facts: data.facts.map((f) => f.trim()).filter(Boolean),
        vocal_gender: data.vocalGender || null, vocal_timbre: data.vocalTimbre,
        sound: data.sound,
      });
      setField("draftId", out.draft_id);
      setField("lyrics", out.lyrics);
      setField("title", out.title);
    } catch (e) {
      // 403 — пакет истёк: текст сервера говорит, что делать.
      setError(e instanceof studioApi.ApiError && e.status === 503
        ? "LLM занят, попробуйте ещё раз"
        : e instanceof studioApi.ApiError && e.status === 403
          ? e.message : "Не удалось сгенерировать текст");
    } finally { setLoading(false); }
  }, [data]);

  return (
    <div className="space-y-3">
      <h2 className="font-display text-xl mb-1">Текст песни</h2>
      <p className="text-muted text-sm">Вставьте свой текст или сгенерируйте</p>
      <Textarea className="min-h-[240px]" placeholder="Вставьте свои стихи сюда…"
        value={data.lyrics ?? ""} onChange={(e) => setField("lyrics", e.target.value)} />
      <Button onClick={() => void generate()} disabled={loading}>
        {loading ? "Пишем текст…" : "✍️ Написать за меня"}
      </Button>
      {error && <p className="text-red-300">{error}</p>}
    </div>
  );
}
