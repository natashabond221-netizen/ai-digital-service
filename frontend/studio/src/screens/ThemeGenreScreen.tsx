import { useSongWizard } from "@/state/SongWizardContext";
import { GenreTiles } from "@/components/GenreTiles";
import { MoodTiles } from "@/components/MoodTiles";
import { VocalPicker } from "@/components/VocalPicker";
import { FactsFields } from "@/components/FactsFields";
import { Textarea } from "@/components/ui/textarea";

export default function ThemeGenreScreen() {
  const { data, setField } = useSongWizard();
  return (
    <div className="space-y-5">
      <div>
        <h2 className="font-display text-xl mb-1">Тема и пожелание</h2>
        <p className="text-muted text-sm mb-3">Что хотите сказать в песне?</p>
        <Textarea placeholder="Ваше пожелание героям…" value={data.theme} onChange={(e) => setField("theme", e.target.value)} />
      </div>
      <div>
        <h3 className="font-display text-lg mb-2">Жанр</h3>
        <GenreTiles value={data.genre} onSelect={(id) => setField("genre", id)} />
      </div>
      <div>
        <h3 className="font-display text-lg mb-2">Настроение</h3>
        <MoodTiles />
      </div>
      <FactsFields />
      <VocalPicker />
    </div>
  );
}
