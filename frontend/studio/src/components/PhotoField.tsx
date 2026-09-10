import { useState } from "react";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { uploadPhoto, ApiError, type PhotoRef } from "@/api/studio";

/**
 * Поле выбора фото человека: грузит снимок сразу и отдаёт путь с подписью.
 *
 * Общий компонент для карточек героя и гостя: логика одна, а расходиться
 * ей нельзя — отказ сервера, ожидание и подпись должны вести себя
 * одинаково в обеих карточках.
 *
 * Фото уходит на сервер сразу при выборе, а не при отправке формы: так
 * человек узнаёт об отказе (формат, размер) там же, где выбрал файл, а не
 * через три экрана на запуске клипа.
 */
export function PhotoField({ label, value, onChange }: {
  label: string;
  value?: PhotoRef | null;
  onChange: (ref: PhotoRef | null) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function pick(file: File | null) {
    if (!file) { onChange(null); return; }
    setError(null);
    setBusy(true);
    try {
      const out = await uploadPhoto(file);
      onChange({ photo_path: out.photo_path, photo_sig: out.photo_sig });
    } catch (err) {
      // Причина отказа приходит с бэка готовым текстом для человека
      // («формат HEIC не подходит»): своих формулировок не сочиняем.
      setError(err instanceof ApiError ? err.message : "Не удалось загрузить фото");
      onChange(null);
    } finally { setBusy(false); }
  }

  return (
    <div className="space-y-1">
      <span className="text-sm">{label}</span>
      {/* Без capture: атрибут заставлял телефон открывать ФРОНТАЛЬНУЮ
          камеру сразу и не давал выбрать снимок из галереи — жалоба
          Михаила 23.08. Готовое фото из галереи здесь основной сценарий,
          а селфи-камерой гостя напротив снять и вовсе нельзя. */}
      <Input type="file" accept="image/*" aria-label={label} disabled={busy}
             onChange={(e) => void pick(e.target.files?.[0] ?? null)} />
      {busy && <p className="text-muted text-xs">Загружаю фото…</p>}
      {value?.photo_path && !busy && (
        <div className="flex gap-2 items-center">
          <span className="text-muted text-xs">✓ фото загружено</span>
          <Button variant="ghost" size="sm" aria-label={`Убрать фото: ${label}`}
                  onClick={() => onChange(null)}>Убрать фото</Button>
        </div>
      )}
      {error && <p className="text-red-300 text-xs">{error}</p>}
    </div>
  );
}
