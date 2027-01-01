// Chạy tiếp lượt bị ngắt do tắt app.
import type { Snapshot } from "@/api/client";

export type ResumeOffer = { kind: "resume" } | { kind: "rescan"; reason: string } | null;

export function resumeOffer(snap: Pick<Snapshot, "interrupted" | "resumable" | "resume_blocked">): ResumeOffer {
  if (!snap.interrupted) return null;
  return snap.resumable ? { kind: "resume" } : { kind: "rescan", reason: snap.resume_blocked ?? "hãy quét lại" };
}

// Lượt đã chạy tiếp có run.finished cũ nằm giữa nhật ký. Chỉ đóng luồng ở run.finished từ sự kiện cuối
// của ảnh chụp trở đi; đóng ở cái cũ thì trang không bao giờ thấy phần sau.
export function closesStream(event: { type: string; seq: number }, snapshotLastSeq: number): boolean {
  return event.type === "run.finished" && event.seq >= snapshotLastSeq;
}
