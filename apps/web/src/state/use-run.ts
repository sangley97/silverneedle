import { useEffect, useReducer, useState } from "react";
import { getSnapshot, openEvents, resolveApproval, stopRun, type Connection } from "@/fake/server";
import { initialRunState, runReducer, type RunState } from "./run-reducer";

export type Link = "connecting" | "open" | "reconnecting" | "ended" | "missing";

// Chỉ để demo việc nối lại: cắt kết nối giả sau seq này ở lần mở trang đầu tiên.
export const DEMO_DROP_AFTER_SEQ = 5;
const RECONNECT_MS = 1200;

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
    // Kết thúc khi đã thấy run.finished, không phải khi luồng bị cắt (cắt thì phải nối lại).
    let finishedSeen = false;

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
            if (event.type === "run.finished") finishedSeen = true;
            dispatch({ type: "event", event });
          },
          onError: () => {
            if (closed) return;
            if (finishedSeen || !getSnapshot(runId)) {
              setLink("ended");
              return;
            }
            setLink("reconnecting");
            timer = setTimeout(() => connect(lastSeq), RECONNECT_MS);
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
    setActionError(r === "not-found" ? "Không tìm thấy lượt này." : null);
  };

  const answer = (approvalId: string, decision: "approve" | "deny") => {
    const r = resolveApproval(approvalId, decision);
    setActionError(
      r === "ok" ? null : r === "already-answered" ? "Bạn đã trả lời yêu cầu này rồi." : "Không tìm thấy yêu cầu duyệt.",
    );
  };

  return { state: state as RunState, link, actionError, stop, answer };
}
