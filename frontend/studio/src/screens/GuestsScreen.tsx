import { useSongWizard } from "@/state/SongWizardContext";
import { GuestCard } from "@/components/GuestCard";
import { Button } from "@/components/ui/button";

export default function GuestsScreen() {
  const { data, addGuest, updateGuest, removeGuest } = useSongWizard();
  return (
    <div>
      <h2 className="font-display text-xl mb-1">Гости</h2>
      <p className="text-muted text-sm mb-4">Кого упомянуть в песне? (необязательно)</p>
      <div className="space-y-2">
        {data.guests.map((g, i) => (
          <GuestCard key={i} guest={g} index={i} onChange={(p) => updateGuest(i, p)} onRemove={() => removeGuest(i)} />
        ))}
      </div>
      <Button variant="ghost" className="mt-3" onClick={addGuest}>+ добавить гостя</Button>
    </div>
  );
}
