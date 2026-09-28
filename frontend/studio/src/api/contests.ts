/** API раздела «Конкурсы»: бриф вечера → блок программы.
 *
 * Отдельный модуль от `api/studio.ts`: раздел самостоятельный, ведущий
 * приходит за конкурсами, не покупая песню. Путь относительный — cookie
 * сессии уезжает сама (same-origin), как и в остальном Studio. */
import { ApiError } from "@/api/studio";

export type EventId =
  | "wedding" | "birthday" | "corporate" | "friends" | "anniversary";

export type VenueId =
  | "banquet_long_table" | "banquet_round_tables" | "small_cafe"
  | "outdoor" | "restaurant_with_stage";

/** Карточка гостя: кого ведущий может позвать в конкурс поимённо. */
export interface GuestCard {
  name: string;
  role?: string;
  about?: string;
}

/** Бриф вечера. Только то, что меняет ВЫБОР конкурса. */
export interface ContestBrief {
  event: EventId;
  venue?: VenueId | null;
  guests_count?: number | null;
  hours?: number | null;
  heroes?: string;
  ages?: string;
  style?: string;
  facts?: string[];
  guests?: GuestCard[];
  taboo?: string;
  count?: number;
}

/** Один конкурс — всё, что нужно, чтобы провести его с листа. */
export interface Contest {
  title: string;
  idea: string;
  who_plays: string;
  props: string[];
  announce: string;
  rules: string;
  judging: string;
  finish: string;
  personal_hook: string;
}

/** Место конкурса в вечере. */
export interface ProgramSlot {
  position: number;
  moment: string;
  minutes: number;
  kind: string;
  contest: Contest;
}

/** Блок программы вечера. */
export interface ContestProgram {
  event_summary: string;
  slots: ProgramSlot[];
  total_minutes: number;
  warnings: string[];
}

/** Одно поздравление: кого зовут и что говорит ведущий перед ним. */
export interface Toast {
  position: number;
  speaker: string;
  moment: string;
  minutes: number;
  announce: string;
  handover: string;
  theme: string;
  personal_hook: string;
}

/** Блок поздравлений на вечер. */
export interface ToastBlock {
  event_summary: string;
  toasts: Toast[];
  total_minutes: number;
  closing: string;
  warnings: string[];
}

export interface ProgramOut {
  program_id: string;
  program: ContestProgram | null;
  /** Претензии валидатора, которые модель не выправила: ведущему видно,
   *  какой конкурс проверить самому. */
  warnings: string[];
  /** Поздравления того же вечера: null — их ещё не заказывали. */
  toasts?: ToastBlock | null;
  toast_warnings?: string[];
}

/** Собирает блок конкурсов под вечер.
 *
 * @throws ApiError 429 — суточный потолок, 503 — LLM недоступен. */
export async function createProgram(brief: ContestBrief,
                                    invite?: string): Promise<ProgramOut> {
  const url = invite ? `/studio/contests?invite=${encodeURIComponent(invite)}`
                     : "/studio/contests";
  const r = await fetch(url, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(brief),
  });
  if (!r.ok) {
    const detail = await r.json().catch(() => ({}));
    throw new ApiError(r.status,
      (detail as { detail?: string }).detail ?? `HTTP ${r.status}`);
  }
  return r.json() as Promise<ProgramOut>;
}

/** Забирает ранее собранный блок — ведущий открывает его в зале. */
export async function getProgram(programId: string,
                                 invite?: string): Promise<ProgramOut> {
  const q = invite ? `?invite=${encodeURIComponent(invite)}` : "";
  const r = await fetch(`/studio/contests/${programId}${q}`);
  if (!r.ok) throw new ApiError(r.status, `HTTP ${r.status}`);
  return r.json() as Promise<ProgramOut>;
}

/** Адрес печатного листа программы.
 *
 * Отдаём ссылкой, а не fetch+blob: браузер сам возьмёт имя файла из
 * Content-Disposition (оно русское и осмысленное), а на телефоне не
 * придётся держать PDF в памяти. Cookie сессии уезжает сама. */
export function programPdfUrl(programId: string, invite?: string): string {
  const q = invite ? `?invite=${encodeURIComponent(invite)}` : "";
  return `/studio/contests/${programId}/pdf${q}`;
}

/** Реплика переписки с помощником. */
export interface ChatMessage {
  role: "user" | "assistant";
  content: string;
}

/** Спрашивает помощника. `programId` — если программа уже собрана: тогда
 *  помощник видит бриф и конкурсы и может править конкретный номер. */
export async function askAdvisor(messages: ChatMessage[], opts: {
  programId?: string; invite?: string;
} = {}): Promise<string> {
  const url = opts.invite
    ? `/studio/contests/ask?invite=${encodeURIComponent(opts.invite)}`
    : "/studio/contests/ask";
  const r = await fetch(url, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ messages, program_id: opts.programId ?? "" }),
  });
  if (!r.ok) {
    const detail = await r.json().catch(() => ({}));
    throw new ApiError(r.status,
      (detail as { detail?: string }).detail ?? `HTTP ${r.status}`);
  }
  const out = await r.json() as { reply: string };
  return out.reply;
}

/** Собирает блок поздравлений к тому же вечеру: бриф берётся от
 *  программы, второй раз факты вводить не нужно. */
export async function createToasts(programId: string, opts: {
  count?: number; invite?: string;
} = {}): Promise<{ toasts: ToastBlock | null; warnings: string[] }> {
  const q = opts.invite ? `?invite=${encodeURIComponent(opts.invite)}` : "";
  const r = await fetch(`/studio/contests/${programId}/toasts${q}`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ count: opts.count ?? 8 }),
  });
  if (!r.ok) {
    const detail = await r.json().catch(() => ({}));
    throw new ApiError(r.status,
      (detail as { detail?: string }).detail ?? `HTTP ${r.status}`);
  }
  return r.json() as Promise<{ toasts: ToastBlock | null; warnings: string[] }>;
}
