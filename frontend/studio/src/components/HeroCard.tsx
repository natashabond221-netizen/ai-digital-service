import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Button } from "@/components/ui/button";
import type { Hero } from "@/api/studio";

export function HeroCard({ hero, index, onChange, onRemove }: {
  hero: Hero; index: number; onChange: (patch: Partial<Hero>) => void; onRemove?: () => void;
}) {
  return (
    <div className="rounded-card border border-white/10 bg-card p-4 space-y-2">
      <div className="flex gap-2">
        <Input placeholder={`Имя героя ${index + 1}`} value={hero.name} onChange={(e) => onChange({ name: e.target.value })} />
        <Input placeholder="Фамилия (опц.)" value={hero.surname ?? ""} onChange={(e) => onChange({ surname: e.target.value })} />
      </div>
      <Input placeholder="Какой он? (характер, качества)" value={hero.traits ?? ""} onChange={(e) => onChange({ traits: e.target.value })} />
      <Textarea placeholder="Привычки, любимые дела" value={hero.habits ?? ""} onChange={(e) => onChange({ habits: e.target.value })} />
      <Input placeholder="Коронная фраза (что вечно говорит)" value={hero.phrase ?? ""} onChange={(e) => onChange({ phrase: e.target.value })} />
      {onRemove && <Button variant="ghost" size="sm" onClick={onRemove}>Убрать</Button>}
    </div>
  );
}
