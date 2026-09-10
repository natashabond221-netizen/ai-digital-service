import { render, screen, fireEvent, waitFor, act } from "@testing-library/react";
import { PhotoField } from "./PhotoField";
import * as api from "@/api/studio";
import { vi, test, expect, beforeEach } from "vitest";

function photo() {
  return new File([new Uint8Array([0xff, 0xd8, 0xff, 0xe0])], "ded.jpg",
                  { type: "image/jpeg" });
}

beforeEach(() => { vi.restoreAllMocks(); });

test("выбранный файл уходит на сервер, путь и подпись отдаются наверх", async () => {
  vi.spyOn(api, "uploadPhoto").mockResolvedValue({
    photo_path: "/m/song_photo/a.jpg", photo_sig: "sig", width: 512, height: 512 });
  const onChange = vi.fn();
  render(<PhotoField label="Фото героя" onChange={onChange} />);
  await act(async () => {
    fireEvent.change(screen.getByLabelText("Фото героя"),
                     { target: { files: [photo()] } });
  });
  await waitFor(() => expect(onChange).toHaveBeenCalledWith(
    { photo_path: "/m/song_photo/a.jpg", photo_sig: "sig" }));
});

test("отказ сервера показывается человеку, а не молчит", async () => {
  vi.spyOn(api, "uploadPhoto").mockRejectedValue(
    new api.ApiError(400, "«ded.jpg»: файл слишком большой (максимум 10 МБ)"));
  render(<PhotoField label="Фото героя" onChange={() => {}} />);
  await act(async () => {
    fireEvent.change(screen.getByLabelText("Фото героя"),
                     { target: { files: [photo()] } });
  });
  expect(await screen.findByText(/10 МБ/)).toBeInTheDocument();
});

test("поле выбора файла без capture: снимок из галереи — основной сценарий", () => {
  render(<PhotoField label="Фото героя" onChange={() => {}} />);
  const field = screen.getByLabelText("Фото героя");
  expect(field).toHaveAttribute("accept", "image/*");
  expect(field).not.toHaveAttribute("capture");
});

test("загруженное фото показывает отметку и кнопку «убрать»", async () => {
  const onChange = vi.fn();
  render(<PhotoField label="Фото героя" value={{ photo_path: "/m/a.jpg", photo_sig: "s" }}
                     onChange={onChange} />);
  fireEvent.click(screen.getByRole("button", { name: /убрать фото/i }));
  expect(onChange).toHaveBeenCalledWith(null);
});
