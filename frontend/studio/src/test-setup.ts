import "@testing-library/jest-dom";
// jsdom не имеет EventSource — заглушка, чтобы импорт api/studio не падал.
// В тестах SSE-путь всегда мокается через vi.spyOn(streamEvents).
if (!(globalThis as any).EventSource) {
  (globalThis as any).EventSource = class {
    onmessage: ((e: MessageEvent) => void) | null = null;
    close() {}
  };
}
if (!(globalThis as any).MediaRecorder) {
  (globalThis as any).MediaRecorder = class {
    ondataavailable: ((e: any) => void) | null = null;
    onstop: (() => void) | null = null;
    state = "inactive";
    start() { this.state = "recording"; }
    stop() {
      this.state = "inactive";
      this.ondataavailable?.({ data: new Blob(["x"], { type: "audio/webm" }) });
      this.onstop?.();
    }
  };
}
if (!(globalThis.navigator as any).mediaDevices) {
  (globalThis.navigator as any).mediaDevices = {
    getUserMedia: () => Promise.resolve({ getTracks: () => [] }),
  };
}
