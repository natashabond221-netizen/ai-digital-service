import { useEffect, useState, useRef } from "react";
import { useSongWizard } from "@/state/SongWizardContext";
import * as studioApi from "@/api/studio";
import type { SseEvent } from "@/api/studio";
import { Button } from "@/components/ui/button";

const STAGE_LABEL: Record<string, string> = {
  queued: "В очереди…", tagging: "Расставляем акценты…",
  suno: "Генерируем трек…", download: "Скачиваем аудио…",
};

export default function GenerateScreen() {
  const { data } = useSongWizard();
  const [stage, setStage] = useState("queued");
  const [failed, setFailed] = useState(false);
  const [trackPath, setTrackPath] = useState<string | null>(null);
  const started = useRef(false);
  const closeRef = useRef<null | (() => void)>(null);

  useEffect(() => {
    if (started.current || !data.draftId) return;
    started.current = true;
    void (async () => {
      await studioApi.generateTrack(data.draftId!, data.lyrics);
      closeRef.current = studioApi.streamEvents(data.draftId!, async (e: SseEvent) => {
        setStage(e.stage);
        if (e.status === "done") { const d = await studioApi.getDraft(data.draftId!); setTrackPath(d.track_path); closeRef.current?.(); }
        else if (e.status === "failed") { setFailed(true); closeRef.current?.(); }
      });
    })();
    // cleanup: иначе EventSource течёт и setState летит на размонтированном компоненте
    return () => closeRef.current?.();
  }, [data.draftId, data.lyrics]);

  if (failed) return (
    <div className="text-center space-y-3">
      <p className="text-red-300">Не получилось сгенерировать трек</p>
      <Button onClick={() => { started.current = false; setFailed(false); setStage("queued"); }}>Повторить</Button>
    </div>
  );

  if (trackPath) return (
    <div className="space-y-4">
      <h2 className="font-display text-xl">Ваша песня готова 🎉</h2>
      <audio controls src={studioApi.mediaUrl(trackPath)} className="w-full" />
      <div className="flex flex-col sm:flex-row gap-2">
        <a href={studioApi.mediaUrl(trackPath)} download><Button variant="ghost" className="w-full">⬇ Скачать mp3</Button></a>
        <Button disabled className="opacity-60">🎬 Записать клип (скоро)</Button>
      </div>
      <a href={`/song/${data.draftId}`} className="block text-center text-violet-2 underline underline-offset-4">🎵 Ваша песня готова — вернуться по ссылке</a>
    </div>
  );

  return (
    <div className="text-center py-8">
      <p className="font-display text-lg mb-2">{STAGE_LABEL[stage] ?? "Создаём песню…"}</p>
      <p className="text-muted text-sm">Обычно 1–3 минуты. Можно закрыть — вернётесь по ссылке.</p>
    </div>
  );
}
