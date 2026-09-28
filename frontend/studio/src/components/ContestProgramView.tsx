import { programPdfUrl } from "@/api/contests";
import type { ProgramOut, ProgramSlot } from "@/api/contests";
import { Card } from "@/components/ui/card";

/** Показ блока программы. Верстается под чтение С ТЕЛЕФОНА В ЗАЛЕ:
 *
 * ведущий открывает это не за столом с ноутбуком, а стоя с микрофоном в
 * одной руке. Поэтому подводка — самый крупный и заметный блок (её читают
 * вслух почти дословно), а служебное (реквизит, кто судит) идёт мелким
 * под ней. Сворачивать конкурсы в аккордеон нельзя: лишнее касание в
 * момент, когда на тебя смотрят сто человек. */

const KIND_LABEL: Record<string, string> = {
  "разогрев": "разогрев",
  "застольный": "за столом",
  "активный": "активный",
  "финал": "финал",
};

function Slot({ slot }: { slot: ProgramSlot }) {
  const c = slot.contest;
  return (
    <Card className="space-y-3">
      <div className="flex items-baseline justify-between gap-2 flex-wrap">
        <div className="font-display text-lg">
          {slot.position}. {c.title}
        </div>
        <div className="text-xs text-muted shrink-0">
          {slot.minutes} мин · {KIND_LABEL[slot.kind] ?? slot.kind}
        </div>
      </div>

      <div className="text-xs text-muted">Когда: {slot.moment}</div>

      {/* Подводка — главное на экране: её произносят вслух. */}
      <div className="rounded-xl border border-violet/40 bg-violet/10 p-3">
        <div className="text-xs text-muted mb-1">Объявляете так:</div>
        <div className="text-[15px] leading-relaxed">{c.announce}</div>
      </div>

      <div className="text-sm">{c.idea}</div>

      <dl className="grid gap-1.5 text-xs">
        <div className="flex gap-2">
          <dt className="text-muted shrink-0 w-24">Правила</dt>
          <dd>{c.rules}</dd>
        </div>
        <div className="flex gap-2">
          <dt className="text-muted shrink-0 w-24">Кто играет</dt>
          <dd>{c.who_plays}</dd>
        </div>
        <div className="flex gap-2">
          <dt className="text-muted shrink-0 w-24">Реквизит</dt>
          <dd>{c.props.length ? c.props.join(", ") : "не нужен"}</dd>
        </div>
        <div className="flex gap-2">
          <dt className="text-muted shrink-0 w-24">Судит</dt>
          <dd>{c.judging}</dd>
        </div>
        <div className="flex gap-2">
          <dt className="text-muted shrink-0 w-24">Финал</dt>
          <dd>{c.finish}</dd>
        </div>
      </dl>

      {c.personal_hook && (
        <div className="text-xs text-muted border-t border-white/10 pt-2">
          ✨ Про этих людей: {c.personal_hook}
        </div>
      )}
    </Card>
  );
}

export function ContestProgramView({ out, invite }:
  { out: ProgramOut; invite?: string }) {
  const p = out.program;
  if (!p) return (
    <div className="space-y-2">
      <p className="text-red-300">Программа не собралась — попробуйте ещё раз.</p>
      {out.warnings.map((w, i) => (
        <p key={i} className="text-xs text-muted">{w}</p>
      ))}
    </div>
  );

  return (
    <div className="space-y-4">
      <div>
        <h2 className="font-display text-xl mb-1">Программа вечера</h2>
        <p className="text-muted text-sm">{p.event_summary}</p>
        <p className="text-xs text-muted mt-1">
          {p.slots.length} конкурсов · {p.total_minutes} мин всего
        </p>
        {/* Ссылка, а не кнопка с fetch: браузер сам возьмёт имя файла из
            заголовка и не будет держать PDF в памяти телефона. Праздник
            ведут с бумаги — телефон гаснет, руки заняты микрофоном. */}
        <a href={programPdfUrl(out.program_id, invite)}
           className="inline-flex items-center justify-center rounded-xl font-semibold transition h-10 px-4 text-sm bg-gradient-to-r from-violet to-violet-2 text-ink shadow-[0_0_14px_rgba(124,58,237,.45)] hover:opacity-90 mt-3">
          ⬇ Скачать для печати
        </a>
      </div>

      {/* Претензии валидатора не прячем: провал в зале дороже неудобного
          предупреждения на экране. */}
      {out.warnings.length > 0 && (
        <div className="rounded-card border border-yellow-500/40 bg-yellow-500/10 p-3">
          <div className="text-sm font-semibold mb-1">Проверьте сами</div>
          <ul className="text-xs space-y-1">
            {out.warnings.map((w, i) => <li key={i}>— {w}</li>)}
          </ul>
        </div>
      )}

      <div className="space-y-3">
        {p.slots.map((s) => <Slot key={s.position} slot={s} />)}
      </div>

      {p.warnings.length > 0 && (
        <div className="text-xs text-muted space-y-1">
          <div className="font-semibold">Что учесть на площадке:</div>
          {p.warnings.map((w, i) => <div key={i}>— {w}</div>)}
        </div>
      )}
    </div>
  );
}
