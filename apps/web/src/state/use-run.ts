import { useEffect, useReducer, useState } from "react";
import { getSnapshot, openEventStream, resolveApproval, stopRun } from "@/api/client";
import { initialRunState, runReducer, type RunState } from "./run-reducer";

export type Link = "connecting" | "open" | "reconnecting" | "ended" | "missing" | "unreachable";

export function useRun(runId: string | undefined) {
  const [state, dispatch] = useReducer(runReducer, initialRunState);
  const [link, setLink] = useState<Link>("connecting");
  const [actionError, setActionError] = useState<string | null>(null);

  useEffect(() => {
    if (!runId) return;
    let closed = false;
    let stream: EventSource | null = null;
    setLink("connecting");
    setActionError(null);

    getSnapshot(runId).then((result) => {
      if (closed) return;
      if (result.kind === "missing") {
        setLink("missing");
        return;
      }
      if (result.kind === "error") {
        setActionError(result.message);
        setLink("unreachable");
        return;
      }
      const snap = result.snapshot;
      // Ảnh chụp cho biết trạng thái và commit ban đầu. Các sự kiện sau đó dựng lại toàn bộ từ seq 1.
      dispatch({ type: "reset", runId, sourceUrl: snap.source_url });
      dispatch({ type: "snapshot", commit: snap.commit, latestCommit: null, status: snap.status, kind: snap.kind });

      stream = openEventStream(
        runId,
        (event) => {
          if (closed) return;
          dispatch({ type: "event", event });
          if (event.type === "run.finished") {
            // Máy chủ đóng luồng sau run.finished. Đóng ngay phía trình duyệt để không nối lại vô hạn.
            stream?.close();
            setLink("ended");
          } else {
            setLink("open");
          }
        },
        (isClosed) => {
          if (closed) return;
          // readyState CLOSED: trình duyệt đã bỏ cuộc nối lại. Còn lại thì trình duyệt tự thử lại.
          setLink(isClosed ? "ended" : "reconnecting");
        },
      );
      setLink("open");
    });

    return () => {
      closed = true;
      stream?.close();
    };
  }, [runId]);

  const stop = async () => {
    if (!runId) return;
    const r = await stopRun(runId);
    setActionError(
      r === "stopped"
        ? null
        : r === "already-finished"
          ? "Lượt đã kết thúc."
          : r === "not-found"
            ? "Không tìm thấy lượt này."
            : "Không gửi được lệnh dừng. Kiểm tra API cục bộ.",
    );
  };

  const answer = async (approvalId: string, decision: "approve" | "deny") => {
    const r = await resolveApproval(approvalId, decision);
    setActionError(
      r === "ok"
        ? null
        : r === "already-answered"
          ? "Bạn đã trả lời yêu cầu này rồi."
          : r === "not-found"
            ? "Không tìm thấy yêu cầu duyệt."
            : "Không gửi được câu trả lời. Kiểm tra API cục bộ.",
    );
  };

  return { state: state as RunState, link, actionError, stop, answer };
}
