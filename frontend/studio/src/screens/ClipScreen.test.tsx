import { render, screen, waitFor, act, fireEvent } from "@testing-library/react";
import ClipScreen from "./ClipScreen";
import * as api from "@/api/studio";
import { vi, test, expect, beforeEach } from "vitest";

// Герой приезжает из карточки мастера песни: его фото уже на сервере с
// подписью, форма клипа второй раз его не спрашивает.
const HERO: api.ClipPerson = {
  card_id: "h-1", name: "Дед", role: "hero", ord: 0,
  photo_path: "/m/song_photo/ded.jpg", photo_sig: "sig-h",
};

function fill() {
  fireEvent.click(screen.getByLabelText("Подтверждаю право на фото"));
  fireEvent.change(screen.getByLabelText("Куда прислать ссылку"),
                   { target: { value: "@mihail" } });
}

beforeEach(() => { vi.restoreAllMocks(); });

test("без согласия и фото кнопка запуска недоступна", () => {
  render(<ClipScreen draftId="d1" />);
  expect(screen.getByRole("button", { name: /сделать клип/i })).toBeDisabled();
});

test("заполненная форма отправляет фото людей, контакт и согласие", async () => {
  const startSpy = vi.spyOn(api, "startClip").mockResolvedValue({ job_id: "j1" });
  vi.spyOn(api, "streamClipEvents").mockImplementation(() => () => {});
  render(<ClipScreen draftId="d1" people={[HERO]} />);
  fill();
  await act(async () => {
    screen.getByRole("button", { name: /сделать клип/i }).click();
  });
  await waitFor(() => expect(startSpy).toHaveBeenCalled());
  const [id, opts] = startSpy.mock.calls[0];
  expect(id).toBe("d1");
  expect(opts.photoPaths?.[0].photo_path).toBe("/m/song_photo/ded.jpg");
  expect(opts.photoPaths?.[0].role).toBe("hero");
  expect(opts.contact).toBe("@mihail");
});

test("SSE-прогресс показывает стадию и счётчик сцен", async () => {
  vi.spyOn(api, "startClip").mockResolvedValue({ job_id: "j1" });
  let cb: ((e: api.ClipSseEvent) => void) | null = null;
  vi.spyOn(api, "streamClipEvents").mockImplementation((_id, on) => { cb = on; return () => {}; });
  render(<ClipScreen draftId="d1" people={[HERO]} />);
  fill();
  await act(async () => {
    screen.getByRole("button", { name: /сделать клип/i }).click();
  });
  await waitFor(() => expect(api.streamClipEvents).toHaveBeenCalled());
  await act(async () => {
    cb!({ stage: "video", status: "running", scenes_done: 3, scenes_total: 12 });
  });
  expect(screen.getByText(/3 из 12/)).toBeInTheDocument();
});

test("на done появляется ссылка на клип", async () => {
  vi.spyOn(api, "startClip").mockResolvedValue({ job_id: "j1" });
  vi.spyOn(api, "getClip").mockResolvedValue({
    status: "done", stage: "done", scenes_done: 12, scenes_total: 12,
    error: null, url: "/clip/j1/file?exp=1&sig=abc" });
  let cb: ((e: api.ClipSseEvent) => void) | null = null;
  vi.spyOn(api, "streamClipEvents").mockImplementation((_id, on) => { cb = on; return () => {}; });
  render(<ClipScreen draftId="d1" people={[HERO]} />);
  fill();
  await act(async () => {
    screen.getByRole("button", { name: /сделать клип/i }).click();
  });
  await waitFor(() => expect(api.streamClipEvents).toHaveBeenCalled());
  await act(async () => {
    cb!({ stage: "done", status: "done", scenes_done: 12, scenes_total: 12 });
  });
  await waitFor(() => expect(screen.getByText(/Скачать клип/)).toBeInTheDocument());
  expect(screen.getByRole("link", { name: /Скачать клип/ }))
    .toHaveAttribute("href", "/clip/j1/file?exp=1&sig=abc");
});

test("ошибка запуска показывается человеку, а не молчит", async () => {
  vi.spyOn(api, "startClip").mockRejectedValue(
    new api.ApiError(429, "лимит генераций на сегодня исчерпан"));
  render(<ClipScreen draftId="d1" people={[HERO]} />);
  fill();
  await act(async () => {
    screen.getByRole("button", { name: /сделать клип/i }).click();
  });
  await waitFor(() =>
    expect(screen.getByText(/лимит генераций/)).toBeInTheDocument());
});

test("на failed предлагается повтор, а не вечный прогресс", async () => {
  vi.spyOn(api, "startClip").mockResolvedValue({ job_id: "j1" });
  let cb: ((e: api.ClipSseEvent) => void) | null = null;
  vi.spyOn(api, "streamClipEvents").mockImplementation((_id, on) => { cb = on; return () => {}; });
  render(<ClipScreen draftId="d1" people={[HERO]} />);
  fill();
  await act(async () => {
    screen.getByRole("button", { name: /сделать клип/i }).click();
  });
  await waitFor(() => expect(api.streamClipEvents).toHaveBeenCalled());
  await act(async () => {
    cb!({ stage: "failed", status: "failed", scenes_done: 0, scenes_total: 12 });
  });
  await waitFor(() =>
    expect(screen.getByRole("button", { name: /Повторить/ })).toBeInTheDocument());
});

test("поля «Код доступа» нет: клип пускает только вход по ссылке", () => {
  render(<ClipScreen draftId="d1" people={[HERO]} />);
  expect(screen.queryByLabelText("Код доступа")).not.toBeInTheDocument();
});

test("кончились клипы — человеческий текст и предложение купить клип", async () => {
  vi.spyOn(api, "startClip").mockRejectedValue(new api.ApiError(429,
    "Клипы на этот месяц закончились (0 из 0). Квота обновится в следующем периоде"));
  render(<ClipScreen draftId="d1" people={[HERO]} />);
  fill();
  await act(async () => {
    screen.getByRole("button", { name: /сделать клип/i }).click();
  });
  await waitFor(() =>
    expect(screen.getByText(/клипов не осталось/i)).toBeInTheDocument());
  expect(screen.getByRole("link", { name: /Купить клип/ }))
    .toHaveAttribute("href", "/#pricing");
  // Сырое «0 из 0 … обновится в следующем периоде» покупателю песни врёт.
  expect(screen.queryByText(/0 из 0/)).not.toBeInTheDocument();
});
