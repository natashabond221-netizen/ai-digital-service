import { useEffect } from "react";
import { useSongWizard } from "@/state/SongWizardContext";
import { Textarea } from "@/components/ui/textarea";
import { MoodTiles } from "@/components/MoodTiles";
import { HeroCard } from "@/components/HeroCard";

export default function FeelingScreen() {
  const { data, setField, addHero, updateHero, clipFacesLeft } = useSongWizard();
  // Карточка одна и заводится сразу: у песни о настроении героев нет, но
  // клип к ней бывает с лицом — человек на фоне тех самых мест. Имя и
  // фото здесь необязательны, `canProceed('feeling')` их не требует.
  useEffect(() => { if (data.heroes.length === 0) addHero(); },
            [data.heroes.length, addHero]);
  const clipFull = clipFacesLeft() === 0;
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
      <div>
        <span className="text-sm">Кто в кадре <span className="text-muted">(необязательно)</span></span>
        <p className="text-muted text-sm mb-2">
          Клип к такой песне строится из мест. Хотите попасть в кадр —
          загрузите фото и отметьте «в клип».
        </p>
        {data.heroes.map((h, i) => (
          // Ключ — card_id, а не индекс: см. GuestsScreen.
          <HeroCard key={h.card_id ?? i} hero={h} index={i} mood={data.mood}
            clipFull={clipFull} onChange={(p) => updateHero(i, p)} />
        ))}
      </div>
    </div>
  );
}
