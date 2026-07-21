import { useSongWizard } from "@/state/SongWizardContext";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";

const MAX_FACTS = 7;

export function FactsFields() {
  const { data, setField } = useSongWizard();
  const facts = data.facts.length ? data.facts : [""];
  const update = (i: number, v: string) =>
    setField("facts", facts.map((f, j) => (j === i ? v : f)));
  const remove = (i: number) => setField("facts", facts.filter((_, j) => j !== i));

  return (
    <div>
      <h3 className="font-display text-lg mb-1">Факты для песни</h3>
      <p className="text-muted text-sm mb-2">
        Короткие детали — каждая обязательно прозвучит в тексте
      </p>
      <div className="space-y-2">
        {facts.map((f, i) => (
          <div key={i} className="flex gap-2">
            <Input maxLength={120} placeholder="например: познакомились на Алтае"
              value={f} onChange={(e) => update(i, e.target.value)} />
            {facts.length > 1 && (
              <Button variant="ghost" size="sm" aria-label={`удалить факт ${i + 1}`}
                onClick={() => remove(i)}>×</Button>
            )}
          </div>
        ))}
      </div>
      {facts.length < MAX_FACTS && (
        <Button variant="ghost" className="mt-2"
          onClick={() => setField("facts", [...facts, ""])}>+ добавить факт</Button>
      )}
    </div>
  );
}
