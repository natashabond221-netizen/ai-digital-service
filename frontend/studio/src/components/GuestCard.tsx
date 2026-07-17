import { useRef, useState } from "react";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Button } from "@/components/ui/button";
import { transcribeVoice, type Guest } from "@/api/studio";

export function GuestCard({ guest, index, onChange, onRemove }: {
  guest: Guest; index: number; onChange: (patch: Partial<Guest>) => void; onRemove: () => void;
}) {
  const [recording, setRecording] = useState(false);
  const [busy, setBusy] = useState(false);
  const recRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<Blob[]>([]);

  async function startRec() {
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const rec = new MediaRecorder(stream);
      chunksRef.current = [];
      rec.ondataavailable = (e) => chunksRef.current.push(e.data);
      rec.onstop = async () => {
        stream.getTracks().forEach((t) => t.stop());
        setBusy(true);
        try {
          const blob = new Blob(chunksRef.current, { type: "audio/webm" });
          const out = await transcribeVoice(blob);
          onChange({ wish: out.transcript ?? "", audio_path: out.audio_path });
        } catch { /* оставим поле пустым для ручного ввода */ }
        finally { setBusy(false); }
      };
      recRef.current = rec;
      rec.start();
      setRecording(true);
    } catch { /* нет доступа к микрофону — гость впишет руками */ }
  }

  function stopRec() {
    recRef.current?.stop();
    setRecording(false);
  }

  return (
    <div className="rounded-card border border-white/10 bg-card p-4 space-y-2">
      <div className="flex gap-2">
        <Input placeholder={`Имя гостя ${index + 1}`} value={guest.name} onChange={(e) => onChange({ name: e.target.value })} />
        <Input placeholder="кем приходится" value={guest.role ?? ""} onChange={(e) => onChange({ role: e.target.value })} />
        <Button variant="ghost" size="sm" onClick={onRemove}>✕</Button>
      </div>
      <div className="flex gap-2 items-center">
        {!recording
          ? <Button variant="ghost" size="sm" onClick={startRec} disabled={busy}>🎤 Записать</Button>
          : <Button variant="ghost" size="sm" onClick={stopRec}>⏹ Стоп</Button>}
        {busy && <span className="text-muted text-sm">Распознаю…</span>}
      </div>
      <Textarea placeholder="Пожелание герою (наговорите или впишите)" value={guest.wish ?? ""} onChange={(e) => onChange({ wish: e.target.value })} />
    </div>
  );
}
