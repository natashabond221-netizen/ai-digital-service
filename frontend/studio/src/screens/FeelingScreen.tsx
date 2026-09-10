import { useSongWizard } from "@/state/SongWizardContext";
import { Textarea } from "@/components/ui/textarea";
import { MoodTiles } from "@/components/MoodTiles";

export default function FeelingScreen() {
  const { data, setField } = useSongWizard();
  return (
    <div className="space-y-5">
      <div>
        <h2 className="font-display text-xl mb-1">О чём песня?</h2>
        <p className="text-muted text-sm mb-4">Песня о настроении, месте, дне — без героев</p>
      </div>
      <div>
        {/* Плитки НАД полем: плитка задаёт основу, текст уточняет — ручная
            правка поверх подставленного слова не затирается. */}
        <span className="text-sm">Настроение</span>
        <div className="mt-2 mb-2"><MoodTiles /></div>
        <label className="block">
          <Textarea placeholder="радостное, лёгкое, ностальгия…" maxLength={500}
            value={data.mood} onChange={(e) => setField("mood", e.target.value)} />
        </label>
      </div>
      <label className="block">
        <span className="text-sm">О чём песня</span>
        <Textarea placeholder="про любимый город, про осень, про мой двор…" maxLength={500}
          value={data.about} onChange={(e) => setField("about", e.target.value)} />
      </label>
      <label className="block">
        <span className="text-sm">Что было особенного <span className="text-muted">(необязательно)</span></span>
        <Textarea placeholder="сегодня шёл первый снег…" maxLength={500}
          value={data.special} onChange={(e) => setField("special", e.target.value)} />
      </label>
    </div>
  );
}
