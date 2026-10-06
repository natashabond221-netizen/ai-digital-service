/** Фото человека в карточке: путь на сервере и подпись владения.
 *
 * Подпись — единственное доказательство, что снимок наш: черновика песни
 * в момент загрузки ещё нет, привязать файл к владельцу нечем. Без неё
 * клип фото не примет. */
export interface PhotoRef { photo_path: string; photo_sig: string; }

/** Общее у карточек героя и гостя: свой id, фото и участие в клипе.
 *
 * `card_id` заводится при создании карточки (crypto.randomUUID) и больше
 * не меняется: он и связывает снимок с человеком, когда карточку из
 * середины списка удаляют, а порядковые номера съезжают. */
export interface PhotoCard {
  card_id?: string;
  photo_path?: string | null;
  photo_sig?: string | null;
  in_clip?: boolean;
}
export interface Hero extends PhotoCard { name: string; surname?: string; bio?: string; traits?: string; habits?: string; phrase?: string; }
export interface Guest extends PhotoCard { name: string; role?: string; wish?: string; audio_path?: string | null; transcript?: string | null; }
/** Ручки «Звучание». «normal»/«none» — как раньше, тегов не добавляет. */
export type Level = "soft" | "normal" | "strong";
export type Instrument = "guitar" | "piano" | "strings" | "accordion" | "sax" | "brass";
export interface Sound {
  tempo: "slow" | "normal" | "fast"; bass: Level; energy: Level;
  festive: "none" | "some" | "full"; instruments: Instrument[];
}
export interface LyricsPayload {
  event: string; heroes: Hero[]; guests: Guest[];
  theme: string; theme_audio_path?: string | null; genre: string;
  mood?: string; about?: string; special?: string; facts?: string[];
  vocal_gender?: "m" | "f" | "mixed" | null;
  vocal_timbre?: "normal" | "deep" | "raspy" | "smooth";
  own_lyrics?: boolean; lyrics?: string;
  sound?: Sound;
}
export interface Draft {
  draft_id: string; event: string; genre: string; theme: string | null;
  theme_audio_path?: string | null; heroes: Hero[]; guests: Guest[];
  title?: string | null;
  lyrics: string | null; track_path: string | null;
  track_path_2?: string | null; status: string;
}
export interface SseEvent { stage: string; status: string; }

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) { super(message); this.status = status; }
}

async function post<T>(url: string, body: unknown): Promise<T> {
  const r = await fetch(url, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!r.ok) {
    const detail = await r.json().catch(() => ({}));
    throw new ApiError(r.status, (detail as { detail?: string }).detail ?? `HTTP ${r.status}`);
  }
  return r.json() as Promise<T>;
}

export function createLyrics(payload: LyricsPayload) {
  return post<{ draft_id: string; lyrics: string; title: string }>("/studio/song/lyrics", payload);
}

export function generateTrack(draftId: string, lyrics?: string) {
  return post<{ job_id: string }>(`/studio/song/${draftId}/generate`, { lyrics });
}

export async function getDraft(draftId: string): Promise<Draft> {
  const r = await fetch(`/studio/song/${draftId}`);
  if (!r.ok) throw new ApiError(r.status, `HTTP ${r.status}`);
  return r.json() as Promise<Draft>;
}

export interface SongCard {
  draft_id: string; title: string | null; event: string; genre: string;
  created_at: string; track_path: string | null; track_path_2: string | null; status: string;
}

export async function listSongs(ids: string[]): Promise<SongCard[]> {
  if (!ids.length) return [];
  const r = await fetch(`/studio/songs?ids=${ids.join(",")}`);
  if (!r.ok) throw new ApiError(r.status, `HTTP ${r.status}`);
  return r.json() as Promise<SongCard[]>;
}

export interface ClipCard {
  job_id: string;
  draft_id: string;
  finished_at: string | null;
  url: string;
}

/** Готовые клипы по черновикам песен — для «Мои клипы».
 *
 * Прод 03.09: клип собрался, 791 кр. списан, а найти его было негде.
 * Ссылка живёт 72 часа, поэтому список берём с сервера при каждом
 * открытии — сохранять её в браузере бессмысленно, протухнет.
 */
export async function listClips(draftIds: string[]): Promise<ClipCard[]> {
  if (!draftIds.length) return [];
  const r = await fetch(`/clip/by-drafts?ids=${draftIds.join(",")}`);
  if (!r.ok) throw new ApiError(r.status, `HTTP ${r.status}`);
  return r.json() as Promise<ClipCard[]>;
}

export async function transcribeVoice(blob: Blob): Promise<{ audio_path: string; transcript: string | null }> {
  const fd = new FormData();
  fd.append("file", blob, "voice.webm");
  const r = await fetch("/studio/stt", { method: "POST", body: fd });
  if (!r.ok) throw new ApiError(r.status, `HTTP ${r.status}`);
  return r.json() as Promise<{ audio_path: string; transcript: string | null }>;
}

/** Грузит фото человека в карточке героя или гостя.
 *
 * Отдельно от запуска клипа: снимок нужен на экране героев, когда
 * черновика песни ещё нет. Ответ несёт подпись пути — её карточка хранит
 * рядом с путём и отдаёт клипу при запуске.
 */
export async function uploadPhoto(file: File): Promise<PhotoRef & { width: number; height: number }> {
  const fd = new FormData();
  fd.append("file", file);
  const r = await fetch("/studio/photo", { method: "POST", body: fd });
  if (!r.ok) {
    const detail = await r.json().catch(() => ({}));
    throw new ApiError(r.status, (detail as { detail?: string }).detail ?? `HTTP ${r.status}`);
  }
  return r.json() as Promise<PhotoRef & { width: number; height: number }>;
}

/** Просит впечатление о характере человека по его фото — в поле «биография».
 *
 * Пустая строка — законный ответ: vision мог не сработать, и песня тогда
 * пишется без портрета.
 */
export async function describePhoto(ref: PhotoRef, mood: string): Promise<string> {
  const r = await post<{ bio: string }>("/studio/photo/portrait", { ...ref, mood });
  return r.bio;
}

export function streamEvents(draftId: string, onEvent: (e: SseEvent) => void): () => void {
  const es = new EventSource(`/studio/song/${draftId}/events`);
  es.onmessage = (ev) => {
    try { onEvent(JSON.parse(ev.data) as SseEvent); } catch { /* игнор битого кадра */ }
  };
  return () => es.close();
}

export interface ClipStatus {
  status: string; stage: string;
  scenes_done: number | null; scenes_total: number | null;
  error: string | null; url?: string;
}

/** Фото участника клипа: файл и его роль в сюжете. */
export interface ClipPhotoUpload {
  file: File;
  /** `place` — фото БЕЗ людей (вид, стоянка, дорога): в кадре сохраняется
   *  узнаваемость обстановки, а не лицо. */
  role: "hero" | "guest" | "together" | "place";
  ord: number;
}

/** Человек, чьё лицо едет в клип: снимок уже на сервере, с подписью.
 *
 * Собирается из карточек мастера песни, отмеченных «в клип». `card_id`
 * держит связь «фото ↔ карточка»: `ord` ненадёжен, карточку из середины
 * списка можно удалить. */
export interface ClipPerson {
  card_id: string;
  name: string;
  role: "hero" | "guest";
  ord: number;
  photo_path: string;
  photo_sig: string;
}

/** Уже загруженное фото в форме запуска клипа. */
export interface ClipPhotoPath {
  photo_path: string;
  photo_sig: string;
  role: "hero" | "guest" | "together" | "place";
  ord: number;
  card_id?: string;
}

/**
 * Запускает сборку клипа. Фото уходят multipart — как голос гостя в /stt.
 *
 * Роли едут отдельным полем `roles` (JSON), а не в именах файлов: имя
 * приходит от браузера, и бэк из него ничего не берёт — защита от обхода
 * каталога. Порядок в `roles` обязан совпадать с порядком файлов.
 */
export async function startClip(draftId: string, opts: {
  photos: ClipPhotoUpload[]; photoPaths?: ClipPhotoPath[];
  contact: string; contactKind: string;
}): Promise<{ job_id: string; tg_deeplink?: string | null }> {
  const fd = new FormData();
  for (const p of opts.photos) fd.append("photos", p.file);
  fd.append("roles", JSON.stringify(
    opts.photos.map((p) => ({ role: p.role, ord: p.ord }))));
  // Люди приезжают путями: их снимки загрузила ещё карточка героя, и
  // грузить второй раз человека заставлять незачем.
  if (opts.photoPaths?.length) fd.append("photo_paths", JSON.stringify(opts.photoPaths));
  fd.append("contact", opts.contact);
  fd.append("contact_kind", opts.contactKind);
  fd.append("consent", "true");       // форма шлётся только с отмеченной галкой
  const r = await fetch(`/clip/${draftId}/start`, { method: "POST", body: fd });
  if (!r.ok) {
    const detail = await r.json().catch(() => ({}));
    throw new ApiError(r.status, (detail as { detail?: string }).detail ?? `HTTP ${r.status}`);
  }
  return r.json() as Promise<{ job_id: string; tg_deeplink?: string | null }>;
}

/**
 * Тариф вошедшего — по нему Studio решает, показывать ли «Конкурсы».
 *
 * Сервер всё равно проверяет тариф сам (403 чужим): здесь только чтобы не
 * показывать кнопку, за которой отказ. Без входа или при сбое — "".
 */
export async function getTariff(): Promise<string> {
  try {
    const r = await fetch("/auth/me");
    if (!r.ok) return "";
    const me = (await r.json()) as { tariff?: string };
    return me.tariff ?? "";
  } catch {
    return "";
  }
}

export async function getClip(jobId: string): Promise<ClipStatus> {
  const r = await fetch(`/clip/${jobId}`);
  if (!r.ok) throw new ApiError(r.status, `HTTP ${r.status}`);
  return r.json() as Promise<ClipStatus>;
}

export interface ClipSseEvent {
  stage: string; status: string;
  scenes_done: number | null; scenes_total: number | null;
}

export function streamClipEvents(jobId: string,
                                 onEvent: (e: ClipSseEvent) => void): () => void {
  const es = new EventSource(`/clip/${jobId}/events`);
  es.onmessage = (ev) => {
    try { onEvent(JSON.parse(ev.data) as ClipSseEvent); } catch { /* игнор битого кадра */ }
  };
  return () => es.close();
}

/** Звук песни — только через ручку с проверкой оплаты (06.10.2026).
 *
 * Чистые файлы в /media закрыты: бесплатная песня слышна с голосовой
 * меткой, оплатившему та же ссылка отдаёт чистую версию. */
export function audioUrl(draftId: string, variant = 1, download = false): string {
  return `/studio/song/${draftId}/audio?variant=${variant}` + (download ? "&download=1" : "");
}

/** Кто вошёл: тариф и почта. Пустая почта у бесплатного — её спросим
 *  перед оплатой: вебхук оплаты узнаёт человека только по почте. */
export async function getMe(): Promise<{ tariff: string; email: string }> {
  try {
    const r = await fetch("/auth/me");
    if (!r.ok) return { tariff: "", email: "" };
    const me = (await r.json()) as { tariff?: string; email?: string };
    return { tariff: me.tariff ?? "", email: me.email ?? "" };
  } catch {
    return { tariff: "", email: "" };
  }
}

/** Записывает почту бесплатному — перед оплатой и чтобы не потерять песню.
 *  attached — записана; sent_link — почта чужая, на неё ушла ссылка входа. */
export async function attachEmail(email: string): Promise<string> {
  const r = await fetch("/auth/email", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email }),
  });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) {
    throw new ApiError(r.status, typeof j.detail === "string" ? j.detail
      : "Проверьте адрес почты");
  }
  return (j as { status: string }).status;
}

/** Оплата песни 490 ₽ — та же ссылка, что на лендинге. Тариф вебхук
 *  узнаёт по сумме, человека — по почте, поэтому почта должна совпасть. */
export const PAY_SONG_URL =
  "https://link.payform.ru/?paymentLinkId=140b6ff8-f92f-4e32-b592-eef08f9d7d6c";

// track_path из БД — абсолютный путь на диске; в URL берём суффикс от /media/.
// SEC-M1: если /media/ в пути нет — пустая строка (не раскрываем абсолютный путь ФС).
export function mediaUrl(trackPath: string | null): string {
  if (!trackPath) return "";
  const i = trackPath.indexOf("/media/");
  return i >= 0 ? trackPath.slice(i) : "";
}

/** Готовая обложка релиза: путь, ФАКТИЧЕСКИЙ размер и списанная цена.
 *
 * Размер приходит с сервера, а не задаётся тут константой: апскейл до
 * «красивых» 3000 правила площадок запрещают и ловят по мылу, поэтому
 * человеку показывается ровно то, что нарисовала модель. */
export interface Cover {
  cover_path: string;
  width: number;
  height: number;
  cost_credits: number;
}

/** Цена обложки в кредитах — показывается ДО траты. */
export const COVER_COST_CREDITS = 4;

/** Заказывает обложку к готовой песне.
 *
 * Название и артист необязательны: правила площадок текста не требуют, и
 * по умолчанию обложка выходит чистой. Если их передали — буквы рисует
 * сервер шрифтом, а не модель (кириллица у моделей выходит кривой). */
export function makeCover(draftId: string, opts: { title?: string; artist?: string } = {}) {
  return post<Cover>(`/studio/song/${draftId}/cover`, {
    title: opts.title ?? "", artist: opts.artist ?? "",
  });
}
