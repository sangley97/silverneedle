import { useEffect, useState } from "react";
import { getGuide } from "@/api/client";
import { isGuideMissing, type GuideResponse } from "@/domain/guide";
import type { RunStatus } from "./run-reducer";

// Hướng dẫn đang được viết thì hỏi lại sau 2 giây, đến khi có kết quả hoặc lượt kết thúc không còn bước này.
export const GUIDE_POLL_MS = 2000;

export function useGuide(runId: string | undefined, runStatus: RunStatus) {
  const [guide, setGuide] = useState<GuideResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!runId) return;
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;

    const load = () => {
      getGuide(runId).then((result) => {
        if (cancelled) return;
        if (result.kind === "error") {
          setError(result.message);
          return;
        }
        setError(null);
        setGuide(result.guide);
        if (isGuideMissing(result.guide) && result.guide.status === "pending") {
          timer = setTimeout(load, GUIDE_POLL_MS);
        }
      });
    };
    load();
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
  }, [runId, runStatus]);

  return { guide, error };
}
