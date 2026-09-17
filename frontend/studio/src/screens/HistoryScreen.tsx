import { useEffect, useState } from "react";
import * as studioApi from "@/api/studio";
import { CoverMaker } from "@/components/CoverMaker";
import { Button } from "@/components/ui/button";
import { getHistory } from "@/lib/history";
import { appPath } from "@/lib/basePath";

type Tab = "songs" | "clips";

export default function HistoryScreen() {
  const [tab, setTab] = useState<Tab>("songs");
  const [cards, setCards] = useState<studioApi.SongCard[] | null>(null);
  const [clips, setClips] = useState<studioApi.ClipCard[] | null>(null);

  useEffect(() => {
    void studioApi.listSongs(getHistory()).then(setCards).catch(() => setCards([]));
  }, []);
  // Клипы тянем при первом открытии вкладки, а не сразу: у большинства
  // песен клипа нет, и лишний запрос на каждый вход в историю не нужен.
  useEffect(() => {
    if (tab !== "clips" || clips !== null) return;
    void studioApi.listClips(getHistory()).then(setClips).catch(() => setClips([]));
  }, [tab, clips]);

  const tabs = (
    <div className="flex gap-2 mb-3">
      {(["songs", "clips"] as Tab[]).map((t) => (
        <Button key={t} variant={tab === t ? "default" : "ghost"}
          onClick={() => setTab(t)}>
          {t === "songs" ? "🎵 Песни" : "🎬 Клипы"}
        </Button>
      ))}
    </div>
  );

  if (tab === "clips") {
    return (
      <div className="space-y-3">
        {tabs}
        {clips === null && <p className="text-muted text-center py-8">Загрузка…</p>}
        {clips !== null && !clips.length && (
          <p className="text-muted text-center py-8">
            Клипов пока нет — сделайте клип к готовой песне
          </p>
        )}
        {clips?.map((c) => {
          const song = cards?.find((s) => s.draft_id === c.draft_id);
          return (
            <div key={c.job_id}
              className="rounded-card border border-white/10 bg-card p-3">
              <div className="font-semibold">{song?.title || "Клип"}</div>
              <div className="text-xs text-muted">
                {c.finished_at
                  ? new Date(c.finished_at).toLocaleDateString("ru")
                  : ""}
              </div>
              <video controls src={c.url} className="w-full mt-2 rounded-card"
                preload="none" />
              {/* download не ставим: файл на другом домене (api.*), и
                  атрибут молча превращается в обычный переход. Пусть
                  открывается в плеере — оттуда сохраняется штатно. */}
              <a href={c.url} target="_blank" rel="noreferrer"
                className="block mt-2">
                <Button variant="ghost" className="w-full">⬇ Открыть клип</Button>
              </a>
            </div>
          );
        })}
        <p className="text-xs text-muted">
          Ссылка на клип живёт 3 дня, потом обновляется здесь же.
        </p>
      </div>
    );
  }

  return (
    <div className="space-y-3">
      {tabs}
      {cards === null && <p className="text-muted text-center py-8">Загрузка…</p>}
      {cards !== null && !cards.length && (
        <p className="text-muted text-center py-8">Пока нет песен</p>
      )}
      {cards?.map((c) => (
        <div key={c.draft_id}
          className="rounded-card border border-white/10 bg-card p-3">
          <a href={appPath(`/song/${c.draft_id}`)} className="block">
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
            <a href={appPath(`/song/${c.draft_id}?clip=1`)} className="block mt-2">
              <Button className="w-full">🎬 Сделать клип</Button>
            </a>
          )}
          {/* Обложка — последний шаг перед выкладкой на площадки, поэтому
              живёт рядом с готовым треком, а не на экране мастера. */}
          {c.track_path && (
            <CoverMaker draftId={c.draft_id} songTitle={c.title} />
          )}
        </div>
      ))}
    </div>
  );
}
