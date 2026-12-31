import { useRef, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";
import { Button } from "@/components/ui/button";
import { LabelBadge } from "@/components/label-badge";
import { NeedleScene } from "@/components/needle";
import { createRun } from "@/api/client";
import { latestRunFor, linkText } from "@/domain/library";
import { EXAMPLE_LINKS } from "@/lib/examples";
import { checkUrl } from "@/lib/check-url";
import { useLibrary } from "@/state/use-library";

const BENEFITS = [
  ["Nhãn có bằng chứng", "Mỗi cảnh báo chỉ đúng file và dòng, kèm phần nào chưa quét."],
  ["Hướng dẫn tiếng Việt", "Skill làm gì, khi nào nên dùng và bắt đầu ra sao."],
  ["Hỏi thêm", "Trả lời theo nội dung repo. Không tìm thấy thì nói không có."],
] as const;

export function CheckPage() {
  const [value, setValue] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const navigate = useNavigate();
  const library = useLibrary();
  // Thư viện đang tải hoặc lỗi thì thẻ mẫu không có nhãn.
  const rows = library.status === "ok" ? library.rows : [];

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const err = checkUrl(value);
    if (err) {
      setError(err);
      return;
    }
    setBusy(true);
    const made = await createRun(value.trim(), "skill");
    setBusy(false);
    if (!made.ok) {
      setError(made.message);
      return;
    }
    navigate(`/runs/${made.runId}`);
  };

  // Chỉ điền link và đưa con trỏ tới ô nhập; người dùng tự bấm Kiểm tra.
  const fill = (link: string) => {
    setValue(link);
    setError(null);
    input.current?.focus();
  };

  return (
    <>
      <div className="bg-[var(--gun)] text-[var(--on-gun)]">
        <div className="wrap grid items-center gap-5 pb-11 pt-9 min-[700px]:grid-cols-[1.25fr_0.75fr] min-[700px]:py-12">
          <div className="min-w-0">
            <h1 className="text-[clamp(32px,5.6vw,56px)] font-bold tracking-tight">Biết rõ skill trước khi cài</h1>
            <p className="mb-6 mt-3.5 max-w-[46ch] text-[var(--soft-on-gun)]">
              Dán link GitHub. SilverNeedle đọc mã, chỉ ra chỗ đáng ngờ và giải thích bằng tiếng Việt.
            </p>
            <form
              onSubmit={submit}
              noValidate
              className="flex flex-col gap-2 rounded-frame bg-[var(--surface)] p-[7px] min-[480px]:flex-row"
            >
              <label className="sr-only" htmlFor="repo-url">Link repo GitHub</label>
              <input
                id="repo-url"
                ref={input}
                value={value}
                onChange={(e) => {
                  setValue(e.target.value);
                  if (error) setError(null);
                }}
                placeholder="https://github.com/tên/repo"
                aria-invalid={error ? true : undefined}
                aria-describedby={error ? "url-error" : undefined}
                className="min-w-0 flex-1 rounded-control bg-transparent px-2.5 py-2 font-mono text-sm text-[var(--ink)]"
              />
              <Button type="submit" disabled={busy} className="py-2.5">{busy ? "Đang gửi…" : "Kiểm tra"}</Button>
            </form>
            {error && (
              <p id="url-error" role="alert" className="mt-2 text-sm font-medium text-[var(--bad-on-gun)]">
                <span aria-hidden="true">✕ </span>
                {error}
              </p>
            )}
            <p className="mt-3 text-xs text-[var(--soft-on-gun)]">Chỉ đọc, không chạy mã trong repo.</p>
          </div>
          <NeedleScene className="mx-auto max-w-[380px]" />
        </div>
      </div>

      <div className="wrap pb-10">
        <section aria-labelledby="ex-title" className="pt-9">
          <h2 id="ex-title" className="mb-3.5 text-[22px] font-bold">Thử với repo đã kiểm tra</h2>
          <ul className="grid gap-3 min-[700px]:grid-cols-3">
            {EXAMPLE_LINKS.map((link, i) => {
              const [owner, repo] = linkText(link).split("/");
              const run = latestRunFor(rows, link);
              return (
                <li
                  key={link}
                  className="flex min-w-0 flex-col items-start gap-2 rounded-frame border border-[var(--line)] bg-[var(--surface)] p-4"
                >
                  {run && <LabelBadge label={run.label} />}
                  <p id={`ex-${i}`} className="min-w-0 max-w-full">
                    <span className="block font-semibold [overflow-wrap:anywhere]">{repo}</span>
                    <span className="mono block text-[var(--soft)]">{owner}</span>
                  </p>
                  <div className="mt-auto flex flex-wrap items-center gap-x-4 gap-y-2 pt-1">
                    <Button variant="outline" onClick={() => fill(link)} aria-describedby={`ex-${i}`}>
                      Dùng link này
                    </Button>
                    {run && (
                      <Link
                        to={`/runs/${encodeURIComponent(run.runId)}/result`}
                        aria-describedby={`ex-${i}`}
                        className="text-sm font-semibold underline"
                      >
                        Xem kết quả
                      </Link>
                    )}
                  </div>
                </li>
              );
            })}
          </ul>
        </section>

        <section aria-labelledby="get-title" className="pt-9">
          <h2 id="get-title" className="mb-3.5 text-[22px] font-bold">Bạn nhận được gì</h2>
          <div className="grid gap-5 min-[700px]:grid-cols-3">
            {BENEFITS.map(([title, text]) => (
              <div key={title}>
                <h3 className="mb-1 text-[17px] font-bold">{title}</h3>
                <p className="text-[var(--soft)]">{text}</p>
              </div>
            ))}
          </div>
        </section>
      </div>
    </>
  );
}
