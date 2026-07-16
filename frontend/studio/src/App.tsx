import { useEffect, useState } from "react";
import { SongWizardProvider, useSongWizard } from "@/state/SongWizardContext";
import { WizardShell } from "@/components/WizardShell";
import EventScreen from "@/screens/EventScreen";
import HeroesScreen from "@/screens/HeroesScreen";
import GuestsScreen from "@/screens/GuestsScreen";
import ThemeGenreScreen from "@/screens/ThemeGenreScreen";
import LyricsScreen from "@/screens/LyricsScreen";
import GenerateScreen from "@/screens/GenerateScreen";
import * as studioApi from "@/api/studio";

function Wizard() {
  const { step, setStep, canProceed, setField } = useSongWizard();
  const [ready, setReady] = useState(false);

  useEffect(() => {
    const m = window.location.pathname.match(/^\/song\/([^/]+)$/);
    if (!m) { setReady(true); return; }
    void (async () => {
      try {
        const d = await studioApi.getDraft(m[1]);
        setField("draftId", d.draft_id);
        setField("lyrics", d.lyrics ?? undefined);
        setStep(6); // GenerateScreen сам покажет плеер (track_path) или переподключит SSE
      } catch { /* невалидная ссылка → обычный wizard */ }
      finally { setReady(true); }
    })();
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  if (!ready) return <div className="text-center py-10 text-muted">Загрузка…</div>;

  return (
    <WizardShell step={step} totalSteps={6}
      onBack={step > 1 ? () => setStep(step - 1) : undefined}
      onNext={() => setStep(step + 1)} canNext={canProceed(step)}>
      {step === 1 && <EventScreen />}
      {step === 2 && <HeroesScreen />}
      {step === 3 && <GuestsScreen />}
      {step === 4 && <ThemeGenreScreen />}
      {step === 5 && <LyricsScreen />}
      {step === 6 && <GenerateScreen />}
    </WizardShell>
  );
}

export default function App() {
  return <SongWizardProvider><Wizard /></SongWizardProvider>;
}
