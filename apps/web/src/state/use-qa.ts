import { useCallback, useEffect, useState } from "react";
import { askQuestion, decideMemory, listQuestions, stopQuestion } from "@/api/client";
import { isActive, QA_POLL_MS, type QaRow } from "@/domain/qa";

// Danh sách câu hỏi của lượt. Đang có câu chưa xong thì hỏi lại sau QA_POLL_MS, đến khi tất cả đã xong.
export function useQa(runId: string | undefined, enabled: boolean) {
  const [rows, setRows] = useState<QaRow[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // Tăng lên để tải lại ngay sau khi hỏi hoặc dừng một câu.
  const [kick, setKick] = useState(0);

  useEffect(() => {
    if (!runId || !enabled) return;
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;

    const load = () => {
      listQuestions(runId).then((result) => {
        if (cancelled) return;
        if (!result.ok) {
          setError(result.message);
          return;
        }
        setError(null);
        setRows(result.rows);
        if (result.rows.some((r) => isActive(r.status))) timer = setTimeout(load, QA_POLL_MS);
      });
    };
    load();
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
  }, [runId, enabled, kick]);

  // Trả về null khi gửi được, hoặc lý do để hiện cho người hỏi.
  const ask = useCallback(
    async (question: string): Promise<string | null> => {
      if (!runId) return "Lượt này không có mã để hỏi.";
      setBusy(true);
      const result = await askQuestion(runId, question);
      setBusy(false);
      setKick((k) => k + 1);
      return result.ok ? null : result.message;
    },
    [runId],
  );

  const stop = useCallback(
    async (qid: string): Promise<void> => {
      if (!runId) return;
      await stopQuestion(runId, qid);
      setKick((k) => k + 1);
    },
    [runId],
  );

  // Trả về null khi quyết được, hoặc lý do. Tải lại dù thành hay bại, để thẻ đúng với máy chủ.
  const decide = useCallback(
    async (qid: string, decision: "approve" | "deny"): Promise<string | null> => {
      if (!runId) return "Lượt này không có mã.";
      const result = await decideMemory(runId, qid, decision);
      setKick((k) => k + 1);
      return result.ok ? null : result.message;
    },
    [runId],
  );

  return { rows, error, busy, ask, stop, decide };
}
