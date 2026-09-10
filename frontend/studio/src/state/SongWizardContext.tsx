import { createContext, useContext, useState, type ReactNode } from "react";
import type { Hero, Guest } from "@/api/studio";

export type ScreenId =
  | "event" | "heroes" | "guests" | "feeling" | "theme" | "lyrics" | "generate";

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

export function routeFor(eventId: string): ScreenId[] {
  return eventId === "custom"
    ? ["event", "feeling", "theme", "lyrics", "generate"]
    : ["event", "heroes", "guests", "theme", "lyrics", "generate"];
}

interface Ctx {
  data: WizardData;
  setField: <K extends keyof WizardData>(key: K, value: WizardData[K]) => void;
  addHero: () => void; updateHero: (i: number, patch: Partial<Hero>) => void; removeHero: (i: number) => void;
  addGuest: () => void; updateGuest: (i: number, patch: Partial<Guest>) => void; removeGuest: (i: number) => void;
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
  const addHero = () => setData((d) => ({ ...d, heroes: [...d.heroes, { name: "", surname: "", traits: "", habits: "", phrase: "" }] }));
  const updateHero: Ctx["updateHero"] = (i, patch) => setData((d) => ({ ...d, heroes: d.heroes.map((h, j) => (j === i ? { ...h, ...patch } : h)) }));
  const removeHero = (i: number) => setData((d) => ({ ...d, heroes: d.heroes.filter((_, j) => j !== i) }));
  const addGuest = () => setData((d) => ({ ...d, guests: [...d.guests, { name: "", role: "", wish: "" }] }));
  const updateGuest: Ctx["updateGuest"] = (i, patch) => setData((d) => ({ ...d, guests: d.guests.map((g, j) => (j === i ? { ...g, ...patch } : g)) }));
  const removeGuest = (i: number) => setData((d) => ({ ...d, guests: d.guests.filter((_, j) => j !== i) }));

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
    <SongWizardContext.Provider value={{ data, setField, addHero, updateHero, removeHero, addGuest, updateGuest, removeGuest, step, setStep, route, reset, canProceed }}>
      {children}
    </SongWizardContext.Provider>
  );
}

export function useSongWizard(): Ctx {
  const ctx = useContext(SongWizardContext);
  if (!ctx) throw new Error("useSongWizard вне SongWizardProvider");
  return ctx;
}
