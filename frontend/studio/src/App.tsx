import { useEffect, useState } from "react";
import { SongWizardProvider, useSongWizard } from "@/state/SongWizardContext";
import { WizardShell } from "@/components/WizardShell";
import EventScreen from "@/screens/EventScreen";
import MoodScreen from "@/screens/MoodScreen";
import HeroesScreen from "@/screens/HeroesScreen";
import GuestsScreen from "@/screens/GuestsScreen";
import FeelingScreen from "@/screens/FeelingScreen";
import ThemeGenreScreen from "@/screens/ThemeGenreScreen";
import LyricsScreen from "@/screens/LyricsScreen";
import GenerateScreen from "@/screens/GenerateScreen";
import HistoryScreen from "@/screens/HistoryScreen";
import ContestsScreen from "@/screens/ContestsScreen";
import { Button } from "@/components/ui/button";
import * as studioApi from "@/api/studio";
import { songIdFromPath } from "@/lib/basePath";
import { reportFirstLogin } from "@/lib/firstLogin";

const CONTEST_TARIFFS = ["host", "owner"];

function Wizard() {
  const { step, setStep, canProceed, setField, route } = useSongWizard();
  const [ready, setReady] = useState(false);
  const [showHistory, setShowHistory] = useState(false);
  // Конкурсы — самостоятельный раздел, а не шаг мастера песни:
  // ведущий приходит за ними, не покупая песню. Поэтому свой
  // переключатель и свой контейнер, как у «Моих песен».
  const [showContests, setShowContests] = useState(false);
  // Конкурсы — только пакету ведущих и владельцу (решение 02.10.2026);
  // остальным сервер всё равно ответит 403, кнопку не показываем.
  const [tariff, setTariff] = useState("");

  useEffect(() => {
    reportFirstLogin();
    void studioApi.getTariff().then(setTariff);
    const songId = songIdFromPath(window.location.pathname);
    if (!songId) { setReady(true); return; }
    void (async () => {
      try {
        const d = await studioApi.getDraft(songId);
        setField("draftId", d.draft_id);
        setField("lyrics", d.lyrics ?? undefined);
        // event обязателен: по нему ClipScreen решает, показывать ли поля
        // мест и требовать ли фото героя. Без него песня, открытая из
        // истории, уходила в клип с пустым поводом — режим определялся
        // неверно, и «что у тебя на душе» вело себя как поздравление.
        setField("event", d.event);
        // Карточки людей — вместе с поводом: в них лежат фото с подписью,
        // без которых форма клипа не найдёт ни одного лица (песня, открытая
        // из истории, уходила бы в клип пустой).
        setField("heroes", d.heroes ?? []);
        setField("guests", d.guests ?? []);
        // deep-link ведёт на экран generate (последний шаг маршрута), не на жёсткий номер
        setStep(route.indexOf("generate") + 1);
      } catch { /* невалидная ссылка → обычный wizard */ }
      finally { setReady(true); }
    })();
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  if (!ready) return <div className="text-center py-10 text-muted">Загрузка…</div>;

  if (showContests) return (
    <div className="max-w-2xl mx-auto p-4 sm:p-6 space-y-4">
      <Button variant="ghost" onClick={() => setShowContests(false)}>← Назад</Button>
      <ContestsScreen />
    </div>
  );

  if (showHistory) return (
    <div className="max-w-2xl mx-auto p-4 sm:p-6 space-y-4">
      <Button variant="ghost" onClick={() => setShowHistory(false)}>← Назад</Button>
      <HistoryScreen />
    </div>
  );

  const current = route[step - 1];

  return (
    <WizardShell step={step} totalSteps={route.length}
      onBack={step > 1 ? () => setStep(step - 1) : undefined}
      onNext={() => setStep(step + 1)} canNext={canProceed(current)}
      onHistory={() => setShowHistory(true)}
      onContests={CONTEST_TARIFFS.includes(tariff)
        ? () => setShowContests(true) : undefined}>
      {current === "event" && <EventScreen />}
      {current === "mood" && <MoodScreen />}
      {current === "heroes" && <HeroesScreen />}
      {current === "guests" && <GuestsScreen />}
      {current === "feeling" && <FeelingScreen />}
      {current === "theme" && <ThemeGenreScreen />}
      {current === "lyrics" && <LyricsScreen />}
      {current === "generate" && <GenerateScreen />}
    </WizardShell>
  );
}

export default function App() {
  return <SongWizardProvider><Wizard /></SongWizardProvider>;
}
