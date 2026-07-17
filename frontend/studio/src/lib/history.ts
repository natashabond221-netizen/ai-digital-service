const KEY = "studio_song_ids";

export function rememberSong(id: string): void {
  const ids = getHistory().filter((x) => x !== id);
  localStorage.setItem(KEY, JSON.stringify([id, ...ids].slice(0, 100)));
}

export function getHistory(): string[] {
  try {
    return JSON.parse(localStorage.getItem(KEY) || "[]");
  } catch {
    return [];
  }
}
