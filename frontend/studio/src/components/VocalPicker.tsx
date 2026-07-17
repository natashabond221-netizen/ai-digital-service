import { useSongWizard } from "@/state/SongWizardContext";

const GENDERS = [
  { id: "m", label: "👨 Мужской" }, { id: "f", label: "👩 Женский" },
  { id: "mixed", label: "🎭 Смешанный" },
] as const;
const TIMBRES = [
  { id: "normal", label: "Обычный" }, { id: "deep", label: "🔈 Глубокий бас" },
  { id: "raspy", label: "🎤 Хриплый" }, { id: "smooth", label: "✨ Мягкий" },
] as const;

export function VocalPicker() {
  const { data, setField } = useSongWizard();
  const row = (
    items: readonly { id: string; label: string }[],
    key: "vocalGender" | "vocalTimbre",
  ) => (
    <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
      {items.map((it) => (
        <button key={it.id} onClick={() => setField(key, it.id as never)}
          data-selected={data[key] === it.id}
          className={`rounded-card border p-2 text-sm transition ${data[key] === it.id ? "border-violet bg-violet/10" : "border-white/10 bg-card"}`}>
          {it.label}
        </button>
      ))}
    </div>
  );
  return (
    <div className="space-y-3">
      <div><h3 className="font-display text-lg mb-2">Голос</h3>{row(GENDERS, "vocalGender")}</div>
      <div><h3 className="font-display text-lg mb-2">Тембр</h3>{row(TIMBRES, "vocalTimbre")}</div>
    </div>
  );
}
