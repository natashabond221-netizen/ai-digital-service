import { useSongWizard } from "@/state/SongWizardContext";
import { GuestCard } from "@/components/GuestCard";
import { Button } from "@/components/ui/button";

export default function GuestsScreen() {
  const { data, addGuest, updateGuest, removeGuest, clipFacesLeft } = useSongWizard();
  const clipFull = clipFacesLeft() === 0;
  return (
    <div>
      <h2 className="font-display text-xl mb-1">Гости</h2>
      <p className="text-muted text-sm mb-4">Кого упомянуть в песне? (необязательно)</p>
      <p className="text-muted text-sm mb-4">
        Фото нужно только тем, кого возьмём в клип: лиц в клипе не больше
        четырёх — герой и трое гостей.
      </p>
      <div className="space-y-2">
        {data.guests.map((g, i) => (
          // Ключ — card_id, а не индекс: при удалении карточки из середины
          // индексы съезжают, и React переиспользовал бы состояние поля
          // фото под чужим человеком.
          <GuestCard key={g.card_id ?? i} guest={g} index={i} clipFull={clipFull}
            onChange={(p) => updateGuest(i, p)} onRemove={() => removeGuest(i)} />
        ))}
      </div>
      <Button variant="ghost" className="mt-3" onClick={addGuest}>+ добавить гостя</Button>
    </div>
  );
}
