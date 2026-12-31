import { useState, type FormEvent } from "react";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { useQa } from "@/state/use-qa";
import { isActive, memoryNote, QA_MAX_CHARS, QA_STATUS_TEXT, questionLength, questionProblem, type QaRow } from "@/domain/qa";

// Hỏi thêm về skill. Câu trả lời chỉ gồm ý có trích dẫn file và dòng; nhãn không đổi vì câu trả lời.
export function QaPanel({ runId, enabled }: { runId: string; enabled: boolean }) {
  const qa = useQa(runId, enabled);
  const [text, setText] = useState("");
  const [problem, setProblem] = useState<string | null>(null);

  const onSubmit = async (e: FormEvent) => {
    e.preventDefault();
    const bad = questionProblem(text);
    setProblem(bad);
    if (bad) return;
    const failure = await qa.ask(text.trim());
    setProblem(failure);
    if (!failure) setText("");
  };

  return (
    <section aria-labelledby="qa-title" className="space-y-3">
      <h2 id="qa-title" className="font-bold">Hỏi thêm về skill này</h2>
      {!enabled && <p className="text-sm text-[var(--muted)]">Hỏi đáp mở khi lượt đã có kết luận.</p>}
      <form onSubmit={onSubmit} className="space-y-2">
        <label htmlFor="qa-input" className="sr-only">Câu hỏi</label>
        <textarea
          id="qa-input"
          rows={2}
          maxLength={QA_MAX_CHARS}
          value={text}
          disabled={!enabled}
          onChange={(e) => setText(e.target.value)}
          placeholder="Ví dụ: skill này làm gì trước tiên?"
          className="w-full rounded-control border border-[var(--line)] bg-[var(--surface)] px-3 py-2 text-sm disabled:bg-slate-100"
        />
        <div className="flex items-center justify-between gap-3 text-xs text-[var(--muted)]">
          <span>{questionLength(text)} / {QA_MAX_CHARS} ký tự</span>
          <Button type="submit" disabled={!enabled || qa.busy}>
            {qa.busy ? "Đang gửi…" : "Hỏi"}
          </Button>
        </div>
      </form>
      {problem && <Alert tone="bad">{problem}</Alert>}
      {qa.error && <Alert tone="bad">Không tải được câu hỏi: {qa.error}</Alert>}
      <ol className="space-y-4">
        {[...qa.rows].reverse().map((row) => (
          <QaItem key={row.qid} row={row} onStop={() => qa.stop(row.qid)} />
        ))}
      </ol>
    </section>
  );
}

function QaItem({ row, onStop }: { row: QaRow; onStop: () => void }) {
  return (
    <li className="space-y-2 border-t border-[var(--line)] pt-3 text-sm">
      <div className="flex items-start justify-between gap-3">
        <p className="font-bold">{row.question}</p>
        {isActive(row.status) && (
          <Button variant="outline" onClick={onStop} className="shrink-0 px-3 py-1 text-xs">
            Dừng
          </Button>
        )}
      </div>
      <p className="text-xs text-[var(--muted)]" role="status">
        {QA_STATUS_TEXT[row.status]}
        {row.status !== "done" && row.reason ? `: ${row.reason}` : ""}
      </p>
      {memoryNote(row.memory) && <p className="text-xs text-[var(--muted)]">{memoryNote(row.memory)}</p>}
      {row.answer && <p className="whitespace-pre-line">{row.answer}</p>}
      {row.points.length > 0 && (
        <ul className="space-y-2">
          {row.points.map((p, i) => (
            <li key={i}>
              <p>{p.text}</p>
              <ul className="mono mt-1 space-y-0.5 text-xs text-[var(--muted)]">
                {p.citations.map((c, j) => (
                  <li key={j}>
                    {c.file}:{c.line} · “{c.quote}”
                  </li>
                ))}
              </ul>
            </li>
          ))}
        </ul>
      )}
      {row.unknown.length > 0 && (
        <div>
          <p className="font-bold">Chưa biết</p>
          <ul className="list-disc pl-5">
            {row.unknown.map((u, i) => (
              <li key={i}>{u}</li>
            ))}
          </ul>
        </div>
      )}
    </li>
  );
}
