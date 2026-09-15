import { useState } from "react";
import * as studioApi from "@/api/studio";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

/** Обложка релиза для дистрибуции — кнопка на готовой песне.
 *
 * Дистрибьютор (Яндекс.Музыка, ВК, МТС) не примет релиз без обложки, и
 * человек с готовой песней упирается в стену на последнем шаге.
 *
 * Текст по умолчанию ВЫКЛЮЧЕН: правила площадок его не требуют, а чистая
 * картинка проходит всегда. Включённый рисуется на сервере шрифтом —
 * генеративная модель пишет кириллицу с ошибками, а правила требуют
 * точного совпадения с названием релиза.
 */
export function CoverMaker({ draftId, songTitle }: {
  draftId: string;
  songTitle?: string | null;
}) {
  const [cover, setCover] = useState<studioApi.Cover | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [withText, setWithText] = useState(false);
  const [title, setTitle] = useState(songTitle ?? "");
  const [artist, setArtist] = useState("");

  const make = async () => {
    setBusy(true);
    setError("");
    try {
      setCover(await studioApi.makeCover(draftId,
        withText ? { title, artist } : {}));
    } catch (e) {
      setError(e instanceof studioApi.ApiError ? e.message : "Не получилось");
    } finally {
      setBusy(false);
    }
  };

  if (cover) {
    const url = studioApi.mediaUrl(cover.cover_path);
    return (
      <div className="rounded-card border border-white/10 bg-card p-3 mt-2">
        <div className="font-semibold mb-2">Обложка готова</div>
        <img src={url} alt="Обложка релиза" className="w-full rounded-card" />
        <p className="text-xs text-muted mt-2">
          {cover.width}×{cover.height}, JPG — годится для загрузки
          дистрибьютору
        </p>
        {/* download не ставим: файл на другом домене (api.*), и атрибут
            молча превращается в обычный переход — та же грабля, что у
            клипа в HistoryScreen. Открывается в новой вкладке, оттуда
            сохраняется штатно. */}
        <a href={url} target="_blank" rel="noreferrer" className="block mt-2">
          <Button variant="ghost" className="w-full">⬇ Открыть обложку</Button>
        </a>
      </div>
    );
  }

  return (
    <div className="rounded-card border border-white/10 bg-card p-3 mt-2">
      <div className="font-semibold">Обложка для площадок</div>
      <p className="text-sm text-muted mt-1">
        Дистрибьютор не примет релиз без обложки. Сделаем квадратную
        картинку по требованиям Яндекс.Музыки, ВК и МТС.
      </p>

      <label className="flex items-center gap-2 mt-3 text-sm">
        <input type="checkbox" checked={withText}
          onChange={(e) => setWithText(e.target.checked)} />
        Добавить название и имя артиста
      </label>
      {withText && (
        <div className="space-y-2 mt-2">
          <Input maxLength={80} placeholder="Название релиза"
            aria-label="Название релиза"
            value={title} onChange={(e) => setTitle(e.target.value)} />
          <Input maxLength={80} placeholder="Имя артиста"
            aria-label="Имя артиста"
            value={artist} onChange={(e) => setArtist(e.target.value)} />
          <p className="text-xs text-muted">
            Площадки требуют, чтобы надпись слово в слово совпадала с
            названием релиза у дистрибьютора
          </p>
        </div>
      )}

      {/* Цену человек видит ДО траты — правило действует и на четырёх
          кредитах, не только на дорогом клипе. */}
      <p className="text-xs text-muted mt-3">
        Стоимость — {studioApi.COVER_COST_CREDITS} кредита (≈2 ₽)
      </p>
      {error && <p className="text-sm text-red-400 mt-2">{error}</p>}
      <Button className="w-full mt-2" disabled={busy} onClick={make}>
        {busy ? "Рисуем…" : "🎨 Сделать обложку"}
      </Button>
    </div>
  );
}
