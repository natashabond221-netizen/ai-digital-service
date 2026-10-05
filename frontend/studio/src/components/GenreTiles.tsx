// Жанры группами с подписью «как звучит и кому» (решение Михаила 02.10.2026).
// Техно и хаус остаются для молодёжи — танцевальные треки для клубов.
const GROUPS = [
  { title: "Тёплые", genres: [
    { id: "ballad", label: "🎹 Душевная баллада", hint: "Медленно, пианино и скрипки. Маме, бабушке, на годовщину" },
    { id: "estrada80", label: "📻 Эстрада 80-х", hint: "Синтезаторы и ностальгия. Родителям 50+" },
    { id: "acoustic", label: "🔥 Под гитару", hint: "Просто и тепло, как у костра. Другу, на дачу" },
    { id: "chanson", label: "🎻 Шансон", hint: "Гитара, баян, от души. Для застолья" },
    { id: "jazz", label: "🎷 Джаз", hint: "Саксофон, свинг, элегантно. Юбилей в ресторане" },
  ] },
  { title: "Весёлые", genres: [
    { id: "dancepop", label: "💃 Танцевальная поп", hint: "Бодро, хочется хлопать. День рождения, подругам" },
    { id: "pop", label: "⭐ Поп", hint: "Лёгкая и запоминающаяся. Когда не знаете, что выбрать" },
    { id: "rock", label: "🎸 Рок", hint: "Драйв, электрогитары. Другу, коллеге, с юмором" },
    { id: "kids", label: "🎈 Детская", hint: "Весело, простые слова. Ребёнку" },
  ] },
  { title: "Молодёжные", genres: [
    { id: "rap", label: "🎤 Рэп", hint: "Речитатив под бит. С юмором и подколами" },
    { id: "rnb", label: "🎶 R&B", hint: "Плавно и чувственно. Любимому человеку" },
    { id: "club", label: "🔊 Клубная", hint: "Электроника для вечеринки" },
    { id: "trance", label: "🌀 Транс", hint: "Эйфория, нарастания. Для клубных тусовок" },
    { id: "techno", label: "🎧 Техно", hint: "Ровный бит, гипнотично. Для танцев в клубе" },
    { id: "house", label: "🏠 Хаус", hint: "Грув и качающий бас. Для танцпола" },
    { id: "lofi", label: "😌 Lo-fi", hint: "Спокойно, фоново. Для своих" },
    { id: "phonk", label: "🕺 Фонк", hint: "Мрачно, с басами. Подросткам, с иронией" },
  ] },
];

export function GenreTiles({ value, onSelect }: { value: string; onSelect: (id: string) => void }) {
  return (
    <div className="space-y-4">
      {GROUPS.map((group) => (
        <div key={group.title}>
          <p className="text-muted text-xs uppercase tracking-wide mb-2">{group.title}</p>
          <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
            {group.genres.map((g) => {
              const sel = value === g.id;
              return (
                <button key={g.id} onClick={() => onSelect(g.id)} data-selected={sel}
                  className={`rounded-card border p-3 text-sm text-left transition ${sel ? "border-violet shadow-[0_0_14px_rgba(124,58,237,.55)] bg-violet/10" : "border-white/10 bg-card"}`}>
                  <span className="block">{g.label}</span>
                  <span className="block text-xs text-muted mt-1">{g.hint}</span>
                </button>
              );
            })}
          </div>
        </div>
      ))}
    </div>
  );
}
