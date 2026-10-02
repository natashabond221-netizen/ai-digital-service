import { useState, type PointerEvent } from "react";
import { useSongWizard, DEFAULT_SOUND } from "@/state/SongWizardContext";
import type { Sound, Instrument } from "@/api/studio";

// Тексты подсказок выверены пробой Suno 02.10.2026. Аплодисменты НЕ
// обещаем: на пробе они еле слышны.
const KNOBS = [
  { key: "tempo", title: "Темп", hint: "Быстрее — танцевальнее, медленнее — душевнее",
    options: [["slow", "Медленно"], ["normal", "Как обычно"], ["fast", "Быстро"]] },
  { key: "bass", title: "Басы", hint: "Мощно — плотный ритм, как в клубе",
    options: [["soft", "Мягко"], ["normal", "Как обычно"], ["strong", "Мощно"]] },
  { key: "energy", title: "Подача", hint: "Тихо — камерно, как дома; ярко — на полную, как на сцене",
    options: [["soft", "Тихо"], ["normal", "Как обычно"], ["strong", "Ярко"]] },
  { key: "festive", title: "Праздник", hint: "Добавит звуки зала: звон бокалов, хлопки, гости подпевают в припеве",
    options: [["none", "Без зала"], ["some", "Немного"], ["full", "На полную"]] },
] as const;

const INSTRUMENTS: [Instrument, string][] = [
  ["guitar", "Гитара"], ["piano", "Пианино"], ["strings", "Скрипки"],
  ["accordion", "Баян"], ["sax", "Саксофон"], ["brass", "Духовые"],
];

// «Не знаю — выберите за меня»: жанр + звучание одним нажатием.
const PRESETS: { label: string; genre: string; sound: Partial<Sound> }[] = [
  { label: "Маме", genre: "ballad", sound: { energy: "soft", instruments: ["piano", "strings"] } },
  { label: "Свадьба", genre: "dancepop", sound: { festive: "full", instruments: ["strings"] } },
  { label: "Юбилей", genre: "estrada80", sound: { festive: "some", instruments: ["accordion"] } },
  { label: "Другу", genre: "rock", sound: { tempo: "fast", energy: "strong" } },
  { label: "Ребёнку", genre: "kids", sound: { tempo: "fast" } },
];

/** «?» с окошком: мышью — при наведении, на телефоне — по нажатию. */
function Hint({ text }: { text: string }) {
  const [show, setShow] = useState(false);
  // Тап на телефоне тоже шлёт «наведение» — его отсекаем, иначе окошко
  // открылось бы наведением и тут же закрылось нажатием.
  const hover = (on: boolean) => (e: PointerEvent) => { if (e.pointerType === "mouse") setShow(on); };
  return (
    <span className="relative inline-block" onPointerEnter={hover(true)} onPointerLeave={hover(false)}>
      <button type="button" aria-label="Что даёт" onClick={() => setShow((s) => !s)}
        className="ml-2 w-5 h-5 rounded-full border border-white/20 text-xs text-muted">?</button>
      {show && (
        <span role="tooltip"
          className="absolute z-10 left-0 top-7 w-60 rounded-card border border-white/10 bg-bg-2 p-3 text-xs text-ink">
          {text}
        </span>
      )}
    </span>
  );
}

const chip = (on: boolean) =>
  `rounded-card border px-3 py-2 text-sm transition ${on ? "border-violet bg-violet/10" : "border-white/10 bg-card"}`;

export function SoundPanel() {
  const { data, setField } = useSongWizard();
  const [open, setOpen] = useState(false);
  const [presets, setPresets] = useState(false);
  const sound = data.sound;
  const set = (patch: Partial<Sound>) => setField("sound", { ...sound, ...patch });
  const toggle = (id: Instrument) => set({
    instruments: sound.instruments.includes(id)
      ? sound.instruments.filter((i) => i !== id) : [...sound.instruments, id],
  });

  return (
    <div className="space-y-3">
      <button type="button" onClick={() => setPresets((p) => !p)} className="text-sm text-violet-2 underline">
        Не знаю — выберите за меня
      </button>
      {presets && (
        <div className="flex flex-wrap gap-2">
          {PRESETS.map((p) => (
            <button key={p.label} type="button" className={chip(false)} onClick={() => {
              setField("genre", p.genre);
              setField("sound", { ...DEFAULT_SOUND, ...p.sound });
              setOpen(true);   // выбранное видно и меняется
            }}>{p.label}</button>
          ))}
        </div>
      )}

      <button type="button" aria-expanded={open} onClick={() => setOpen((o) => !o)}
        className="font-display text-lg">
        {open ? "▾" : "▸"} Настроить звучание <span className="text-muted text-sm">(необязательно)</span>
      </button>
      {open && (
        <div className="space-y-4">
          {KNOBS.map((k) => (
            <div key={k.key}>
              <p className="text-sm mb-2">{k.title}<Hint text={k.hint} /></p>
              <div className="grid grid-cols-3 gap-2" role="group" aria-label={k.title}>
                {k.options.map(([id, label]) => {
                  const on = sound[k.key] === id;
                  return (
                    <button key={id} type="button" aria-pressed={on} className={chip(on)}
                      onClick={() => set({ [k.key]: id } as Partial<Sound>)}>{label}</button>
                  );
                })}
              </div>
            </div>
          ))}
          <div>
            <p className="text-sm mb-2">Инструменты<Hint text="Отметьте, что хотите услышать: баян, скрипки…" /></p>
            <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
              {INSTRUMENTS.map(([id, label]) => (
                <label key={id} className={`${chip(sound.instruments.includes(id))} flex items-center gap-2`}>
                  <input type="checkbox" checked={sound.instruments.includes(id)} onChange={() => toggle(id)} />
                  {label}
                </label>
              ))}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
