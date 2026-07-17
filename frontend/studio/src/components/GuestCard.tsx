import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import type { Guest } from "@/api/studio";

export function GuestCard({ guest, index, onChange, onRemove }: {
  guest: Guest; index: number; onChange: (patch: Partial<Guest>) => void; onRemove: () => void;
}) {
  return (
    <div className="flex gap-2 items-center">
      <Input placeholder={`Имя гостя ${index + 1}`} value={guest.name} onChange={(e) => onChange({ name: e.target.value })} />
      <Button variant="ghost" size="sm" onClick={onRemove}>✕</Button>
    </div>
  );
}
