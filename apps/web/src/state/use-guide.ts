import { useEffect, useState } from "react";
import { getGuide } from "@/api/client";
import type { GuideResponse } from "@/domain/guide";
import type { RunStatus } from "./run-reducer";

// Tải hướng dẫn khi lượt đã kết thúc. Trong lúc chạy thì chưa có gì để tải.
export function useGuide(runId: string | undefined, runStatus: RunStatus) {
  const [guide, setGuide] = useState<GuideResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!runId || runStatus === "running") return;
    let cancelled = false;
    getGuide(runId).then((result) => {
      if (cancelled) return;
      if (result.kind === "ok") {
        setGuide(result.guide);
        setError(null);
      } else {
        setError(result.message);
      }
    });
    return () => {
      cancelled = true;
    };
  }, [runId, runStatus]);

  return { guide, error };
}
