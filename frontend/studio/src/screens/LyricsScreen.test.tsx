import { render, screen, waitFor, fireEvent } from "@testing-library/react";
import { SongWizardProvider } from "@/state/SongWizardContext";
import LyricsScreen from "./LyricsScreen";
import * as api from "@/api/studio";
import { vi, test, expect } from "vitest";

test("генерит текст при входе и показывает его в редактируемом поле", async () => {
  vi.spyOn(api, "createLyrics").mockResolvedValue({ draft_id: "d1", lyrics: "Анна, с днём рождения" });
  render(<SongWizardProvider><LyricsScreen /></SongWizardProvider>);
  await waitFor(() => expect(screen.getByDisplayValue(/Анна, с днём рождения/)).toBeInTheDocument());
  const ta = screen.getByDisplayValue(/Анна/);
  fireEvent.change(ta, { target: { value: "правка" } });
  expect((ta as HTMLTextAreaElement).value).toBe("правка");
});

test("503 показывает ошибку и кнопку Повторить", async () => {
  vi.spyOn(api, "createLyrics").mockRejectedValue(new api.ApiError(503, "LLM down"));
  render(<SongWizardProvider><LyricsScreen /></SongWizardProvider>);
  await waitFor(() => expect(screen.getByText(/Повторить/)).toBeInTheDocument());
});
