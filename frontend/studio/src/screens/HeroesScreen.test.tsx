import { render, screen, fireEvent } from "@testing-library/react";
import { SongWizardProvider } from "@/state/SongWizardContext";
import HeroesScreen from "./HeroesScreen";
import { test, expect } from "vitest";

test("ввод имени героя сохраняется + добавление второго", () => {
  render(<SongWizardProvider><HeroesScreen /></SongWizardProvider>);
  const nameInput = screen.getAllByPlaceholderText(/Имя героя/)[0];
  fireEvent.change(nameInput, { target: { value: "Анна" } });
  expect((nameInput as HTMLInputElement).value).toBe("Анна");
  fireEvent.click(screen.getByText(/добавить героя/));
  expect(screen.getAllByPlaceholderText(/Имя героя/).length).toBe(2);
});
