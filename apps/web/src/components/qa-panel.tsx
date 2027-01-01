import { useEffect, useRef, useState, type FormEvent } from "react";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Citations } from "@/components/citations";
import { MemoryCard } from "@/components/memory-card";
import { useQa } from "@/state/use-qa";
import { isActive, memoryNote, QA_MAX_CHARS, QA_STATUS_TEXT, questionLength, questionProblem, type QaRow } from "@/domain/qa";

// Câu gợi ý khi chưa có câu hỏi nào; bấm là gửi. Không gợi ý câu về cài đặt hay an toàn.
const SUGGESTIONS = ["Skill này dùng khi nào?", "Skill này đọc hoặc sửa file nào?", "Skill này có giới hạn gì?"];

// Hỏi thêm về skill. Câu trả lời chỉ gồm ý có trích dẫn file và dòng; nhãn không đổi vì câu trả lời.
export function QaPanel({ runId, enabled }: { runId: string; enabled: boolean }) {
  const qa = useQa(runId, enabled);
  const [text, setText] = useState("");
  const [problem, setProblem] = useState<string | null>(null);

  const input = useRef<HTMLTextAreaElement>(null);

  const send = async (question: string) => {
    const bad = questionProblem(question);
    setProblem(bad);
    if (bad) return false;
    const failure = await qa.ask(question.trim());
    setProblem(failure);
    return !failure;
  };

  const onSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (await send(text)) setText("");
  };

  // Nút gợi ý biến mất khi đã có câu hỏi, nên đưa con trỏ về ô nhập trước khi gửi.
  const suggest = (question: string) => {
    input.current?.focus();
    void send(question);
  };

  return (
    <section aria-labelledby="qa-title" className="space-y-3">
      <h2 id="qa-title" className="text-[17px] font-bold">Hỏi thêm về skill này</h2>
      {!enabled && <p className="text-sm text-[var(--muted)]">Hỏi đáp mở khi lượt đã có kết luận.</p>}
      {enabled && qa.rows.length === 0 && (
        <ul className="space-y-1.5">
          {SUGGESTIONS.map((q) => (
            <li key={q}>
              <button
                type="button"
                disabled={qa.busy}
                onClick={() => suggest(q)}
                className="w-full cursor-pointer rounded-control border border-[var(--line)] px-3 py-2 text-left text-sm hover:border-[var(--gun)] disabled:opacity-50"
              >
                {q}
              </button>
            </li>
          ))}
        </ul>
      )}
      <form onSubmit={onSubmit} className="space-y-2">
        <label htmlFor="qa-input" className="sr-only">Câu hỏi</label>
        <textarea
          id="qa-input"
          ref={input}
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
          <QaItem
            key={row.qid}
            row={row}
            onStop={() => qa.stop(row.qid)}
            onDecide={(decision) => qa.decide(row.qid, decision)}
          />
        ))}
      </ol>
    </section>
  );
}

function QaItem({
  row,
  onStop,
  onDecide,
}: {
  row: QaRow;
  onStop: () => void;
  onDecide: (decision: "approve" | "deny") => Promise<string | null>;
}) {
  // Quyết xong thì thẻ biến mất, nên đưa con trỏ tới dòng kết quả để người dùng bàn phím không bị lạc chỗ.
  const note = useRef<HTMLParagraphElement>(null);
  const [decided, setDecided] = useState(false);
  const noteText = memoryNote(row.memory);
  useEffect(() => {
    if (decided && noteText) {
      note.current?.focus();
      setDecided(false);
    }
  }, [decided, noteText]);

  return (
    <li className="space-y-2 border-t border-[var(--line)] pt-3 text-sm [overflow-wrap:anywhere]">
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
      {row.memory?.proposal && (
        <MemoryCard
          id={row.qid}
          proposal={row.memory.proposal}
          onDecide={async (decision) => {
            const failure = await onDecide(decision);
            if (!failure) setDecided(true);
            return failure;
          }}
        />
      )}
      {noteText && (
        <p ref={note} tabIndex={-1} role="status" className="text-xs text-[var(--muted)]">
          {noteText}
        </p>
      )}
      {row.answer && <p className="whitespace-pre-line">{row.answer}</p>}
      {row.points.length > 0 && (
        <ul className="space-y-2">
          {row.points.map((p, i) => (
            <li key={i}>
              <p>{p.text}</p>
              <Citations citations={p.citations} />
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
