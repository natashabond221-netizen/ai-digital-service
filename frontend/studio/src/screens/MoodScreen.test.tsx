import { render, screen, fireEvent, renderHook } from "@testing-library/react";
import { SongWizardProvider, useSongWizard } from "@/state/SongWizardContext";
import MoodScreen from "./MoodScreen";
import { test, expect } from "vitest";

function Probe() {
  const { data } = useSongWizard();
  return (
    <>
      <span data-testid="mood">{data.mood}</span>
      <span data-testid="moodId">{data.moodId}</span>
    </>
  );
}

test("клик по плитке пишет в data.mood СЛОВО, а не id", () => {
  render(<SongWizardProvider><MoodScreen /><Probe /></SongWizardProvider>);
  fireEvent.click(screen.getByText(/юмористическая/));
  expect(screen.getByTestId("mood").textContent).toBe("юмористическая");
  expect(screen.getByTestId("moodId").textContent).toBe("humor");
});

test("шаг можно пропустить: настроение необязательно", () => {
  // Валидатор бэка `_heroes_or_feeling` требует либо героя с именем, либо
  // mood/about — герой впереди, так что пустое настроение песню не ломает.
  const { result } = renderHook(() => useSongWizard(), {
    wrapper: ({ children }) => <SongWizardProvider>{children}</SongWizardProvider>,
  });
  expect(result.current.canProceed("mood")).toBe(true);
});
