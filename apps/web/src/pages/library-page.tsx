import { useState } from "react";
import { Link } from "react-router";
import { LabelBadge } from "@/components/label-badge";
import { Button, buttonVariants } from "@/components/ui/button";
import { LABEL_STYLE, LABELS, type LabelKey } from "@/domain/labels";
import {
  checkedDate,
  countByLabel,
  filterByLabel,
  linkText,
  shortCommit,
  type LabelFilter,
  type LibraryRow,
} from "@/domain/library";
import { useLibrary } from "@/state/use-library";
import { cn } from "@/lib/utils";

const PANEL = "rounded-frame border border-[var(--line)] bg-[var(--surface)] p-6 text-center";

// Thư viện: chỉ các lượt đã có kết luận, đọc từ event log qua GET /api/runs.
export function LibraryPage() {
  const library = useLibrary();

  return (
    <>
      <div className="mb-5 flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-[clamp(26px,4.4vw,38px)] font-bold tracking-tight">Thư viện</h1>
          <p className="mt-1 text-[var(--soft)]">Các repo đã kiểm tra trên máy này, mới nhất trước.</p>
        </div>
        <Link to="/" className={cn(buttonVariants(), "w-full min-[480px]:w-auto")}>
          Kiểm tra repo mới
        </Link>
      </div>

      {library.status === "loading" && (
        <p role="status" className={cn(PANEL, "text-[var(--soft)]")}>
          Đang tải thư viện…
        </p>
      )}

      {library.status === "error" && (
        <div role="alert" className={PANEL}>
          <p className="mb-3 text-[var(--bad)]">Không tải được thư viện. {library.message}</p>
          <Button variant="outline" onClick={library.reload}>
            Thử lại
          </Button>
        </div>
      )}

      {library.status === "ok" &&
        (library.rows.length === 0 ? (
          <p className={cn(PANEL, "border-dashed text-[var(--soft)]")}>
            Chưa có lượt nào có kết luận. Kiểm tra một skill, plugin hoặc repo ở trang Kiểm tra để thấy nó ở đây.
          </p>
        ) : (
          <Rows rows={library.rows} />
        ))}
    </>
  );
}

function Rows({ rows }: { rows: LibraryRow[] }) {
  const [filter, setFilter] = useState<LabelFilter>("all");
  const counts = countByLabel(rows);
  const shown = filterByLabel(rows, filter);
  const options: LabelFilter[] = ["all", ...(Object.keys(LABELS) as LabelKey[])];

  return (
    <>
      <div role="group" aria-label="Lọc theo nhãn" className="mb-3.5 flex flex-wrap gap-2">
        {options.map((key) => (
          <button
            key={key}
            type="button"
            aria-pressed={filter === key}
            onClick={() => setFilter(key)}
            className={cn(
              "cursor-pointer rounded-control border px-3 py-1.5 text-left text-sm",
              filter === key
                ? "border-[var(--gun)] bg-[var(--gun)] text-[var(--on-gun)]"
                : "border-[var(--line)] bg-[var(--surface)] hover:border-[var(--gun)]",
            )}
          >
            {key === "all" ? (
              `Tất cả (${rows.length})`
            ) : (
              <>
                <span aria-hidden="true" className="mr-1.5">{LABEL_STYLE[key].icon}</span>
                {`${LABELS[key]} (${counts[key]})`}
              </>
            )}
          </button>
        ))}
      </div>
      <p role="status" className="sr-only">
        Đang hiện {shown.length} lượt.
      </p>

      {shown.length === 0 ? (
        <p className={cn(PANEL, "border-dashed text-[var(--soft)]")}>Chưa có lượt nào mang nhãn này.</p>
      ) : (
        <ul aria-label="Danh sách lượt đã kiểm tra" className="grid gap-2">
          {shown.map((r) => {
            const name = linkText(r.sourceUrl);
            return (
              <li
                key={r.runId}
                className="grid min-w-0 gap-x-4 gap-y-2 rounded-frame border border-[var(--line)] bg-[var(--surface)] px-[18px] py-[15px] md:grid-cols-[minmax(0,1fr)_minmax(0,19rem)_auto] md:items-center"
              >
                <div className="min-w-0">
                  <Link
                    to={`/runs/${encodeURIComponent(r.runId)}/result`}
                    className="text-base font-semibold underline [overflow-wrap:anywhere]"
                  >
                    {name}
                  </Link>
                  <p className="mono text-[var(--soft)]" title={r.commit}>commit {shortCommit(r.commit)}</p>
                </div>
                <div>
                  <LabelBadge label={r.label} />
                </div>
                <div className="flex items-center justify-between gap-4 text-sm text-[var(--soft)] md:justify-end">
                  <span className="whitespace-nowrap">{checkedDate(r.checkedAt)}</span>
                  <a href={r.sourceUrl} target="_blank" rel="noopener noreferrer" className="underline">
                    GitHub<span className="sr-only">: {name}</span> <span aria-hidden="true">↗</span>
                  </a>
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </>
  );
}
