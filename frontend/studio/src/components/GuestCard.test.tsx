import { render, screen, fireEvent } from "@testing-library/react";
import { GuestCard } from "./GuestCard";
import type { Guest } from "@/api/studio";
import { vi, test, expect } from "vitest";

const GUEST: Guest = { card_id: "g-1", name: "Аня" };

test("в карточке гостя есть поле фото", () => {
  render(<GuestCard guest={GUEST} index={0} onChange={() => {}} onRemove={() => {}} />);
  expect(screen.getByLabelText(/Фото гостя 1/)).toBeInTheDocument();
});

test("отметка «в клип» уходит наверх", () => {
  const onChange = vi.fn();
  render(<GuestCard guest={{ ...GUEST, photo_path: "/m/a.jpg", photo_sig: "s" }}
                    index={0} onChange={onChange} onRemove={() => {}} />);
  fireEvent.click(screen.getByLabelText(/в клип/i));
  expect(onChange).toHaveBeenCalledWith({ in_clip: true });
});

test("потолок лиц выбран — отметка недоступна", () => {
  render(<GuestCard guest={{ ...GUEST, photo_path: "/m/a.jpg", photo_sig: "s" }}
                    index={0} clipFull onChange={() => {}} onRemove={() => {}} />);
  expect(screen.getByLabelText(/в клип/i)).toBeDisabled();
});

test("уже отмеченного гостя снять с клипа можно и при полном потолке", () => {
  const onChange = vi.fn();
  render(<GuestCard guest={{ ...GUEST, photo_path: "/m/a.jpg", photo_sig: "s", in_clip: true }}
                    index={0} clipFull onChange={onChange} onRemove={() => {}} />);
  const box = screen.getByLabelText(/в клип/i);
  expect(box).not.toBeDisabled();
  fireEvent.click(box);
  expect(onChange).toHaveBeenCalledWith({ in_clip: false });
});
