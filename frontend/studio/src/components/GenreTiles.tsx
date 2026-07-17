const GENRES = [
  { id: "club", label: "🔊 Клуб" }, { id: "rap", label: "🎤 Рэп" },
  { id: "rnb", label: "🎶 R&B" }, { id: "rock", label: "🎸 Рок" },
  { id: "pop", label: "⭐ Поп" }, { id: "chanson", label: "🎻 Шансон" },
  { id: "techno", label: "🎧 Техно" }, { id: "trance", label: "🌀 Транс" },
  { id: "house", label: "🏠 Хаус" }, { id: "jazz", label: "🎷 Джаз" },
  { id: "lofi", label: "😌 Lo-fi" }, { id: "phonk", label: "🕺 Фонк" },
];

export function GenreTiles({ value, onSelect }: { value: string; onSelect: (id: string) => void }) {
  return (
    <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
      {GENRES.map((g) => {
        const sel = value === g.id;
        return (
          <button key={g.id} onClick={() => onSelect(g.id)} data-selected={sel}
            className={`rounded-card border p-3 text-sm transition ${sel ? "border-violet shadow-[0_0_14px_rgba(124,58,237,.55)] bg-violet/10" : "border-white/10 bg-card"}`}>
            {g.label}
          </button>
        );
      })}
    </div>
  );
}
