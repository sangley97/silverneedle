import { useEffect, useReducer, useState } from "react";
import { getSnapshot, openEvents, resolveApproval, stopRun, type Connection } from "@/fake/server";
import { initialRunState, runReducer, type RunState } from "./run-reducer";

export type Link = "connecting" | "open" | "reconnecting" | "ended" | "missing";

// Chỉ để demo: cắt kết nối giả sau seq này ở lần mở trang đầu tiên.
export const DEMO_DROP_AFTER_SEQ = 5;
const RECONNECT_MS = 1200;

// Chỉ để chụp ảnh: đặt window.__SN_DEMO__ = { reconnectMs } trước khi mở lượt để giữ trạng thái "mất kết nối" lâu hơn.
function reconnectDelay(): number {
  const demo = (globalThis as { __SN_DEMO__?: { reconnectMs?: number } }).__SN_DEMO__;
  return demo?.reconnectMs ?? RECONNECT_MS;
}

export function useRun(runId: string | undefined) {
  const [state, dispatch] = useReducer(runReducer, initialRunState);
  const [link, setLink] = useState<Link>("connecting");
  const [actionError, setActionError] = useState<string | null>(null);

  useEffect(() => {
    if (!runId) return;
    const snap = getSnapshot(runId);
    if (!snap) {
      setLink("missing");
      return;
    }
    dispatch({ type: "reset", runId, sourceUrl: snap.source_url });
    dispatch({
      type: "snapshot",
      commit: snap.commit,
      latestCommit: snap.latest_commit,
      status: snap.status,
      kind: snap.kind,
    });

    let closed = false;
    let conn: Connection | null = null;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let lastSeq = 0;
    let first = true;

    const connect = (lastEventId?: number) => {
      const isFirst = first;
      first = false;
      setLink("open");
      conn = openEvents(
        runId,
        // Quy ước: mở với after=0 để đọc lại từ đầu. Last-Event-ID chỉ dùng khi nối lại.
        lastEventId === undefined
          ? { after: 0, dropAfterSeq: isFirst ? DEMO_DROP_AFTER_SEQ : undefined }
          : { after: 0, lastEventId },
        {
          onEvent: (event) => {
            if (closed) return;
            lastSeq = Math.max(lastSeq, event.seq);
            dispatch({ type: "event", event });
          },
          onError: () => {
            if (closed) return;
            // Kết thúc khi lượt không còn chạy và đã nhận hết sự kiện của nó.
            // Không dựa vào một cờ "đã thấy run.finished": run.resumed có thể mở lại lượt.
            const now = getSnapshot(runId);
            if (!now || (now.status !== "running" && lastSeq >= now.last_seq)) {
              setLink("ended");
              return;
            }
            setLink("reconnecting");
            timer = setTimeout(() => connect(lastSeq), reconnectDelay());
          },
        },
      );
    };
    connect();

    return () => {
      closed = true;
      if (timer) clearTimeout(timer);
      conn?.close();
    };
  }, [runId]);

  const stop = () => {
    if (!runId) return;
    const r = stopRun(runId);
    setActionError(r === "not-found" ? "Không tìm thấy lượt này." : r === "already-finished" ? "Lượt đã kết thúc." : null);
  };

  const answer = (approvalId: string, decision: "approve" | "deny") => {
    const r = resolveApproval(approvalId, decision);
    setActionError(
      r === "ok" ? null : r === "already-answered" ? "Bạn đã trả lời yêu cầu này rồi." : "Không tìm thấy yêu cầu duyệt.",
    );
  };

  return { state: state as RunState, link, actionError, stop, answer };
}
