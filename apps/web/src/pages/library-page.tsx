import { Link } from "react-router";
import { LabelBadge } from "@/components/label-badge";
import { LABELS } from "@/domain/labels";
import { checkedDate, KIND_TEXT, linkText, shortCommit } from "@/domain/library";
import { useLibrary } from "@/state/use-library";

// Thư viện: chỉ các lượt đã có kết luận, đọc từ event log qua GET /api/runs.
export function LibraryPage() {
  const library = useLibrary();

  return (
    <>
      <h1 className="mb-1 text-3xl font-extrabold">Thư viện đã kiểm tra</h1>
      <p className="mb-6 text-[var(--soft)]">Các lượt đã có kết luận, mới nhất trước. Mở một dòng để xem kết quả.</p>

      {library.status === "loading" && (
        <p role="status" className="rounded-md border border-[var(--line)] bg-white p-6 text-center text-[var(--soft)]">
          Đang tải thư viện…
        </p>
      )}

      {library.status === "error" && (
        <div role="alert" className="rounded-md border border-[var(--line)] bg-white p-6 text-center">
          <p className="mb-3 text-[var(--bad)]">Không tải được thư viện. {library.message}</p>
          <button
            type="button"
            onClick={library.reload}
            className="rounded-md border border-[var(--line)] px-4 py-2 text-sm font-semibold hover:bg-slate-50"
          >
            Thử lại
          </button>
        </div>
      )}

      {library.status === "ok" && library.rows.length === 0 && (
        <p className="rounded-md border border-dashed border-[var(--line)] bg-white p-6 text-center text-[var(--soft)]">
          Chưa có lượt nào có kết luận. Kiểm tra một skill, plugin hoặc repo ở trang Kiểm tra để thấy nó ở đây.
        </p>
      )}

      {library.status === "ok" && library.rows.length > 0 && (
        <div className="overflow-x-auto rounded-md border border-[var(--line)] bg-white">
          <table className="w-full border-collapse text-sm">
            <caption className="sr-only">Danh sách lượt đã kiểm tra</caption>
            <thead className="bg-slate-50 text-left">
              <tr>
                <th scope="col" className="px-4 py-3 font-semibold">Link</th>
                <th scope="col" className="px-4 py-3 font-semibold">Loại</th>
                <th scope="col" className="px-4 py-3 font-semibold">Nhãn</th>
                <th scope="col" className="px-4 py-3 font-semibold">Commit</th>
                <th scope="col" className="px-4 py-3 font-semibold">Ngày kiểm tra</th>
                <th scope="col" className="px-4 py-3 font-semibold"><span className="sr-only">Kết quả</span></th>
              </tr>
            </thead>
            <tbody>
              {library.rows.map((r) => (
                <tr key={r.runId} className="border-t border-[var(--line)] align-top">
                  <td className="mono px-4 py-3 break-all">
                    <a href={r.sourceUrl} target="_blank" rel="noopener noreferrer" className="underline">
                      {linkText(r.sourceUrl)}
                    </a>
                  </td>
                  <td className="px-4 py-3">{KIND_TEXT[r.kind]}</td>
                  <td className="px-4 py-3"><LabelBadge label={r.label} /></td>
                  <td className="mono px-4 py-3" title={r.commit}>{shortCommit(r.commit)}</td>
                  <td className="px-4 py-3 whitespace-nowrap">{checkedDate(r.checkedAt)}</td>
                  <td className="px-4 py-3 whitespace-nowrap">
                    <Link to={`/runs/${encodeURIComponent(r.runId)}/result`} className="font-semibold underline">
                      Mở kết quả
                    </Link>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <p className="mt-4 text-xs text-[var(--muted)]">
        Nhãn có thể gồm: {Object.values(LABELS).join(" · ")}.
      </p>
    </>
  );
}
