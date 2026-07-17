export interface Hero { name: string; surname?: string; bio?: string; traits?: string; habits?: string; phrase?: string; }
export interface Guest { name: string; role?: string; wish?: string; audio_path?: string | null; transcript?: string | null; }
export interface LyricsPayload {
  event: string; heroes: Hero[]; guests: Guest[];
  theme: string; theme_audio_path?: string | null; genre: string;
  mood?: string; about?: string; special?: string;
  vocal_gender?: "m" | "f" | "mixed" | null;
  vocal_timbre?: "normal" | "deep" | "raspy" | "smooth";
  own_lyrics?: boolean; lyrics?: string;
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

export async function transcribeVoice(blob: Blob): Promise<{ audio_path: string; transcript: string | null }> {
  const fd = new FormData();
  fd.append("file", blob, "voice.webm");
  const r = await fetch("/studio/stt", { method: "POST", body: fd });
  if (!r.ok) throw new ApiError(r.status, `HTTP ${r.status}`);
  return r.json() as Promise<{ audio_path: string; transcript: string | null }>;
}

export function streamEvents(draftId: string, onEvent: (e: SseEvent) => void): () => void {
  const es = new EventSource(`/studio/song/${draftId}/events`);
  es.onmessage = (ev) => {
    try { onEvent(JSON.parse(ev.data) as SseEvent); } catch { /* игнор битого кадра */ }
  };
  return () => es.close();
}

// track_path из БД — абсолютный путь на диске; в URL берём суффикс от /media/.
// SEC-M1: если /media/ в пути нет — пустая строка (не раскрываем абсолютный путь ФС).
export function mediaUrl(trackPath: string | null): string {
  if (!trackPath) return "";
  const i = trackPath.indexOf("/media/");
  return i >= 0 ? trackPath.slice(i) : "";
}
