import { useCallback, useState } from "react";
import * as contestsApi from "@/api/contests";
import type { ContestBrief, EventId, VenueId } from "@/api/contests";
import { ApiError } from "@/api/studio";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { ContestProgramView } from "@/components/ContestProgramView";
import { AdvisorChat } from "@/components/AdvisorChat";
import { ToastBlockView } from "@/components/ToastBlockView";

/** Раздел «Конкурсы» — самостоятельный вход, не шаг мастера песни.
 *
 * Бриф короткий намеренно: спрашиваем только то, что меняет ВЫБОР
 * конкурса. Повод задаёт запретные темы (на корпоративе нельзя про
 * начальника), площадка — физику (в тесном кафе не побегаешь), возраст —
 * кого можно поднимать со стула, факты — чем конкурс отличается от
 * найденного в интернете за минуту. Всё остальное («сколько столов»,
 * «какая кухня») на конкурсы не влияет и только удлиняет форму. */

const EVENTS: { id: EventId; label: string; hint: string }[] = [
  { id: "wedding", label: "💍 Свадьба", hint: "две родни, часто незнакомы" },
  { id: "birthday", label: "🎂 Юбилей / день рождения", hint: "разброс возрастов" },
  { id: "corporate", label: "🏢 Корпоратив", hint: "коллеги, есть начальник" },
  { id: "anniversary", label: "💞 Годовщина", hint: "история пары" },
  { id: "friends", label: "🥂 Встреча друзей", hint: "все свои" },
];

const VENUES: { id: VenueId; label: string }[] = [
  { id: "banquet_round_tables", label: "Круглые столы" },
  { id: "banquet_long_table", label: "Длинный стол" },
  { id: "restaurant_with_stage", label: "Зал со сценой" },
  { id: "small_cafe", label: "Тесное кафе" },
  { id: "outdoor", label: "Природа / выезд" },
];

export default function ContestsScreen() {
  const [event, setEvent] = useState<EventId | "">("");
  const [venue, setVenue] = useState<VenueId | "">("");
  const [heroes, setHeroes] = useState("");
  const [guestsCount, setGuestsCount] = useState("");
  const [ages, setAges] = useState("");
  const [facts, setFacts] = useState("");
  const [guests, setGuests] = useState("");
  const [taboo, setTaboo] = useState("");
  const [count, setCount] = useState(5);
  const [invite, setInvite] = useState("");

  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [out, setOut] = useState<contestsApi.ProgramOut | null>(null);

  const собрать = useCallback(async () => {
    if (!event) return;
    setLoading(true); setError(null);
    // Строка гостя: «Имя — роль — чем известен». Разделители — тире или
    // запятая: ведущий печатает как привык, а не по нашей форме.
    const разбор = guests.split("\n").map((s) => s.trim()).filter(Boolean)
      .slice(0, 20).map((строка) => {
        const части = строка.split(/\s+[—–-]\s+|,\s*/).map((c) => c.trim());
        return { name: части[0] || "", role: части[1] || "", about: части.slice(2).join(", ") };
      }).filter((g) => g.name);

    const brief: ContestBrief = {
      event,
      venue: venue || null,
      guests_count: guestsCount ? Number(guestsCount) : null,
      heroes: heroes.trim(),
      ages: ages.trim(),
      // Каждая строка — отдельный факт: так ведущий не думает про запятые,
      // а бэк получает список, который обязан использовать целиком.
      facts: facts.split("\n").map((f) => f.trim()).filter(Boolean).slice(0, 12),
      guests: разбор,
      taboo: taboo.trim(),
      count,
    };
    try {
      setOut(await contestsApi.createProgram(brief, invite || undefined));
    } catch (e) {
      if (e instanceof ApiError && e.status === 503)
        setError("Модель занята — попробуйте ещё раз через минуту");
      else if (e instanceof ApiError && e.status === 429)
        setError("На сегодня лимит сборок исчерпан");
      else if (e instanceof ApiError && e.status === 401)
        setError("Нужен доступ: войдите по ссылке из письма или введите код");
      // 403 — не тот тариф или пакет истёк: текст сервера говорит, что делать.
      else if (e instanceof ApiError && e.status === 403) setError(e.message);
      else setError("Не удалось собрать программу");
    } finally { setLoading(false); }
  }, [event, venue, guestsCount, heroes, ages, facts, guests, taboo, count, invite]);

  if (out) return (
    <div className="space-y-4">
      <ContestProgramView out={out} invite={invite || undefined} />
      <div className="border-t border-white/10 pt-4">
        <ToastBlockView programId={out.program_id} invite={invite || undefined}
          initial={out.toasts} initialWarnings={out.toast_warnings} />
      </div>
      <div className="border-t border-white/10 pt-4">
        <AdvisorChat programId={out.program_id} invite={invite || undefined} />
      </div>
      <Button variant="ghost" onClick={() => setOut(null)}>
        ← Собрать другую программу
      </Button>
    </div>
  );

  return (
    <div className="space-y-5">
      <div>
        <h2 className="font-display text-xl mb-1">Конкурсы на вечер</h2>
        <p className="text-muted text-sm">
          Соберём блок программы под ваш праздник: с подводками, хронометражем
          и порядком вечера
        </p>
      </div>

      <div>
        <div className="text-sm font-semibold mb-2">Какой праздник?</div>
        <div className="grid gap-2">
          {EVENTS.map((e) => {
            const sel = event === e.id;
            return (
              <button key={e.id} data-selected={sel}
                onClick={() => setEvent(e.id)}
                className={`text-left rounded-card border p-4 transition ${sel ? "border-violet shadow-[0_0_14px_rgba(124,58,237,.55)] bg-violet/10" : "border-white/10 bg-card"}`}>
                <div className="font-semibold text-sm">{e.label}</div>
                <div className="text-xs text-muted mt-0.5">{e.hint}</div>
              </button>
            );
          })}
        </div>
      </div>

      <div>
        <div className="text-sm font-semibold mb-2">Площадка</div>
        <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
          {VENUES.map((v) => {
            const sel = venue === v.id;
            return (
              <button key={v.id} data-selected={sel}
                onClick={() => setVenue(sel ? "" : v.id)}
                className={`rounded-card border p-3 text-xs transition ${sel ? "border-violet bg-violet/10" : "border-white/10 bg-card"}`}>
                {v.label}
              </button>
            );
          })}
        </div>
        <p className="text-xs text-muted mt-1">
          От неё зависит, что физически можно провести
        </p>
      </div>

      <div className="grid sm:grid-cols-2 gap-3">
        <label className="block">
          <span className="text-sm font-semibold">Герои вечера</span>
          <Input className="mt-1" value={heroes}
            onChange={(e) => setHeroes(e.target.value)}
            placeholder="Ольга, 50 лет" />
        </label>
        <label className="block">
          <span className="text-sm font-semibold">Сколько гостей</span>
          <Input className="mt-1" type="number" min={1} value={guestsCount}
            onChange={(e) => setGuestsCount(e.target.value)}
            placeholder="20" />
        </label>
      </div>

      <label className="block">
        <span className="text-sm font-semibold">Возраст гостей</span>
        <Input className="mt-1" value={ages}
          onChange={(e) => setAges(e.target.value)}
          placeholder="от 7 до 80, много пожилых" />
        <span className="text-xs text-muted">
          Кого нельзя поднимать со стула — это меняет программу
        </span>
      </label>

      <label className="block">
        <span className="text-sm font-semibold">
          Факты о героях и гостях — по одному в строке
        </span>
        <Textarea className="mt-1 min-h-[120px]" value={facts}
          onChange={(e) => setFacts(e.target.value)}
          placeholder={"двадцать лет учитель начальных классов\nвсю жизнь болеет за «Зенит»\nпознакомились в поезде до Адлера"} />
        <span className="text-xs text-muted">
          Главное поле. Без фактов выйдет программа, которую можно провести на
          любом празднике — за такую ведущему не платят
        </span>
      </label>

      <label className="block">
        <span className="text-sm font-semibold">
          Гости поимённо — по одному в строке
        </span>
        <Textarea className="mt-1 min-h-[100px]" value={guests}
          onChange={(e) => setGuests(e.target.value)}
          placeholder={"Артём — сын — владелец автосервиса\nВаря — внучка — пошла в первый класс\nСветлана — жена — любит садоводство"} />
        <span className="text-xs text-muted">
          Кого можно звать в конкурс лично, а не «доброволец от стола».
          Формат: имя — кто — чем известен
        </span>
      </label>

      <label className="block">
        <span className="text-sm font-semibold">Чего не касаться</span>
        <Input className="mt-1" value={taboo}
          onChange={(e) => setTaboo(e.target.value)}
          placeholder="развод дочери, болезнь, сокращения в отделе" />
      </label>

      <div className="grid sm:grid-cols-2 gap-3">
        <label className="block">
          <span className="text-sm font-semibold">Сколько конкурсов</span>
          <Input className="mt-1" type="number" min={3} max={8} value={count}
            onChange={(e) => setCount(Number(e.target.value) || 5)} />
          <span className="text-xs text-muted">
            За вечер гости выдерживают 4–6
          </span>
        </label>
        <label className="block">
          <span className="text-sm font-semibold">Код доступа</span>
          <Input className="mt-1" value={invite} aria-label="Код доступа"
            onChange={(e) => setInvite(e.target.value)}
            placeholder="если вошли не по ссылке из письма" />
        </label>
      </div>

      <Button onClick={() => void собрать()} disabled={loading || !event}>
        {loading ? "Придумываем конкурсы…" : "🎲 Собрать программу"}
      </Button>
      {loading && (
        <p className="text-xs text-muted">
          Обычно занимает {count <= 5 ? "до минуты" : "полторы-две минуты"} —
          модель придумывает каждый конкурс под ваши факты. Не закрывайте
          вкладку.
        </p>
      )}
      {error && <p className="text-red-300 text-sm">{error}</p>}

      <div className="border-t border-white/10 pt-4">
        <AdvisorChat invite={invite || undefined} />
      </div>
    </div>
  );
}
