import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { test, expect, vi, afterEach } from "vitest";
import * as studioApi from "@/api/studio";
import { CoverMaker } from "./CoverMaker";

afterEach(() => vi.restoreAllMocks());

const COVER: studioApi.Cover = {
  cover_path: "/srv/media/factory/song_cover/abc.jpg",
  width: 1500, height: 1500, cost_credits: 4,
};

test("цена показана ДО траты", () => {
  render(<CoverMaker draftId="d1" />);
  expect(screen.getByText(/4 кредита/)).toBeTruthy();
});

test("по умолчанию текст не заказывается", async () => {
  const spy = vi.spyOn(studioApi, "makeCover").mockResolvedValue(COVER);
  render(<CoverMaker draftId="d1" songTitle="Мама" />);
  fireEvent.click(screen.getByText(/Сделать обложку/));
  await waitFor(() => expect(spy).toHaveBeenCalledWith("d1", {}));
});

test("включённый текст уходит на сервер слово в слово", async () => {
  const spy = vi.spyOn(studioApi, "makeCover").mockResolvedValue(COVER);
  render(<CoverMaker draftId="d1" songTitle="Мама" />);
  fireEvent.click(screen.getByLabelText(/Добавить название/));
  fireEvent.change(screen.getByLabelText("Имя артиста"),
    { target: { value: "Сергей Петров" } });
  fireEvent.click(screen.getByText(/Сделать обложку/));
  await waitFor(() => expect(spy).toHaveBeenCalledWith(
    "d1", { title: "Мама", artist: "Сергей Петров" }));
});

test("показан ФАКТИЧЕСКИЙ размер, а не обещанный", async () => {
  vi.spyOn(studioApi, "makeCover").mockResolvedValue({ ...COVER, width: 1536, height: 1536 });
  render(<CoverMaker draftId="d1" />);
  fireEvent.click(screen.getByText(/Сделать обложку/));
  expect(await screen.findByText(/1536×1536/)).toBeTruthy();
});

test("отказ сервера показывается человеку, а не молчит", async () => {
  vi.spyOn(studioApi, "makeCover").mockRejectedValue(
    new studioApi.ApiError(409, "Песня ещё не готова"));
  render(<CoverMaker draftId="d1" />);
  fireEvent.click(screen.getByText(/Сделать обложку/));
  expect(await screen.findByText(/Песня ещё не готова/)).toBeTruthy();
});

test("повторный клик во время генерации не шлёт второй платный запрос", async () => {
  let release: (c: studioApi.Cover) => void = () => {};
  const spy = vi.spyOn(studioApi, "makeCover").mockReturnValue(
    new Promise<studioApi.Cover>((res) => { release = res; }));
  render(<CoverMaker draftId="d1" />);
  const btn = screen.getByText(/Сделать обложку/);
  fireEvent.click(btn);
  await waitFor(() => expect(screen.getByText(/Рисуем/)).toBeTruthy());
  fireEvent.click(screen.getByText(/Рисуем/));
  expect(spy).toHaveBeenCalledTimes(1);
  release(COVER);
});
