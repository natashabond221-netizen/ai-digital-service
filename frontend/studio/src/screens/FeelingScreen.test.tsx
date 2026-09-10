import { render, screen, fireEvent, renderHook, act } from "@testing-library/react";
import { SongWizardProvider, useSongWizard } from "@/state/SongWizardContext";
import FeelingScreen from "./FeelingScreen";
import { test, expect } from "vitest";

function Probe() {
  const { data } = useSongWizard();
  return (
    <>
      <div data-testid="about">{data.about}</div>
      <div data-testid="mood">{data.mood}</div>
    </>
  );
}

test("три поля feeling; ввод в «О чём песня» пишет data.about", () => {
  render(
    <SongWizardProvider>
      <FeelingScreen />
      <Probe />
    </SongWizardProvider>,
  );
  expect(screen.getByText("Настроение")).toBeTruthy();
  expect(screen.getByText("О чём песня")).toBeTruthy();      // label (h2 — «О чём песня?»)
  expect(screen.getByText(/Что было особенного/)).toBeTruthy();

  const about = screen.getByPlaceholderText(/про любимый город/);
  fireEvent.change(about, { target: { value: "про осень" } });
  expect(screen.getByTestId("about").textContent).toBe("про осень");
});


test("плитка подставляет настроение в поле, ручная правка не затирается", () => {
  render(
    <SongWizardProvider>
      <FeelingScreen />
      <Probe />
    </SongWizardProvider>,
  );
  fireEvent.click(screen.getByText(/душевная/));
  const mood = screen.getByPlaceholderText(/радостное/) as HTMLTextAreaElement;
  expect(mood.value).toBe("душевная");

  // Плитка задаёт основу, текст уточняет: дописанное не должно исчезать.
  fireEvent.change(mood, { target: { value: "душевная, с ноткой грусти" } });
  expect(screen.getByTestId("mood").textContent).toBe("душевная, с ноткой грусти");
});


test("на экране есть карточка человека с фото — клип из мест бывает с лицом", () => {
  render(<SongWizardProvider><FeelingScreen /><Probe /></SongWizardProvider>);
  expect(screen.getByLabelText(/Фото героя 1/)).toBeInTheDocument();
});

test("карточка человека необязательна: песня о настроении бывает без лиц", () => {
  const { result } = renderHook(() => useSongWizard(), {
    wrapper: ({ children }) => <SongWizardProvider>{children}</SongWizardProvider>,
  });
  act(() => result.current.setField("eventId", "custom"));
  act(() => result.current.setField("about", "про осень"));
  expect(result.current.canProceed("feeling")).toBe(true);
});
