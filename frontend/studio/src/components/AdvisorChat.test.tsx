import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { vi, test, expect, beforeEach } from "vitest";
import * as api from "@/api/contests";
import { ApiError } from "@/api/studio";
import { AdvisorChat } from "./AdvisorChat";

beforeEach(() => vi.restoreAllMocks());

test("вопрос уходит вместе с историей переписки", async () => {
  const spy = vi.spyOn(api, "askAdvisor")
    .mockResolvedValueOnce("Дайте застольный")
    .mockResolvedValueOnce("Например, викторину");
  render(<AdvisorChat />);

  fireEvent.change(screen.getByLabelText("Вопрос помощнику"), {
    target: { value: "гости устали" },
  });
  fireEvent.click(screen.getByText("Спросить"));
  await waitFor(() => expect(screen.getByText("Дайте застольный")).toBeInTheDocument());

  fireEvent.change(screen.getByLabelText("Вопрос помощнику"), {
    target: { value: "какой именно?" },
  });
  fireEvent.click(screen.getByText("Спросить"));
  await waitFor(() => expect(spy).toHaveBeenCalledTimes(2));

  // Без истории помощник переспрашивал бы то, что уже обсудили.
  expect(spy.mock.calls[1][0]).toEqual([
    { role: "user", content: "гости устали" },
    { role: "assistant", content: "Дайте застольный" },
    { role: "user", content: "какой именно?" },
  ]);
});

test("с программой идентификатор уезжает на сервер", async () => {
  const spy = vi.spyOn(api, "askAdvisor").mockResolvedValue("совет");
  render(<AdvisorChat programId="p1" invite="letmein" />);
  fireEvent.change(screen.getByLabelText("Вопрос помощнику"), {
    target: { value: "замени второй" },
  });
  fireEvent.click(screen.getByText("Спросить"));
  await waitFor(() => expect(spy).toHaveBeenCalled());
  // Без него помощник не увидит конкурсы и не сможет править номер.
  expect(spy.mock.calls[0][1]).toEqual({ programId: "p1", invite: "letmein" });
});

test("подсказки разные в двух режимах", () => {
  const { unmount } = render(<AdvisorChat />);
  expect(screen.getByText(/Никто не идёт участвовать/)).toBeInTheDocument();
  unmount();

  render(<AdvisorChat programId="p1" />);
  // С программой подсказки про правку конкретных конкурсов.
  expect(screen.getByText(/Замени третий конкурс/)).toBeInTheDocument();
});

test("клик по подсказке сразу спрашивает", async () => {
  const spy = vi.spyOn(api, "askAdvisor").mockResolvedValue("ответ");
  render(<AdvisorChat />);
  fireEvent.click(screen.getByText(/Как объявить конкурс/));
  await waitFor(() => expect(spy).toHaveBeenCalled());
  expect(spy.mock.calls[0][0][0].content).toMatch(/Как объявить конкурс/);
});

test("Enter отправляет, Shift+Enter переносит строку", async () => {
  const spy = vi.spyOn(api, "askAdvisor").mockResolvedValue("ответ");
  render(<AdvisorChat />);
  const поле = screen.getByLabelText("Вопрос помощнику");

  fireEvent.change(поле, { target: { value: "перенос" } });
  fireEvent.keyDown(поле, { key: "Enter", shiftKey: true });
  expect(spy).not.toHaveBeenCalled();

  fireEvent.keyDown(поле, { key: "Enter" });
  await waitFor(() => expect(spy).toHaveBeenCalled());
});

test("пустой вопрос не отправляется", () => {
  const spy = vi.spyOn(api, "askAdvisor");
  render(<AdvisorChat />);
  fireEvent.change(screen.getByLabelText("Вопрос помощнику"), {
    target: { value: "   " },
  });
  fireEvent.keyDown(screen.getByLabelText("Вопрос помощнику"), { key: "Enter" });
  // Пустой запрос жёг бы токены впустую.
  expect(spy).not.toHaveBeenCalled();
});

test("503 объясняет, что делать", async () => {
  vi.spyOn(api, "askAdvisor").mockRejectedValue(new ApiError(503, "down"));
  render(<AdvisorChat />);
  fireEvent.change(screen.getByLabelText("Вопрос помощнику"), {
    target: { value: "вопрос" },
  });
  fireEvent.click(screen.getByText("Спросить"));
  await waitFor(() =>
    expect(screen.getByText(/Модель занята/)).toBeInTheDocument());
});

test("вопрос виден в переписке сразу, не дожидаясь ответа", async () => {
  vi.spyOn(api, "askAdvisor").mockResolvedValue("ответ");
  render(<AdvisorChat />);
  fireEvent.change(screen.getByLabelText("Вопрос помощнику"), {
    target: { value: "мой вопрос" },
  });
  fireEvent.click(screen.getByText("Спросить"));
  // Иначе кажется, что нажатие не сработало.
  expect(screen.getByText("мой вопрос")).toBeInTheDocument();
});
