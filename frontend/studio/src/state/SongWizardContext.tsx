import { createContext, useContext, useState, type ReactNode } from "react";
import type { Hero, Guest, ClipPerson } from "@/api/studio";

export type ScreenId =
  | "event" | "mood" | "heroes" | "guests" | "feeling" | "theme" | "lyrics" | "generate";

export interface WizardData {
  eventId: string; event: string; heroes: Hero[]; guests: Guest[];
  mood: string; moodId?: string; about: string; special: string;
  facts: string[];
  theme: string; genre: string;
  vocalGender: "m" | "f" | "mixed" | "";
  vocalTimbre: "normal" | "deep" | "raspy" | "smooth";
  draftId?: string; lyrics?: string; title?: string;
}

const INITIAL: WizardData = {
  eventId: "", event: "", heroes: [], guests: [], mood: "", about: "", special: "",
  facts: [""],
  theme: "", genre: "", vocalGender: "", vocalTimbre: "normal",
};

// Потолок лиц в клипе: герой + три гостя (CLIP_MAX_GUESTS на бэке).
// Каждое лишнее лицо в кадре модель отрабатывает хуже, и каждая сцена —
// живые деньги.
export const MAX_CLIP_FACES = 4;

/** Свой идентификатор карточки — он и связывает фото с человеком.
 *
 * Порядковый номер ненадёжен: карточку из середины списка можно удалить,
 * и тогда номера съезжают, а снимок уезжает к чужому имени. `card_id`
 * заводится один раз при создании карточки и больше не меняется.
 */
function newCardId(): string {
  return crypto.randomUUID();
}

export function routeFor(eventId: string): ScreenId[] {
  // Настроение спрашивается ДО героев: карточка героя шлёт `data.mood` в
  // vision-промпт кнопки «Описать по фото», и на экране жанра (после героев)
  // оно приходило бы пустым — тон портрета не работал вовсе.
  //
  // В ветке custom отдельного шага нет намеренно: FeelingScreen — второй
  // экран маршрута и уже несёт и плитки настроения, и свободное поле, а
  // карточка человека живёт на том же экране. Настроение там доступно
  // ровно тогда, когда нужно; отдельный шаг только раздвоил бы один вопрос.
  return eventId === "custom"
    ? ["event", "feeling", "theme", "lyrics", "generate"]
    : ["event", "mood", "heroes", "guests", "theme", "lyrics", "generate"];
}

interface Ctx {
  data: WizardData;
  setField: <K extends keyof WizardData>(key: K, value: WizardData[K]) => void;
  addHero: () => void; updateHero: (i: number, patch: Partial<Hero>) => void; removeHero: (i: number) => void;
  addGuest: () => void; updateGuest: (i: number, patch: Partial<Guest>) => void; removeGuest: (i: number) => void;
  /** Сколько лиц ещё можно отметить «в клип». */
  clipFacesLeft: () => number;
  /** Люди для формы клипа: отмеченные «в клип» и с загруженным фото. */
  clipPeople: () => ClipPerson[];
  step: number; setStep: (s: number) => void;
  route: ScreenId[];
  reset: () => void;
  canProceed: (screen: ScreenId) => boolean;
}

const SongWizardContext = createContext<Ctx | null>(null);

export function SongWizardProvider({ children }: { children: ReactNode }) {
  const [data, setData] = useState<WizardData>(INITIAL);
  const [step, setStep] = useState(1);

  const setField: Ctx["setField"] = (key, value) => setData((d) => ({ ...d, [key]: value }));
  /** Сколько лиц уже отмечено «в клип» — считается по обоим спискам. */
  const facesUsed = (d: WizardData) =>
    d.heroes.filter((h) => h.in_clip).length + d.guests.filter((g) => g.in_clip).length;

  /** Отбивает попытку взять в клип лишнее лицо: потолок держит и бэк. */
  const capFaces = <T extends { in_clip?: boolean }>(d: WizardData, was: T, patch: Partial<T>): Partial<T> =>
    patch.in_clip && !was.in_clip && facesUsed(d) >= MAX_CLIP_FACES
      ? { ...patch, in_clip: false }
      : patch;

  const addHero = () => setData((d) => ({ ...d, heroes: [...d.heroes, { card_id: newCardId(), name: "", surname: "", traits: "", habits: "", phrase: "" }] }));
  const updateHero: Ctx["updateHero"] = (i, patch) => setData((d) => ({ ...d, heroes: d.heroes.map((h, j) => (j === i ? { ...h, ...capFaces(d, h, patch) } : h)) }));
  const removeHero = (i: number) => setData((d) => ({ ...d, heroes: d.heroes.filter((_, j) => j !== i) }));
  const addGuest = () => setData((d) => ({ ...d, guests: [...d.guests, { card_id: newCardId(), name: "", role: "", wish: "" }] }));
  const updateGuest: Ctx["updateGuest"] = (i, patch) => setData((d) => ({ ...d, guests: d.guests.map((g, j) => (j === i ? { ...g, ...capFaces(d, g, patch) } : g)) }));
  const removeGuest = (i: number) => setData((d) => ({ ...d, guests: d.guests.filter((_, j) => j !== i) }));
  const clipFacesLeft = () => Math.max(MAX_CLIP_FACES - facesUsed(data), 0);

  /** Собирает людей для клипа из карточек мастера песни.
   *
   * Берутся только те, у кого есть и фото, и явная галочка «в клип»:
   * лицо человека едет в генерацию, и подразумевать согласие по одному
   * лишь наличию снимка нельзя.
   *
   * `ord` нумеруется по ОТОБРАННЫМ гостям подряд: пропущенная карточка не
   * должна оставлять дырку — раскадровка ссылается на гостей по номеру.
   * Связь с карточкой держит `card_id`, а не номер.
   */
  const clipPeople = (): ClipPerson[] => {
    const taken = (c: Hero | Guest) => !!(c.in_clip && c.photo_path && c.photo_sig);
    const out: ClipPerson[] = [];
    // Герой в клипе один (`_photo_key` роль hero не нумерует): берём первого
    // отмеченного — он и есть тот, кому клип.
    const hero = data.heroes.find(taken);
    if (hero) out.push({
      card_id: hero.card_id ?? "", name: hero.name, role: "hero", ord: 0,
      photo_path: hero.photo_path!, photo_sig: hero.photo_sig!,
    });
    data.guests.filter(taken).forEach((g, i) => out.push({
      card_id: g.card_id ?? "", name: g.name, role: "guest", ord: i,
      photo_path: g.photo_path!, photo_sig: g.photo_sig!,
    }));
    return out;
  };

  const route = routeFor(data.eventId);
  const reset = () => { setData(INITIAL); setStep(1); };

  const canProceed = (screen: ScreenId): boolean => {
    if (screen === "event") return !!data.eventId;
    if (screen === "heroes") return data.heroes.some((h) => h.name.trim().length > 0);
    if (screen === "feeling") return data.about.trim().length > 0 || data.mood.trim().length > 0;
    if (screen === "theme") return data.genre.trim().length > 0;
    return true;
  };

  return (
    <SongWizardContext.Provider value={{ data, setField, addHero, updateHero, removeHero, addGuest, updateGuest, removeGuest, clipFacesLeft, clipPeople, step, setStep, route, reset, canProceed }}>
      {children}
    </SongWizardContext.Provider>
  );
}

export function useSongWizard(): Ctx {
  const ctx = useContext(SongWizardContext);
  if (!ctx) throw new Error("useSongWizard вне SongWizardProvider");
  return ctx;
}
