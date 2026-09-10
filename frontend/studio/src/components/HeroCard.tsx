import { useState } from "react";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Button } from "@/components/ui/button";
import { PhotoField } from "@/components/PhotoField";
import { describePhoto, type Hero, type PhotoRef } from "@/api/studio";

export function HeroCard({ hero, index, mood = "", onChange, onRemove, clipFull = false }: {
  hero: Hero; index: number; mood?: string;
  onChange: (patch: Partial<Hero>) => void; onRemove?: () => void;
  /** Потолок лиц клипа выбран — новую отметку «в клип» ставить некуда. */
  clipFull?: boolean;
}) {
  const [portraitBusy, setPortraitBusy] = useState(false);
  const [portraitError, setPortraitError] = useState(false);
  const photo: PhotoRef | null = hero.photo_path && hero.photo_sig
    ? { photo_path: hero.photo_path, photo_sig: hero.photo_sig } : null;

  /** Просит у сервера впечатление о характере по фото — в поле «биография». */
  async function describe() {
    if (!photo) return;
    setPortraitError(false);
    setPortraitBusy(true);
    try {
      const bio = await describePhoto(photo, mood);
      // Пустая строка — законный ответ (vision не сработал): молча не
      // затираем то, что человек написал руками.
      if (bio) onChange({ bio });
      else setPortraitError(true);
    } catch { setPortraitError(true); }
    finally { setPortraitBusy(false); }
  }

  return (
    <div className="rounded-card border border-white/10 bg-card p-4 space-y-2">
      <div className="flex gap-2">
        <Input placeholder={`Имя героя ${index + 1}`} value={hero.name} onChange={(e) => onChange({ name: e.target.value })} />
        <Input placeholder="Фамилия (опц.)" value={hero.surname ?? ""} onChange={(e) => onChange({ surname: e.target.value })} />
      </div>
      <PhotoField label={`Фото героя ${index + 1}`} value={photo}
                  onChange={(ref) => onChange(ref
                    ? { photo_path: ref.photo_path, photo_sig: ref.photo_sig }
                    // Фото убрали — отметку «в клип» снимаем вместе с ним:
                    // брать в клип нечего.
                    : { photo_path: null, photo_sig: null, in_clip: false })} />
      <label className="flex gap-2 items-center text-sm">
        <input type="checkbox" checked={!!hero.in_clip} aria-label="Взять в клип"
               disabled={!photo || (clipFull && !hero.in_clip)}
               onChange={(e) => onChange({ in_clip: e.target.checked })} />
        <span className="text-muted">Взять в клип</span>
      </label>
      <Input placeholder="Какой он? (характер, качества)" value={hero.traits ?? ""} onChange={(e) => onChange({ traits: e.target.value })} />
      <Textarea placeholder="Пара слов о человеке (можно описать по фото)" value={hero.bio ?? ""} onChange={(e) => onChange({ bio: e.target.value })} />
      {photo && (
        <div className="flex gap-2 items-center">
          <Button variant="ghost" size="sm" disabled={portraitBusy} onClick={() => void describe()}>
            ✨ Описать по фото
          </Button>
          {portraitBusy && <span className="text-muted text-xs">Смотрю на фото…</span>}
          {portraitError && <span className="text-muted text-xs">Не получилось — впишите руками</span>}
        </div>
      )}
      <Textarea placeholder="Привычки, любимые дела" value={hero.habits ?? ""} onChange={(e) => onChange({ habits: e.target.value })} />
      <Input placeholder="Коронная фраза (что вечно говорит)" value={hero.phrase ?? ""} onChange={(e) => onChange({ phrase: e.target.value })} />
      {onRemove && <Button variant="ghost" size="sm" onClick={onRemove}>Убрать</Button>}
    </div>
  );
}
