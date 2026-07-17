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

test("ввод характера/привычек/фразы героя сохраняется", () => {
  render(<SongWizardProvider><HeroesScreen /></SongWizardProvider>);
  const traits = screen.getByPlaceholderText(/Какой он|характер/i);
  fireEvent.change(traits, { target: { value: "добрый" } });
  expect((traits as HTMLInputElement).value).toBe("добрый");
  const habits = screen.getByPlaceholderText(/Привычки|любимые дела/i);
  fireEvent.change(habits, { target: { value: "бегает" } });
  expect((habits as HTMLTextAreaElement).value).toBe("бегает");
  const phrase = screen.getByPlaceholderText(/фраза/i);
  fireEvent.change(phrase, { target: { value: "вперёд" } });
  expect((phrase as HTMLInputElement).value).toBe("вперёд");
});
