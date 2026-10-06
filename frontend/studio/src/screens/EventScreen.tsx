import { useSongWizard } from "@/state/SongWizardContext";

const EVENTS = [
  { id: "birthday", label: "🎂 День рождения", hint: "юбилей, годовщина" },
  { id: "wedding", label: "💍 Свадьба", hint: "помолвка, годовщина" },
  { id: "corporate", label: "🎉 Корпоратив", hint: "встреча с друзьями" },
  { id: "friends", label: "🥂 Встреча друзей", hint: "" },
  // Песня про человека без праздника (06.10.2026): «на душе» — режим без
  // людей, а любой праздник уходил в текст, и песня поздравляла с тем,
  // чего нет.
  { id: "just", label: "❤️ Просто так — про близкого человека", hint: "признание, благодарность, поддержка" },
  { id: "own", label: "✏️ Свой повод", hint: "напишите сами: выход на пенсию, первый класс…" },
  { id: "custom", label: "💜 Что у тебя на душе?", hint: "песня о настроении, городе, природе — без героев" },
];

export default function EventScreen() {
  const { data, setField } = useSongWizard();
  return (
    <div>
      <h2 className="font-display text-xl mb-1">Какое событие?</h2>
      <p className="text-muted text-sm mb-4">Выберите повод для песни</p>
      <div className="grid gap-2">
        {EVENTS.map((e) => {
          const sel = data.eventId === e.id;
          return (
            <button key={e.id} data-selected={sel}
              onClick={() => {
                setField("eventId", e.id);
                // Свой повод пишется словами — подпись карточки в текст
                // песни не идёт.
                setField("event", e.id === "own" ? "" : e.label);
              }}
              className={`text-left rounded-card border p-4 transition ${sel ? "border-violet shadow-[0_0_14px_rgba(124,58,237,.55)] bg-violet/10" : "border-white/10 bg-card"}`}>
              <div className="font-semibold text-sm">{e.label}</div>
              {e.hint && <div className="text-xs text-muted mt-0.5">{e.hint}</div>}
            </button>
          );
        })}
      </div>
      {data.eventId === "own" && (
        <input autoFocus value={data.event}
          onChange={(ev) => setField("event", ev.target.value)}
          placeholder="Ваш повод, например: День пожилого человека"
          maxLength={80}
          className="mt-3 w-full rounded-md bg-white/5 border border-white/10 px-3 py-2" />
      )}
    </div>
  );
}
