/**
 * Клип из мест: форма принимает фото видов и стоянок наравне с людьми.
 *
 * До фичи клип к песне «Что у тебя на душе» собрать было нельзя: форма
 * требовала фото героя, а у такой песни героев нет вовсе — мастер песни
 * пропускает для неё экраны героев и гостей, и фото людей взять неоткуда.
 */
import { render, screen, waitFor, fireEvent } from "@testing-library/react";
import ClipScreen from "./ClipScreen";
import * as api from "@/api/studio";
import { vi, test, expect, beforeEach } from "vitest";

const FREEFORM = "💜 Что у тебя на душе?";

// Человек в свободном режиме тоже приезжает карточкой: его фото загружено
// на экране «О чём песня» и лежит на сервере с подписью.
const PERSON: api.ClipPerson = {
  card_id: "h-1", name: "Я", role: "hero", ord: 0,
  photo_path: "/m/song_photo/me.jpg", photo_sig: "sig-h",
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

function addPlace(name: string) {
  fireEvent.click(screen.getByRole("button", { name: /добавить место/i }));
  const fields = screen.getAllByLabelText(/Фото места/);
  fireEvent.change(fields[fields.length - 1],
                   { target: { files: [photo(name)] } });
}

beforeEach(() => { vi.restoreAllMocks(); });

test("в свободном режиме одних мест хватает для запуска", async () => {
  const spy = vi.spyOn(api, "startClip")
    .mockResolvedValue({ job_id: "j1" });
  vi.spyOn(api, "streamClipEvents").mockImplementation(() => () => {});
  render(<ClipScreen draftId="d1" event={FREEFORM} />);

  addPlace("road.jpg");
  fillRest();
  const btn = screen.getByRole("button", { name: /сделать клип/i });
  expect(btn).not.toBeDisabled();

  fireEvent.click(btn);
  await waitFor(() => expect(spy).toHaveBeenCalled());
  const sent = spy.mock.calls[0][1].photos;
  expect(sent).toHaveLength(1);
  expect(sent[0].role).toBe("place");
});

test("в режиме поздравления фото героя по-прежнему обязательно", () => {
  render(<ClipScreen draftId="d1" event="🎂 День рождения" />);
  fillRest();
  expect(screen.getByRole("button", { name: /сделать клип/i })).toBeDisabled();
});

test("человек и место уходят вместе, места нумеруются подряд", async () => {
  const spy = vi.spyOn(api, "startClip")
    .mockResolvedValue({ job_id: "j1" });
  vi.spyOn(api, "streamClipEvents").mockImplementation(() => () => {});
  render(<ClipScreen draftId="d1" event={FREEFORM} people={[PERSON]} />);

  addPlace("a.jpg");
  addPlace("b.jpg");
  fillRest();
  fireEvent.click(screen.getByRole("button", { name: /сделать клип/i }));

  await waitFor(() => expect(spy).toHaveBeenCalled());
  const opts = spy.mock.calls[0][1];
  // Человек — путём с подписью, места — файлами; нумерация мест своя.
  expect(opts.photoPaths?.map((p) => `${p.role}:${p.ord}`)).toEqual(["hero:0"]);
  expect(opts.photos.map((p) => `${p.role}:${p.ord}`))
    .toEqual(["place:0", "place:1"]);
});

test("пустой слот места не разрывает нумерацию", async () => {
  const spy = vi.spyOn(api, "startClip")
    .mockResolvedValue({ job_id: "j1" });
  vi.spyOn(api, "streamClipEvents").mockImplementation(() => () => {});
  render(<ClipScreen draftId="d1" event={FREEFORM} />);

  addPlace("a.jpg");
  // Слот добавлен, файл не выбран — при отправке отсеивается, но нумерация
  // следующего места не должна съехать: раскадровка ссылается по номеру.
  fireEvent.click(screen.getByRole("button", { name: /добавить место/i }));
  addPlace("c.jpg");
  fillRest();
  fireEvent.click(screen.getByRole("button", { name: /сделать клип/i }));

  await waitFor(() => expect(spy).toHaveBeenCalled());
  expect(spy.mock.calls[0][1].photos.map((p) => p.ord)).toEqual([0, 1]);
});

test("больше трёх мест добавить нельзя", () => {
  render(<ClipScreen draftId="d1" event={FREEFORM} />);
  for (let i = 0; i < 3; i++) addPlace(`p${i}.jpg`);
  expect(screen.queryByRole("button", { name: /добавить место/i }))
    .toBeNull();
});

test("поле места даёт выбрать снимок из галереи", () => {
  render(<ClipScreen draftId="d1" event={FREEFORM} />);
  addPlace("a.jpg");
  const field = screen.getAllByLabelText(/Фото места/)[0];
  expect(field).toHaveAttribute("accept", "image/*");
  // capture открыл бы камеру и не дал дойти до галереи — а место снимают
  // заранее, в поездке, а не в момент заказа клипа.
  expect(field).not.toHaveAttribute("capture");
});

test("без указанного повода форма ведёт себя как поздравление", () => {
  // Безопасная сторона умолчания: экран мог быть отрисован старым кодом,
  // не передающим event. Лишний вопрос о фото лучше, чем клип без лиц там,
  // где ждали поздравление.
  render(<ClipScreen draftId="d1" />);
  fillRest();
  // Одних мест для поздравления мало: без героя кнопка молчит.
  expect(screen.getByRole("button", { name: /сделать клип/i })).toBeDisabled();
});
