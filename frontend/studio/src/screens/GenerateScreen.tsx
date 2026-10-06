import { useEffect, useState, useRef } from "react";
import { useSongWizard } from "@/state/SongWizardContext";
import * as studioApi from "@/api/studio";
import type { SseEvent } from "@/api/studio";
import { rememberSong } from "@/lib/history";
import { Button } from "@/components/ui/button";
import ClipScreen from "./ClipScreen";
import { appPath } from "@/lib/basePath";

const STAGE_LABEL: Record<string, string> = {
  queued: "В очереди…", tagging: "Расставляем акценты…",
  suno: "Генерируем трек…", download: "Скачиваем аудио…",
};
const STAGE_ORDER = ["queued", "tagging", "suno", "download"];

export default function GenerateScreen() {
  const { data, setField, reset, clipPeople } = useSongWizard();
  const [stage, setStage] = useState("queued");
  const [failed, setFailed] = useState(false);
  // Отказ сервера ДО запуска (403 — пакет истёк, 429 — песни кончились):
  // без него экран вечно показывал «В очереди…».
  const [refused, setRefused] = useState<string | null>(null);
  const [trackPath, setTrackPath] = useState<string | null>(null);
  const [trackPath2, setTrackPath2] = useState<string | null>(null);
  // ?clip=1 — вход прямо из «Мои песни»: открыть форму клипа сразу, минуя
  // экран с плеером. Иначе к готовой песне приходится кликать дважды.
  const [showClip, setShowClip] = useState(
    () => new URLSearchParams(window.location.search).get("clip") === "1");
  // Бесплатная песня слышна с меткой; скачать без неё — через оплату.
  // Почта у бесплатного появляется позже — перед оплатой (решение 06.10).
  const [tariff, setTariff] = useState("");
  const [email, setEmail] = useState("");
  const [typed, setTyped] = useState("");
  const [mailNote, setMailNote] = useState<string | null>(null);
  useEffect(() => {
    void studioApi.getMe().then((me) => { setTariff(me.tariff); setEmail(me.email); });
  }, []);
  const free = tariff === "free";

  async function saveEmail() {
    setMailNote(null);
    try {
      const status = await studioApi.attachEmail(typed.trim());
      if (status === "sent_link") {
        // Почта уже чья-то: вход только по письму, песня переехала туда.
        setMailNote("Эта почта уже у нас. Мы отправили на неё ссылку — "
          + "откройте её, песня будет в том кабинете.");
        return;
      }
      setEmail(typed.trim().toLowerCase());
    } catch (e) {
      setMailNote(e instanceof studioApi.ApiError ? e.message : "Не удалось сохранить почту");
    }
  }
  const started = useRef(false);
  const closeRef = useRef<null | (() => void)>(null);

  useEffect(() => {
    if (started.current) return;
    // draftId есть → LLM-текст готов; нет, но lyrics есть → свой текст без draft.
    if (!data.draftId && !data.lyrics) return;
    started.current = true;
    void (async () => {
      try {
        let draftId = data.draftId;
        if (!draftId) {
          // свой текст без клика «Написать за меня» — создаём draft без LLM.
          const out = await studioApi.createLyrics({
            event: data.event, heroes: data.heroes, guests: data.guests,
            theme: data.theme, genre: data.genre,
            mood: data.mood, about: data.about, special: data.special,
            vocal_gender: data.vocalGender || null, vocal_timbre: data.vocalTimbre,
            sound: data.sound,
            own_lyrics: true, lyrics: data.lyrics,
          });
          draftId = out.draft_id;
          setField("draftId", draftId);
          setField("title", out.title);
        }
        await studioApi.generateTrack(draftId, data.lyrics);
        closeRef.current = studioApi.streamEvents(draftId, async (e: SseEvent) => {
          setStage(e.stage);
          if (e.status === "done") {
            const d = await studioApi.getDraft(draftId);
            setTrackPath(d.track_path);
            setTrackPath2(d.track_path_2 ?? null);
            if (d.title) setField("title", d.title);   // актуальное имя из draft (в т.ч. deep-link)
            rememberSong(draftId);                      // ID в историю браузера
            closeRef.current?.();
          } else if (e.status === "failed") { setFailed(true); closeRef.current?.(); }
        });
      } catch (e) {
        setRefused(e instanceof studioApi.ApiError ? e.message : "Не удалось запустить генерацию");
      }
    })();
    return () => closeRef.current?.();
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data.draftId, data.lyrics]);

  if (refused) return (
    <div className="text-center space-y-3">
      <p className="text-red-300">{refused}</p>
    </div>
  );

  if (failed) return (
    <div className="text-center space-y-3">
      <p className="text-red-300">Не получилось сгенерировать трек</p>
      <Button onClick={() => { started.current = false; setFailed(false); setStage("queued"); }}>Повторить</Button>
    </div>
  );

  if (trackPath && showClip && data.draftId) return (
    <div className="space-y-4">
      <Button variant="ghost" onClick={() => setShowClip(false)}>← К песне</Button>
      <ClipScreen draftId={data.draftId} event={data.event}
                  people={clipPeople()} />
    </div>
  );

  const id = data.draftId;
  if (trackPath && id) return (
    <div className="space-y-4">
      <h2 className="font-display text-xl">{data.title || "Ваша песня готова"} 🎉</h2>
      {trackPath2 && <p className="text-sm text-muted">Мы сделали два варианта — выберите любимый</p>}
      {free && (
        <p className="text-sm text-muted">
          Это бесплатная версия: поверх песни звучит голосовая метка
          «Studio Digital». Без метки — после оплаты.
        </p>
      )}
      <div className="space-y-2">
        <p className="text-sm text-muted">Вариант 1</p>
        <audio controls src={studioApi.audioUrl(id, 1)} className="w-full" />
        {!free && <a href={studioApi.audioUrl(id, 1, true)} download><Button variant="ghost" className="w-full">⬇ Скачать вариант 1</Button></a>}
      </div>
      {trackPath2 && (
        <div className="space-y-2">
          <p className="text-sm text-muted">Вариант 2</p>
          <audio controls src={studioApi.audioUrl(id, 2)} className="w-full" />
          {!free && <a href={studioApi.audioUrl(id, 2, true)} download><Button variant="ghost" className="w-full">⬇ Скачать вариант 2</Button></a>}
        </div>
      )}
      {free && !email ? (
        <div className="space-y-2">
          <input type="email" value={typed} onChange={(e) => setTyped(e.target.value)}
                 placeholder="Ваша почта — для оплаты и чтобы не потерять песню"
                 className="w-full rounded-md bg-white/5 border border-white/10 px-3 py-2" />
          <Button className="w-full" onClick={() => void saveEmail()}>⬇ Скачать без метки</Button>
          {mailNote && <p className="text-xs text-muted text-center">{mailNote}</p>}
        </div>
      ) : free ? (
        <div className="space-y-2">
          <a href={studioApi.PAY_SONG_URL} target="_blank" rel="noopener"
             data-track="free_unlock">
            <Button className="w-full">Оплатить и скачать без метки</Button>
          </a>
          <p className="text-xs text-muted text-center">
            При оплате укажите почту {email}. После оплаты обновите эту
            страницу — песня станет чистой, и откроется ещё одна.
          </p>
        </div>
      ) : (
        <Button onClick={() => setShowClip(true)} className="w-full">🎬 Сделать клип</Button>
      )}
      <Button variant="ghost" onClick={() => { reset(); history.replaceState(null, "", appPath("/")); }} className="w-full">➕ Новая песня</Button>
    </div>
  );

  const pct = Math.round(((STAGE_ORDER.indexOf(stage) + 1) / STAGE_ORDER.length) * 100);
  return (
    <div className="text-center py-8 space-y-4">
      <p className="font-display text-lg">{STAGE_LABEL[stage] ?? "Создаём песню…"}</p>
      <div className="h-2 rounded-full bg-white/10 overflow-hidden">
        <div className="h-full bg-violet transition-all duration-700 animate-pulse" style={{ width: `${pct}%` }} />
      </div>
      <p className="text-muted text-sm">Обычно 1–3 минуты. Можно закрыть — вернётесь по ссылке.</p>
    </div>
  );
}
