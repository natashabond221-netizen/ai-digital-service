import { SongWizardProvider, useSongWizard } from "@/state/SongWizardContext";
import { WizardShell } from "@/components/WizardShell";
import EventScreen from "@/screens/EventScreen";

function Wizard() {
  const { step, setStep, canProceed } = useSongWizard();
  return (
    <WizardShell step={step} totalSteps={6}
      onBack={step > 1 ? () => setStep(step - 1) : undefined}
      onNext={() => setStep(step + 1)} canNext={canProceed(step)}>
      {step === 1 && <EventScreen />}
    </WizardShell>
  );
}

export default function App() {
  return <SongWizardProvider><Wizard /></SongWizardProvider>;
}
