import { render, screen, waitFor, act, fireEvent } from "@testing-library/react";
import ClipScreen from "./ClipScreen";
import * as api from "@/api/studio";
import { vi, test, expect, beforeEach } from "vitest";

const MAX_GUESTS = 3;

function photo(name: string) {
  return new File([new Uint8Array([0xff, 0xd8, 0xff, 0xe0])], name,
                  { type: "image/jpeg" });
}

function setHero() {
  fireEvent.change(screen.getByLabelText("Фото героя"), {
    target: { files: [photo("hero.jpg")] } });
}

function fillRest() {
  fireEvent.click(screen.getByLabelText("Подтверждаю право на фото"));
  fireEvent.change(screen.getByLabelText("Куда прислать ссылку"),
                   { target: { value: "@mihail" } });
}

function addGuest(name: string) {
  fireEvent.click(screen.getByRole("button", { name: /добавить гостя/i }));
  const fields = screen.getAllByLabelText(/Фото гостя/);
  fireEvent.change(fields[fields.length - 1], { target: { files: [photo(name)] } });
}

beforeEach(() => { vi.restoreAllMocks(); });

test("без фото героя кнопка неактивна даже с гостями", () => {
  render(<ClipScreen draftId="d1" />);
  fillRest();
  addGuest("g0.jpg");
  expect(screen.getByRole("button", { name: /сделать клип/i })).toBeDisabled();
});

test("«Добавить гостя» добавляет поле, удаление убирает", () => {
  render(<ClipScreen draftId="d1" />);
  expect(screen.queryAllByLabelText(/Фото гостя/)).toHaveLength(0);

  fireEvent.click(screen.getByRole("button", { name: /добавить гостя/i }));
  fireEvent.click(screen.getByRole("button", { name: /добавить гостя/i }));
  expect(screen.getAllByLabelText(/Фото гостя/)).toHaveLength(2);

  fireEvent.click(screen.getAllByRole("button", { name: /убрать гостя/i })[0]);
  expect(screen.getAllByLabelText(/Фото гостя/)).toHaveLength(1);
});

test("больше трёх гостей добавить нельзя — потолок фото на бэке тот же", () => {
  render(<ClipScreen draftId="d1" />);
  for (let i = 0; i < MAX_GUESTS; i++) {
    fireEvent.click(screen.getByRole("button", { name: /добавить гостя/i }));
  }
  expect(screen.getAllByLabelText(/Фото гостя/)).toHaveLength(MAX_GUESTS);
  expect(screen.queryByRole("button", { name: /добавить гостя/i })).toBeNull();
});

test("в startClip уходят все фото с ролями, порядок совпадает", async () => {
  const startSpy = vi.spyOn(api, "startClip").mockResolvedValue({ job_id: "j1" });
  vi.spyOn(api, "streamClipEvents").mockImplementation(() => () => {});
  render(<ClipScreen draftId="d1" />);
  setHero();
  addGuest("g0.jpg");
  addGuest("g1.jpg");
  fillRest();

  await act(async () => {
    screen.getByRole("button", { name: /сделать клип/i }).click();
  });
  await waitFor(() => expect(startSpy).toHaveBeenCalled());

  const [, opts] = startSpy.mock.calls[0];
  expect(opts.photos.map((p) => p.file.name)).toEqual(
    ["hero.jpg", "g0.jpg", "g1.jpg"]);
  expect(opts.photos.map((p) => p.role)).toEqual(["hero", "guest", "guest"]);
  expect(opts.photos.map((p) => p.ord)).toEqual([0, 0, 1]);
});

test("гость без выбранного файла не уезжает на бэк", async () => {
  const startSpy = vi.spyOn(api, "startClip").mockResolvedValue({ job_id: "j1" });
  vi.spyOn(api, "streamClipEvents").mockImplementation(() => () => {});
  render(<ClipScreen draftId="d1" />);
  setHero();
  fireEvent.click(screen.getByRole("button", { name: /добавить гостя/i }));
  fillRest();

  await act(async () => {
    screen.getByRole("button", { name: /сделать клип/i }).click();
  });
  await waitFor(() => expect(startSpy).toHaveBeenCalled());

  const [, opts] = startSpy.mock.calls[0];
  expect(opts.photos).toHaveLength(1);
  expect(opts.photos[0].role).toBe("hero");
});

test("совместное фото уходит с ролью together", async () => {
  const startSpy = vi.spyOn(api, "startClip").mockResolvedValue({ job_id: "j1" });
  vi.spyOn(api, "streamClipEvents").mockImplementation(() => () => {});
  render(<ClipScreen draftId="d1" />);
  setHero();
  fireEvent.change(screen.getByLabelText(/Совместное фото/), {
    target: { files: [photo("all.jpg")] } });
  fillRest();

  await act(async () => {
    screen.getByRole("button", { name: /сделать клип/i }).click();
  });
  await waitFor(() => expect(startSpy).toHaveBeenCalled());

  const [, opts] = startSpy.mock.calls[0];
  expect(opts.photos.find((p) => p.role === "together")?.file.name).toBe("all.jpg");
});

test("галка согласия по-прежнему обязательна", () => {
  render(<ClipScreen draftId="d1" />);
  setHero();
  fireEvent.change(screen.getByLabelText("Куда прислать ссылку"),
                   { target: { value: "@mihail" } });
  expect(screen.getByRole("button", { name: /сделать клип/i })).toBeDisabled();

  fireEvent.click(screen.getByLabelText("Подтверждаю право на фото"));
  expect(screen.getByRole("button", { name: /сделать клип/i })).toBeEnabled();
});

test("поля фото дают выбрать снимок из галереи", () => {
  // Раньше здесь стоял `capture` — он заставлял телефон открывать
  // ФРОНТАЛЬНУЮ камеру сразу и не давал дойти до галереи (жалоба Михаила
  // 23.08). Готовое фото — основной сценарий: клип делают дома по снимкам
  // из отпуска, а не снимая гостей на месте. Селфи-камерой к тому же
  // нельзя снять человека напротив.
  render(<ClipScreen draftId="d1" />);
  fireEvent.click(screen.getByRole("button", { name: /добавить гостя/i }));

  for (const field of [screen.getByLabelText("Фото героя"),
                       ...screen.getAllByLabelText(/Фото гостя/)]) {
    expect(field).toHaveAttribute("accept", "image/*");
    expect(field).not.toHaveAttribute("capture");
  }
});
