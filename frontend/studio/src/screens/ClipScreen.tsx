import { useState, useRef, useEffect } from "react";
import * as studioApi from "@/api/studio";
import type { ClipSseEvent } from "@/api/studio";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

const STAGE_LABEL: Record<string, string> = {
  queued: "В очереди…", storyboard: "Раскладываем песню на сцены…",
  frames: "Собираем героя и гостей в кадрах…", video: "Оживляем сцены…",
  assembly: "Собираем клип…", delivery: "Отправляем ссылку…",
};
const STAGE_ORDER = ["queued", "storyboard", "frames", "video", "assembly", "delivery"];

// Столько же, сколько гостей (CLIP_MAX_PLACES на бэке): сцен в клипе 6-8,
// при трёх местах каждое попадёт в кадр дважды.
const MAX_PLACES = 3;

/**
 * Экран клипа: форма запуска, прогресс по SSE, ссылка на готовый файл.
 *
 * Живёт под готовой песней — клип строится из её текста и трека.
 *
 * Лица людей форма больше не спрашивает: их фото загружены ещё в карточках
 * мастера песни и лежат на сервере с подписью. Сюда они приходят готовым
 * списком `people`, а форма добавляет к ним только совместное фото и места.
 */
export default function ClipScreen(
  { draftId, event = "", people = [] }: {
    draftId: string; event?: string;
    /** Люди, отмеченные «в клип» в карточках мастера песни. */
    people?: studioApi.ClipPerson[];
  },
) {
  // Песня «Что у тебя на душе» героев не имеет вовсе — мастер песни для неё
  // пропускает экраны героев и гостей, взять фото людей неоткуда. Клип к ней
  // строится из мест: видов, стоянок, дорог. Режим определяется поводом, как
  // и на бэкенде (`_needs_hero`), — второй источник правды нам не нужен.
  const freeform = event.includes("💜") || event.includes("на душе");
  const hasHero = people.some((p) => p.role === "hero");
  const [together, setTogether] = useState<File | null>(null);
  // Места — как гости: пустой слот допустим, отсеивается при отправке.
  const [places, setPlaces] = useState<(File | null)[]>([]);
  const [consent, setConsent] = useState(false);
  const [contact, setContact] = useState("");
  const [jobId, setJobId] = useState<string | null>(null);
  const [tgLink, setTgLink] = useState<string | null>(null);
  const [stage, setStage] = useState("queued");
  const [done, setDone] = useState<number | null>(null);
  const [total, setTotal] = useState<number | null>(null);
  const [url, setUrl] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Личная квота клипов исчерпана (или в тарифе клипа нет вовсе — песня
  // за 490). Сырой текст сервера «0 из 0 … обновится в следующем периоде»
  // покупателю песни врёт, поэтому свой текст и ссылка на покупку.
  const [outOfClips, setOutOfClips] = useState(false);
  const closeRef = useRef<null | (() => void)>(null);

  useEffect(() => () => closeRef.current?.(), []);

  /** Фото, выбранные прямо здесь: совместное и места. */
  function collectPhotos(): studioApi.ClipPhotoUpload[] {
    const out: studioApi.ClipPhotoUpload[] = [];
    if (together) out.push({ file: together, role: "together", ord: 0 });
    // ord считается по ФАКТИЧЕСКИ выбранным фото: если слот добавлен, но
    // файл не выбран, нумерация не должна разрываться — раскадровка
    // ссылается на места по порядковому номеру.
    places.filter((p): p is File => p !== null)
      .forEach((file, i) => out.push({ file, role: "place", ord: i }));
    return out;
  }

  /** Люди из карточек: путь с подписью вместо файла. */
  function collectPaths(): studioApi.ClipPhotoPath[] {
    return people.map((p) => ({
      photo_path: p.photo_path, photo_sig: p.photo_sig,
      role: p.role, ord: p.ord, card_id: p.card_id,
    }));
  }

  async function start() {
    setError(null);
    setOutOfClips(false);
    try {
      const { job_id, tg_deeplink } = await studioApi.startClip(draftId, {
        photos: collectPhotos(), photoPaths: collectPaths(), contact,
        contactKind: contact.includes("@") && !contact.startsWith("@")
          ? "email" : "telegram",
      });
      setJobId(job_id);
      setTgLink(tg_deeplink ?? null);
      closeRef.current = studioApi.streamClipEvents(job_id, async (e: ClipSseEvent) => {
        setStage(e.stage);
        setDone(e.scenes_done);
        setTotal(e.scenes_total);
        if (e.status === "done") {
          const st = await studioApi.getClip(job_id);
          setUrl(st.url ?? null);
          closeRef.current?.();
        } else if (e.status === "failed") { setFailed(true); closeRef.current?.(); }
      });
    } catch (err) {
      if (err instanceof studioApi.ApiError && err.status === 429
          && err.message.includes("закончились")) {
        setOutOfClips(true);
        return;
      }
      setError(err instanceof studioApi.ApiError ? err.message : "Не удалось запустить сборку");
    }
  }

  function retry() {
    closeRef.current?.();
    setJobId(null); setTgLink(null); setFailed(false); setStage("queued");
    setDone(null); setTotal(null); setUrl(null);
  }

  if (url) return (
    <div className="space-y-4 text-center">
      <h2 className="font-display text-xl">Клип готов 🎬</h2>
      <video controls src={url} className="w-full rounded-xl" />
      <a href={url} download><Button className="w-full">⬇ Скачать клип</Button></a>
      <p className="text-muted text-sm">Ссылка живёт 3 дня.</p>
    </div>
  );

  if (failed) return (
    <div className="text-center space-y-3">
      <p className="text-red-300">Не получилось собрать клип</p>
      <Button onClick={retry}>Повторить</Button>
    </div>
  );

  if (jobId) {
    const pct = Math.round(((STAGE_ORDER.indexOf(stage) + 1) / STAGE_ORDER.length) * 100);
    return (
      <div className="text-center py-8 space-y-4">
        <p className="font-display text-lg">{STAGE_LABEL[stage] ?? "Собираем клип…"}</p>
        <div className="h-2 rounded-full bg-white/10 overflow-hidden">
          <div className="h-full bg-violet transition-all duration-700 animate-pulse"
               style={{ width: `${pct}%` }} />
        </div>
        {total ? <p className="text-muted text-sm">Сцена {done ?? 0} из {total}</p> : null}
        <p className="text-muted text-sm">
          Клип дольше песни — 10–20 минут. Можно закрыть, ссылка придёт на контакт.
        </p>
        {/* Deep link — единственный способ узнать chat_id: по @username
            Telegram писать не даёт. Кнопка стоит на экране ожидания, пока
            человек всё равно ждёт: нажмёт — получит клип прямо в чат. */}
        {tgLink && (
          <a href={tgLink} target="_blank" rel="noreferrer" className="block">
            <Button className="w-full">✈️ Получить клип в Telegram</Button>
          </a>
        )}
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <h2 className="font-display text-xl">Сделать клип по песне</h2>
      <p className="text-muted text-sm">
        Лицами клипа станут те, кого вы отметили «в клип» в карточках песни.
        Здесь можно добавить совместное фото и места. Все фото удаляются
        сразу после сборки.
      </p>

      {people.length > 0 ? (
        <div className="rounded-card border border-white/10 bg-card p-3 space-y-1">
          <span className="text-sm">В клипе</span>
          <ul className="text-muted text-sm">
            {people.map((p) => (
              <li key={p.card_id}>
                {p.role === "hero" ? "🎉 " : "• "}{p.name || "без имени"}
              </li>
            ))}
          </ul>
        </div>
      ) : (
        <p className="text-muted text-sm">
          Ни одного лица не отмечено. Вернитесь к карточкам героя и гостей:
          загрузите фото и поставьте галочку «в клип».
        </p>
      )}

      <div className="space-y-1">
        <span className="text-sm">Совместное фото (необязательно)</span>
        <Input type="file" accept="image/*"
               aria-label="Совместное фото"
               onChange={(e) => setTogether(e.target.files?.[0] ?? null)} />
        <p className="text-muted text-xs">
          Групповое фото компании попадёт в клип целиком — так, как снято:
          лица не пересобираются и потому держатся лучше, чем когда всех
          собирают по одному. Есть общий кадр — загрузите его сюда.
        </p>
      </div>

      {places.map((_, i) => (
        <div className="space-y-1" key={`place-${i}`}>
          <span className="text-sm">Фото места {i + 1}</span>
          <div className="flex gap-2 items-center">
            <Input type="file" accept="image/*"
                   aria-label={`Фото места ${i + 1}`}
                   onChange={(e) => setPlaces(
                     places.map((x, j) => j === i ? (e.target.files?.[0] ?? null) : x))} />
            <Button type="button" aria-label={`Убрать место ${i + 1}`}
                    onClick={() => setPlaces(places.filter((_, j) => j !== i))}>
              ✕
            </Button>
          </div>
        </div>
      ))}

      {places.length < MAX_PLACES && (
        <Button type="button" className="w-full"
                onClick={() => setPlaces([...places, null])}>
          + Добавить место
        </Button>
      )}
      <p className="text-muted text-xs">
        Место — фото без людей: вид, стоянка, дорога. Попадёт в клип как
        обстановка сцены; человека можно снять на его фоне.
      </p>

      <div className="space-y-1">
        <span className="text-sm">Куда прислать ссылку</span>
        <Input value={contact} aria-label="Куда прислать ссылку"
               placeholder="@telegram или почта"
               onChange={(e) => setContact(e.target.value)} />
      </div>

      <label className="flex gap-2 items-start text-sm">
        <input type="checkbox" checked={consent} className="mt-1"
               aria-label="Подтверждаю право на фото"
               onChange={(e) => setConsent(e.target.checked)} />
        <span className="text-muted">
          Подтверждаю, что имею право использовать эти фото
        </span>
      </label>

      {error && <p className="text-red-300 text-sm">{error}</p>}
      {outOfClips && (
        <p className="text-sm">
          В вашем тарифе клипов не осталось.{" "}
          <a href="/#pricing" className="underline">Купить клип</a>
        </p>
      )}

      <Button className="w-full" onClick={start}
              disabled={(freeform
                          ? collectPhotos().length === 0 && people.length === 0
                          : !hasHero)
                        || !consent || !contact.trim()}>
        🎬 Сделать клип
      </Button>
    </div>
  );
}
