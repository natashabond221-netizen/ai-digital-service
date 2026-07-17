import { render, screen, fireEvent } from "@testing-library/react";
import { SongWizardProvider, useSongWizard } from "@/state/SongWizardContext";
import ThemeGenreScreen from "./ThemeGenreScreen";
import { test, expect } from "vitest";

function Probe() { const { data } = useSongWizard(); return <span data-testid="g">{data.genre}</span>; }

test("выбор жанра пишет ключ, ввод темы сохраняется", () => {
  render(<SongWizardProvider><ThemeGenreScreen /><Probe /></SongWizardProvider>);
  fireEvent.click(screen.getByText(/Поп/));
  expect(screen.getByTestId("g").textContent).toBe("pop");
  const theme = screen.getByPlaceholderText(/пожелание/i);
  fireEvent.change(theme, { target: { value: "счастья" } });
  expect((theme as HTMLTextAreaElement).value).toBe("счастья");
});
