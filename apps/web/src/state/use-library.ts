import { useCallback, useEffect, useState } from "react";
import { listLibrary } from "@/api/client";
import type { LibraryRow } from "@/domain/library";

export type LibraryState =
  | { status: "loading" }
  | { status: "ok"; rows: LibraryRow[] }
  | { status: "error"; message: string };

// Danh sách thư viện. Tải lại khi gọi reload (nút thử lại).
export function useLibrary(): LibraryState & { reload: () => void } {
  const [state, setState] = useState<LibraryState>({ status: "loading" });
  const [kick, setKick] = useState(0);

  useEffect(() => {
    let cancelled = false;
    listLibrary().then((result) => {
      if (cancelled) return;
      setState(result.ok ? { status: "ok", rows: result.rows } : { status: "error", message: result.message });
    });
    return () => {
      cancelled = true;
    };
  }, [kick]);

  const reload = useCallback(() => {
    setState({ status: "loading" });
    setKick((k) => k + 1);
  }, []);

  return { ...state, reload };
}
