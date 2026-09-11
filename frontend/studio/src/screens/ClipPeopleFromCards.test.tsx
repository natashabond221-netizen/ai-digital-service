/**
 * Люди приезжают в клип из карточек мастера песни, а не из формы клипа.
 *
 * Фото человека загружено ещё в карточке героя и лежит на сервере с
 * подписью. Форма клипа второй раз его не спрашивает: она берёт готовые
 * пути и добавляет к ним только совместное фото и места.
 */
import { render, screen, waitFor, fireEvent } from "@testing-library/react";
import ClipScreen from "./ClipScreen";
import * as api from "@/api/studio";
import { vi, test, expect, beforeEach } from "vitest";

const HERO: api.ClipPerson = {
  card_id: "h-1", name: "Сергей", role: "hero", ord: 0,
  photo_path: "/m/song_photo/h.jpg", photo_sig: "sig-h",
};
const GUEST: api.ClipPerson = {
  card_id: "g-1", name: "Аня", role: "guest", ord: 0,
  photo_path: "/m/song_photo/g.jpg", photo_sig: "sig-g",
};

function photo(name: string) {
  return new File([new Uint8Array([0xff, 0xd8, 0xff, 0xe0])], name,
                  { type: "image/jpeg" });
}

function fillRest() {
  fireEvent.click(screen.getByLabelText("Подтверждаю право на фото"));
  fireEvent.change(screen.getByLabelText("Куда прислать ссылку"),
                   { target: { value: "@mihail" } });
}

beforeEach(() => { vi.restoreAllMocks(); });

test("полей фото героя и гостей в форме клипа больше нет", () => {
  render(<ClipScreen draftId="d1" people={[HERO]} />);
  expect(screen.queryByLabelText("Фото героя")).toBeNull();
  expect(screen.queryAllByLabelText(/Фото гостя/)).toHaveLength(0);
  expect(screen.queryByRole("button", { name: /добавить гостя/i })).toBeNull();
});

test("совместное фото, места и согласие остались на месте", () => {
  render(<ClipScreen draftId="d1" people={[HERO]} />);
  expect(screen.getByLabelText("Совместное фото")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /добавить место/i })).toBeInTheDocument();
  expect(screen.getByLabelText("Подтверждаю право на фото")).toBeInTheDocument();
});

test("форма показывает, чьи лица поедут в клип", () => {
  render(<ClipScreen draftId="d1" people={[HERO, GUEST]} />);
  expect(screen.getByText(/Сергей/)).toBeInTheDocument();
  expect(screen.getByText(/Аня/)).toBeInTheDocument();
});

test("люди уходят путями с подписью, а не файлами", async () => {
  const spy = vi.spyOn(api, "startClip").mockResolvedValue({ job_id: "j1" });
  vi.spyOn(api, "streamClipEvents").mockImplementation(() => () => {});
  render(<ClipScreen draftId="d1" people={[HERO, GUEST]} />);
  fillRest();
  fireEvent.click(screen.getByRole("button", { name: /сделать клип/i }));

  await waitFor(() => expect(spy).toHaveBeenCalled());
  const opts = spy.mock.calls[0][1];
  expect(opts.photos).toHaveLength(0);
  expect(opts.photoPaths).toEqual([
    { photo_path: "/m/song_photo/h.jpg", photo_sig: "sig-h",
      role: "hero", ord: 0, card_id: "h-1" },
    { photo_path: "/m/song_photo/g.jpg", photo_sig: "sig-g",
      role: "guest", ord: 0, card_id: "g-1" },
  ]);
});

test("совместное фото по-прежнему едет файлом рядом с путями", async () => {
  const spy = vi.spyOn(api, "startClip").mockResolvedValue({ job_id: "j1" });
  vi.spyOn(api, "streamClipEvents").mockImplementation(() => () => {});
  render(<ClipScreen draftId="d1" people={[HERO]} />);
  fireEvent.change(screen.getByLabelText("Совместное фото"),
                   { target: { files: [photo("all.jpg")] } });
  fillRest();
  fireEvent.click(screen.getByRole("button", { name: /сделать клип/i }));

  await waitFor(() => expect(spy).toHaveBeenCalled());
  const opts = spy.mock.calls[0][1];
  expect(opts.photos.map((p) => p.role)).toEqual(["together"]);
  expect(opts.photoPaths).toHaveLength(1);
});

test("без героя в карточках поздравление не запускается", () => {
  render(<ClipScreen draftId="d1" people={[GUEST]} />);
  fillRest();
  expect(screen.getByRole("button", { name: /сделать клип/i })).toBeDisabled();
});

test("людей нет вовсе — форма зовёт вернуться к карточкам, а не молчит", () => {
  render(<ClipScreen draftId="d1" people={[]} />);
  fillRest();
  expect(screen.getByText(/Ни одного лица не отмечено/i)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /сделать клип/i })).toBeDisabled();
});

test("подсказка объясняет, зачем грузить групповое фото", () => {
  // Михаил проверил на проде 2026-09-11: групповой кадр модель показывает
  // целиком и лица держит. Человек должен это понимать, а не гадать.
  render(<ClipScreen draftId="d1" people={[HERO]} />);
  expect(screen.getByText(/целиком/i)).toBeInTheDocument();
  expect(screen.getByText(/держатся лучше/i)).toBeInTheDocument();
});
