import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { vi, test, expect, beforeEach } from "vitest";
import * as api from "@/api/contests";
import { ApiError } from "@/api/studio";
import ContestsScreen from "./ContestsScreen";

beforeEach(() => vi.restoreAllMocks());

function _программа(warnings: string[] = []): api.ProgramOut {
  return {
    program_id: "p1",
    program: {
      event_summary: "Юбилей Ольги, 20 гостей",
      total_minutes: 21,
      warnings: ["на природе бумага улетает"],
      slots: [{
        position: 1, moment: "после первого тоста", minutes: 7,
        kind: "застольный",
        contest: {
          title: "Кто лучше знает Ольгу",
          idea: "Ведущий задаёт вопросы, гости отвечают с места.",
          who_plays: "все за столом",
          props: [],
          announce: "Друзья, двадцать лет Ольга учит чужих детей — а как хорошо её знаете вы?",
          rules: "Кто первый крикнул верный ответ, забрал балл.",
          judging: "Ольга подтверждает",
          finish: "Победителю первый тост",
          personal_hook: "Ольга двадцать лет учитель начальных классов",
        },
      }],
    },
    warnings,
  };
}

test("без выбранного праздника собрать нельзя", () => {
  const spy = vi.spyOn(api, "createProgram");
  render(<ContestsScreen />);
  fireEvent.click(screen.getByText(/Собрать программу/));
  expect(spy).not.toHaveBeenCalled();
});

test("факты уезжают списком: строка = отдельный факт", async () => {
  const spy = vi.spyOn(api, "createProgram").mockResolvedValue(_программа());
  render(<ContestsScreen />);
  fireEvent.click(screen.getByText(/Юбилей/));
  fireEvent.change(screen.getByPlaceholderText(/учитель начальных классов/), {
    target: { value: "учитель 20 лет\n\nболеет за «Зенит»\n  " },
  });
  fireEvent.click(screen.getByText(/Собрать программу/));
  await waitFor(() => expect(spy).toHaveBeenCalled());
  // Пустые строки и пробелы отброшены — бэк обязан использовать каждый факт,
  // и пустой факт в списке заставил бы модель выдумывать.
  expect(spy.mock.calls[0][0].facts).toEqual(["учитель 20 лет", "болеет за «Зенит»"]);
});

test("повод уезжает идентификатором, а не подписью кнопки", async () => {
  const spy = vi.spyOn(api, "createProgram").mockResolvedValue(_программа());
  render(<ContestsScreen />);
  fireEvent.click(screen.getByText(/Корпоратив/));
  fireEvent.click(screen.getByText(/Собрать программу/));
  await waitFor(() => expect(spy).toHaveBeenCalled());
  // По event бэк выбирает запретные темы: на корпоративе нельзя про
  // начальника. Подпись кнопки для этого не годится.
  expect(spy.mock.calls[0][0].event).toBe("corporate");
});

test("площадка снимается повторным кликом", async () => {
  const spy = vi.spyOn(api, "createProgram").mockResolvedValue(_программа());
  render(<ContestsScreen />);
  fireEvent.click(screen.getByText(/Свадьба/));
  fireEvent.click(screen.getByText("Тесное кафе"));
  fireEvent.click(screen.getByText("Тесное кафе"));
  fireEvent.click(screen.getByText(/Собрать программу/));
  await waitFor(() => expect(spy).toHaveBeenCalled());
  expect(spy.mock.calls[0][0].venue).toBeNull();
});

test("готовая программа показывает подводку", async () => {
  vi.spyOn(api, "createProgram").mockResolvedValue(_программа());
  render(<ContestsScreen />);
  fireEvent.click(screen.getByText(/Юбилей/));
  fireEvent.click(screen.getByText(/Собрать программу/));
  await waitFor(() =>
    expect(screen.getByText(/как хорошо её знаете вы/)).toBeInTheDocument());
  expect(screen.getByText(/Кто лучше знает Ольгу/)).toBeInTheDocument();
});

test("претензии валидатора видны ведущему, а не спрятаны", async () => {
  vi.spyOn(api, "createProgram")
    .mockResolvedValue(_программа(["конкурс 2: personal_hook пуст"]));
  render(<ContestsScreen />);
  fireEvent.click(screen.getByText(/Юбилей/));
  fireEvent.click(screen.getByText(/Собрать программу/));
  // Провал в зале дороже неудобного предупреждения на экране.
  await waitFor(() =>
    expect(screen.getByText(/Проверьте сами/)).toBeInTheDocument());
  expect(screen.getByText(/personal_hook пуст/)).toBeInTheDocument();
});

test("503 объясняет, что делать", async () => {
  vi.spyOn(api, "createProgram")
    .mockRejectedValue(new ApiError(503, "LLM down"));
  render(<ContestsScreen />);
  fireEvent.click(screen.getByText(/Юбилей/));
  fireEvent.click(screen.getByText(/Собрать программу/));
  await waitFor(() =>
    expect(screen.getByText(/Модель занята/)).toBeInTheDocument());
});

test("429 не выглядит поломкой", async () => {
  vi.spyOn(api, "createProgram")
    .mockRejectedValue(new ApiError(429, "лимит"));
  render(<ContestsScreen />);
  fireEvent.click(screen.getByText(/Юбилей/));
  fireEvent.click(screen.getByText(/Собрать программу/));
  await waitFor(() =>
    expect(screen.getByText(/лимит сборок исчерпан/)).toBeInTheDocument());
});

test("401 подсказывает про доступ, а не «что-то сломалось»", async () => {
  vi.spyOn(api, "createProgram")
    .mockRejectedValue(new ApiError(401, "нет доступа"));
  render(<ContestsScreen />);
  fireEvent.click(screen.getByText(/Юбилей/));
  fireEvent.click(screen.getByText(/Собрать программу/));
  await waitFor(() =>
    expect(screen.getByText(/Нужен доступ/)).toBeInTheDocument());
});

test("пустая программа не роняет экран", async () => {
  vi.spyOn(api, "createProgram").mockResolvedValue({
    program_id: "p2", program: null, warnings: ["три попытки не помогли"],
  });
  render(<ContestsScreen />);
  fireEvent.click(screen.getByText(/Юбилей/));
  fireEvent.click(screen.getByText(/Собрать программу/));
  await waitFor(() =>
    expect(screen.getByText(/Программа не собралась/)).toBeInTheDocument());
});

test("кнопка печати ведёт на PDF собранной программы", async () => {
  vi.spyOn(api, "createProgram").mockResolvedValue(_программа());
  render(<ContestsScreen />);
  fireEvent.click(screen.getByText(/Юбилей/));
  fireEvent.click(screen.getByText(/Собрать программу/));
  await waitFor(() =>
    expect(screen.getByText(/Скачать для печати/)).toBeInTheDocument());
  // Ссылка, а не fetch: браузер сам возьмёт имя файла из заголовка.
  const link = screen.getByText(/Скачать для печати/).closest("a");
  expect(link?.getAttribute("href")).toBe("/studio/contests/p1/pdf");
});

test("код доступа доезжает до ссылки на PDF", async () => {
  vi.spyOn(api, "createProgram").mockResolvedValue(_программа());
  render(<ContestsScreen />);
  fireEvent.click(screen.getByText(/Юбилей/));
  fireEvent.change(screen.getByLabelText("Код доступа"), {
    target: { value: "letmein" },
  });
  fireEvent.click(screen.getByText(/Собрать программу/));
  await waitFor(() =>
    expect(screen.getByText(/Скачать для печати/)).toBeInTheDocument());
  // Без кода ручка PDF отдаст 401, и ведущий увидит пустую вкладку.
  const link = screen.getByText(/Скачать для печати/).closest("a");
  expect(link?.getAttribute("href")).toContain("invite=letmein");
});

test("несобранная программа не предлагает печать", async () => {
  vi.spyOn(api, "createProgram").mockResolvedValue({
    program_id: "p3", program: null, warnings: ["не вышло"],
  });
  render(<ContestsScreen />);
  fireEvent.click(screen.getByText(/Юбилей/));
  fireEvent.click(screen.getByText(/Собрать программу/));
  await waitFor(() =>
    expect(screen.getByText(/Программа не собралась/)).toBeInTheDocument());
  // Пустой PDF ведущий примет за поломку — кнопки быть не должно.
  expect(screen.queryByText(/Скачать для печати/)).not.toBeInTheDocument();
});

test("гости разбираются в карточки: имя, роль, чем известен", async () => {
  const spy = vi.spyOn(api, "createProgram").mockResolvedValue(_программа());
  render(<ContestsScreen />);
  fireEvent.click(screen.getByText(/Юбилей/));
  fireEvent.change(screen.getByPlaceholderText(/владелец автосервиса/), {
    target: { value: "Артём — сын — владелец автосервиса\nВаря — внучка" },
  });
  fireEvent.click(screen.getByText(/Собрать программу/));
  await waitFor(() => expect(spy).toHaveBeenCalled());
  // Без разбора модель получила бы строку целиком и не смогла бы звать
  // гостя по имени — вся ценность карточек в этом.
  expect(spy.mock.calls[0][0].guests).toEqual([
    { name: "Артём", role: "сын", about: "владелец автосервиса" },
    { name: "Варя", role: "внучка", about: "" },
  ]);
});

test("гость через запятую тоже разбирается", async () => {
  const spy = vi.spyOn(api, "createProgram").mockResolvedValue(_программа());
  render(<ContestsScreen />);
  fireEvent.click(screen.getByText(/Юбилей/));
  fireEvent.change(screen.getByPlaceholderText(/владелец автосервиса/), {
    target: { value: "Светлана, жена, любит садоводство" },
  });
  fireEvent.click(screen.getByText(/Собрать программу/));
  await waitFor(() => expect(spy).toHaveBeenCalled());
  // Ведущий печатает как привык, а не по нашей форме.
  expect(spy.mock.calls[0][0].guests?.[0]).toEqual({
    name: "Светлана", role: "жена", about: "любит садоводство",
  });
});

test("пустые строки гостей отбрасываются", async () => {
  const spy = vi.spyOn(api, "createProgram").mockResolvedValue(_программа());
  render(<ContestsScreen />);
  fireEvent.click(screen.getByText(/Юбилей/));
  fireEvent.change(screen.getByPlaceholderText(/владелец автосервиса/), {
    target: { value: "Артём — сын\n\n   \nВаря" },
  });
  fireEvent.click(screen.getByText(/Собрать программу/));
  await waitFor(() => expect(spy).toHaveBeenCalled());
  expect(spy.mock.calls[0][0].guests).toHaveLength(2);
});

test("403 (пакет истёк) показывает текст сервера", async () => {
  vi.spyOn(api, "createProgram")
    .mockRejectedValue(new ApiError(403, "Срок пакета истёк — продлите его"));
  render(<ContestsScreen />);
  fireEvent.click(screen.getByText(/Юбилей/));
  fireEvent.click(screen.getByText(/Собрать программу/));
  await waitFor(() =>
    expect(screen.getByText(/Срок пакета истёк/)).toBeInTheDocument());
});
