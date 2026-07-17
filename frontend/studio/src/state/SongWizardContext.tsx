import { createContext, useContext, useState, type ReactNode } from "react";
import type { Hero, Guest } from "@/api/studio";

export interface WizardData {
  event: string; heroes: Hero[]; guests: Guest[];
  theme: string; genre: string; draftId?: string; lyrics?: string;
}

interface Ctx {
  data: WizardData;
  setField: <K extends keyof WizardData>(key: K, value: WizardData[K]) => void;
  addHero: () => void; updateHero: (i: number, patch: Partial<Hero>) => void; removeHero: (i: number) => void;
  addGuest: () => void; updateGuest: (i: number, patch: Partial<Guest>) => void; removeGuest: (i: number) => void;
  step: number; setStep: (s: number) => void;
  canProceed: (step: number) => boolean;
}

const SongWizardContext = createContext<Ctx | null>(null);

export function SongWizardProvider({ children }: { children: ReactNode }) {
  const [data, setData] = useState<WizardData>({ event: "", heroes: [], guests: [], theme: "", genre: "" });
  const [step, setStep] = useState(1);

  const setField: Ctx["setField"] = (key, value) => setData((d) => ({ ...d, [key]: value }));
  const addHero = () => setData((d) => ({ ...d, heroes: [...d.heroes, { name: "", surname: "", traits: "", habits: "", phrase: "" }] }));
  const updateHero: Ctx["updateHero"] = (i, patch) => setData((d) => ({ ...d, heroes: d.heroes.map((h, j) => (j === i ? { ...h, ...patch } : h)) }));
  const removeHero = (i: number) => setData((d) => ({ ...d, heroes: d.heroes.filter((_, j) => j !== i) }));
  const addGuest = () => setData((d) => ({ ...d, guests: [...d.guests, { name: "", role: "", wish: "" }] }));
  const updateGuest: Ctx["updateGuest"] = (i, patch) => setData((d) => ({ ...d, guests: d.guests.map((g, j) => (j === i ? { ...g, ...patch } : g)) }));
  const removeGuest = (i: number) => setData((d) => ({ ...d, guests: d.guests.filter((_, j) => j !== i) }));

  const canProceed = (s: number): boolean => {
    if (s === 1) return data.event.trim().length > 0;
    if (s === 2) return data.heroes.some((h) => h.name.trim().length > 0);
    if (s === 4) return data.genre.trim().length > 0;
    return true;
  };

  return (
    <SongWizardContext.Provider value={{ data, setField, addHero, updateHero, removeHero, addGuest, updateGuest, removeGuest, step, setStep, canProceed }}>
      {children}
    </SongWizardContext.Provider>
  );
}

export function useSongWizard(): Ctx {
  const ctx = useContext(SongWizardContext);
  if (!ctx) throw new Error("useSongWizard вне SongWizardProvider");
  return ctx;
}
