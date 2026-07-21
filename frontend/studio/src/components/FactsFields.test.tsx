import { render, screen, fireEvent } from "@testing-library/react";
import { SongWizardProvider, useSongWizard } from "@/state/SongWizardContext";
import { FactsFields } from "./FactsFields";
import { test, expect } from "vitest";

function Probe() {
  const { data } = useSongWizard();
  return <span data-testid="facts">{JSON.stringify(data.facts)}</span>;
}

function setup() {
  render(<SongWizardProvider><FactsFields /><Probe /></SongWizardProvider>);
}

test("первое поле факта показано сразу и ввод сохраняется", () => {
  setup();
  const input = screen.getByPlaceholderText(/познакомились на Алтае/i);
  fireEvent.change(input, { target: { value: "собака Байкал" } });
  expect(screen.getByTestId("facts").textContent).toBe('["собака Байкал"]');
});

test("кнопка добавляет поле", () => {
  setup();
  fireEvent.click(screen.getByText(/добавить факт/i));
  expect(screen.getAllByPlaceholderText(/познакомились на Алтае/i)).toHaveLength(2);
});

test("больше 7 полей не добавить — кнопка исчезает", () => {
  setup();
  for (let i = 0; i < 6; i++) fireEvent.click(screen.getByText(/добавить факт/i));
  expect(screen.getAllByPlaceholderText(/познакомились на Алтае/i)).toHaveLength(7);
  expect(screen.queryByText(/добавить факт/i)).toBeNull();
});

test("поле факта ограничено по длине", () => {
  setup();
  const input = screen.getByPlaceholderText(/познакомились на Алтае/i) as HTMLInputElement;
  expect(input.maxLength).toBe(120);
});

test("пустые факты не попадают в состояние при удалении поля", () => {
  setup();
  fireEvent.click(screen.getByText(/добавить факт/i));
  const inputs = screen.getAllByPlaceholderText(/познакомились на Алтае/i);
  fireEvent.change(inputs[0], { target: { value: "первый" } });
  fireEvent.change(inputs[1], { target: { value: "второй" } });
  fireEvent.click(screen.getAllByLabelText(/удалить факт/i)[0]);
  expect(screen.getByTestId("facts").textContent).toBe('["второй"]');
});
