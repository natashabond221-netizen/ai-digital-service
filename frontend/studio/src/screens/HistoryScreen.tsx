import { useEffect, useState } from "react";
import * as studioApi from "@/api/studio";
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
        <a key={c.draft_id} href={`/song/${c.draft_id}`}
          className="block rounded-card border border-white/10 bg-card p-3">
          <div className="font-semibold">{c.title || c.event}</div>
          <div className="text-xs text-muted">
            {c.event} · {new Date(c.created_at).toLocaleDateString("ru")}
          </div>
          {c.track_path && (
            <audio controls src={studioApi.mediaUrl(c.track_path)} className="w-full mt-2" />
          )}
        </a>
      ))}
    </div>
  );
}
