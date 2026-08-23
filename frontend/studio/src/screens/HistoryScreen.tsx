import { useEffect, useState } from "react";
import * as studioApi from "@/api/studio";
import { Button } from "@/components/ui/button";
import { getHistory } from "@/lib/history";

export default function HistoryScreen() {
  const [cards, setCards] = useState<studioApi.SongCard[] | null>(null);
  useEffect(() => {
    void studioApi.listSongs(getHistory()).then(setCards).catch(() => setCards([]));
  }, []);
  if (cards === null) return <p className="text-muted text-center py-8">Загрузка…</p>;
  if (!cards.length) return <p className="text-muted text-center py-8">Пока нет песен</p>;
  return (
    <div className="space-y-3">
      <h2 className="font-display text-xl">🎵 Мои песни</h2>
      {cards.map((c) => (
        <div key={c.draft_id}
          className="rounded-card border border-white/10 bg-card p-3">
          <a href={`/song/${c.draft_id}`} className="block">
            <div className="font-semibold">{c.title || c.event}</div>
            <div className="text-xs text-muted">
              {c.event} · {new Date(c.created_at).toLocaleDateString("ru")}
            </div>
          </a>
          {c.track_path && (
            <audio controls src={studioApi.mediaUrl(c.track_path)} className="w-full mt-2" />
          )}
          {/* Клип прямо из карточки: иначе к готовой песне надо идти через
              экран генерации, а при тестах клип гоняется по многу раз на
              одной и той же песне — платить за новую каждый раз незачем. */}
          {c.track_path && (
            <a href={`/song/${c.draft_id}?clip=1`} className="block mt-2">
              <Button className="w-full">🎬 Сделать клип</Button>
            </a>
          )}
        </div>
      ))}
    </div>
  );
}
