import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { vi, test, expect, beforeEach } from "vitest";
import * as api from "@/api/studio";
import App from "./App";

/** Вход в раздел «Конкурсы» из мастера песни и выход обратно.
 *
 * Связь легко сломать при правках оболочки: кнопка входа живёт в
 * WizardShell, а переключатель — в App. Тест держит их вместе. */

beforeEach(() => {
  vi.restoreAllMocks();
  window.history.pushState({}, "", "/");
});

test("кнопка открывает конкурсы и уводит из мастера песни", async () => {
  render(<App />);
  await waitFor(() => expect(screen.getByText(/Какое событие/)).toBeInTheDocument());

  fireEvent.click(screen.getByRole("button", { name: /Конкурсы$/ }));

  expect(screen.getByText(/Конкурсы на вечер/)).toBeInTheDocument();
  // Мастер песни скрыт: это отдельный раздел, а не ещё один его шаг.
  expect(screen.queryByText(/Какое событие/)).not.toBeInTheDocument();
});

test("«Назад» возвращает в мастер песни", async () => {
  render(<App />);
  await waitFor(() => expect(screen.getByText(/Какое событие/)).toBeInTheDocument());

  fireEvent.click(screen.getByRole("button", { name: /Конкурсы$/ }));
  fireEvent.click(screen.getByText(/← Назад/));

  expect(screen.getByText(/Какое событие/)).toBeInTheDocument();
});

test("вход в конкурсы не дёргает API песни", async () => {
  const spy = vi.spyOn(api, "createLyrics");
  render(<App />);
  await waitFor(() => expect(screen.getByText(/Какое событие/)).toBeInTheDocument());
  fireEvent.click(screen.getByRole("button", { name: /Конкурсы$/ }));
  expect(spy).not.toHaveBeenCalled();
});
