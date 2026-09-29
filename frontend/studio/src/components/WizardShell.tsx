import { Button } from "@/components/ui/button";
import type { ReactNode } from "react";

export function WizardShell({ step, totalSteps, onBack, onNext, canNext, onHistory, onContests, children }: {
  step: number; totalSteps: number; onBack?: () => void; onNext?: () => void; canNext: boolean; onHistory?: () => void; onContests?: () => void; children: ReactNode;
}) {
  return (
    <div className="max-w-2xl mx-auto p-4 sm:p-6">
      {(onHistory || onContests) && (
        <div className="flex justify-end gap-2 mb-2">
          {onContests && (
            <Button variant="ghost" onClick={onContests}>🎲 Конкурсы</Button>
          )}
          {onHistory && (
            <Button variant="ghost" onClick={onHistory}>🎵 Мои песни</Button>
          )}
        </div>
      )}
      <div className="flex gap-1.5 mb-6">
        {Array.from({ length: totalSteps }).map((_, i) => (
          <div key={i} className={`h-1.5 flex-1 rounded-full ${i < step ? "bg-gradient-to-r from-violet to-violet-2 shadow-[0_0_10px_rgba(124,58,237,.55)]" : "bg-white/10"}`} />
        ))}
      </div>
      {children}
      <div className="flex justify-between mt-6">
        <Button variant="ghost" onClick={onBack} disabled={!onBack}>Назад</Button>
        <Button onClick={onNext} disabled={!canNext}>Далее →</Button>
      </div>
    </div>
  );
}
