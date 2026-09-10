import { useSongWizard } from "@/state/SongWizardContext";

// Образец — EventScreen, а НЕ GenreTiles: тот кладёт в стейт только id
// ("club", "pop"), а в промпт песни уходит data.mood — там должно стоять
// человекочитаемое слово «весёлая», иначе LLM получит английский токен
// вместо инструкции по тону.
const MOODS = [
  { id: "funny", label: "😄 весёлая", word: "весёлая" },
  { id: "warm", label: "💛 душевная", word: "душевная" },
  { id: "humor", label: "😜 юмористическая", word: "юмористическая" },
  { id: "touching", label: "🥹 трогательная", word: "трогательная" },
  { id: "sad", label: "🌧 грустная", word: "грустная" },
];

export function MoodTiles() {
  const { data, setField } = useSongWizard();
  return (
    <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
      {MOODS.map((m) => {
        const sel = data.moodId === m.id;
        return (
          <button key={m.id} data-selected={sel}
            onClick={() => { setField("moodId", m.id); setField("mood", m.word); }}
            className={`rounded-card border p-3 text-sm transition ${sel ? "border-violet shadow-[0_0_14px_rgba(124,58,237,.55)] bg-violet/10" : "border-white/10 bg-card"}`}>
            {m.label}
          </button>
        );
      })}
    </div>
  );
}
