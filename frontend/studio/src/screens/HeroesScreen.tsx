import { useEffect } from "react";
import { useSongWizard } from "@/state/SongWizardContext";
import { HeroCard } from "@/components/HeroCard";
import { Button } from "@/components/ui/button";

export default function HeroesScreen() {
  const { data, addHero, updateHero, removeHero, clipFacesLeft } = useSongWizard();
  const clipFull = clipFacesLeft() === 0;
  useEffect(() => { if (data.heroes.length === 0) addHero(); }, [data.heroes.length, addHero]);
  return (
    <div>
      <h2 className="font-display text-xl mb-1">Герои песни</h2>
      <p className="text-muted text-sm mb-4">О ком поём? Добавьте детали — песня станет личной</p>
      <div className="space-y-3">
        {data.heroes.map((h, i) => (
          // Ключ — card_id, а не индекс: см. GuestsScreen.
          <HeroCard key={h.card_id ?? i} hero={h} index={i} mood={data.mood}
            clipFull={clipFull} onChange={(p) => updateHero(i, p)}
            onRemove={data.heroes.length > 1 ? () => removeHero(i) : undefined} />
        ))}
      </div>
      <Button variant="ghost" className="mt-3" onClick={addHero}>+ добавить героя</Button>
    </div>
  );
}
