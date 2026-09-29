import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { vi, test, expect, beforeEach } from "vitest";
import * as api from "@/api/contests";
import { ApiError } from "@/api/studio";
import { ToastBlockView } from "./ToastBlockView";

beforeEach(() => vi.restoreAllMocks());

function _блок(): api.ToastBlock {
  return {
    event_summary: "Юбилей Михаила",
    total_minutes: 6,
    closing: "Друзья, списков нет — кто хочет поздравить, поднимите руку",
    warnings: ["уточнить порядок у заказчика"],
    toasts: [{
      position: 1,
      speaker: "Артём, сын юбиляра",
      moment: "через двадцать минут после начала",
      minutes: 3,
      announce: "Друзья, у каждого мастера есть тот, кто перенял его хватку.",
      handover: "Артём, вам слово!",
      theme: "как отец учил держать слово",
      personal_hook: "Артём открыл автосервис",
    }],
  };
}

test("до сборки показывает кнопку, а не пустоту", () => {
  render(<ToastBlockView programId="p1" />);
  expect(screen.getByText(/Собрать поздравления/)).toBeInTheDocument();
});

test("собранный блок показывает подводку и передачу слова", async () => {
  vi.spyOn(api, "createToasts")
    .mockResolvedValue({ toasts: _блок(), warnings: [] });
  render(<ToastBlockView programId="p1" />);
  fireEvent.click(screen.getByText(/Собрать поздравления/));

  await waitFor(() =>
    expect(screen.getByText(/перенял его хватку/)).toBeInTheDocument());
  // Без передачи слова гость не поймёт, что настала его очередь.
  expect(screen.getByText("Артём, вам слово!")).toBeInTheDocument();
  expect(screen.getByText(/Артём, сын юбиляра/)).toBeInTheDocument();
});

test("закрытие официальной части показывается отдельно", async () => {
  vi.spyOn(api, "createToasts")
    .mockResolvedValue({ toasts: _блок(), warnings: [] });
  render(<ToastBlockView programId="p1" />);
  fireEvent.click(screen.getByText(/Собрать поздравления/));
  // Без этой реплики зал ждёт вызова и вечер не идёт дальше.
  await waitFor(() =>
    expect(screen.getByText(/списков нет/)).toBeInTheDocument());
});

test("уже собранные поздравления показываются сразу", () => {
  const spy = vi.spyOn(api, "createToasts");
  render(<ToastBlockView programId="p1" initial={_блок()} />);
  // Ведущий вернулся к вечеру — платить за повторную сборку не должен.
  expect(screen.getByText(/перенял его хватку/)).toBeInTheDocument();
  expect(spy).not.toHaveBeenCalled();
});

test("претензии валидатора видны ведущему", async () => {
  vi.spyOn(api, "createToasts")
    .mockResolvedValue({ toasts: _блок(), warnings: ["поздравление 2: нет передачи слова"] });
  render(<ToastBlockView programId="p1" />);
  fireEvent.click(screen.getByText(/Собрать поздравления/));
  await waitFor(() =>
    expect(screen.getByText(/Согласуйте заранее/)).toBeInTheDocument());
  expect(screen.getByText(/нет передачи слова/)).toBeInTheDocument();
});

test("код доступа доезжает до запроса", async () => {
  const spy = vi.spyOn(api, "createToasts")
    .mockResolvedValue({ toasts: _блок(), warnings: [] });
  render(<ToastBlockView programId="p1" invite="letmein" />);
  fireEvent.click(screen.getByText(/Собрать поздравления/));
  await waitFor(() => expect(spy).toHaveBeenCalled());
  expect(spy.mock.calls[0][1]).toEqual({ invite: "letmein" });
});

test("503 объясняет, что делать", async () => {
  vi.spyOn(api, "createToasts").mockRejectedValue(new ApiError(503, "down"));
  render(<ToastBlockView programId="p1" />);
  fireEvent.click(screen.getByText(/Собрать поздравления/));
  await waitFor(() =>
    expect(screen.getByText(/Модель занята/)).toBeInTheDocument());
});
