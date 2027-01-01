import { useState } from "react";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import type { QaProposal } from "@/domain/qa";

// Hỏi trước khi ghi: hiện đúng nội dung sẽ ghi. Trang chỉ gửi quyết định, máy chủ ghi đề xuất đã lưu ở máy chủ.
export function MemoryCard({
  id,
  proposal,
  onDecide,
}: {
  id: string;
  proposal: QaProposal;
  onDecide: (decision: "approve" | "deny") => Promise<string | null>;
}) {
  const [sending, setSending] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  const decide = async (decision: "approve" | "deny") => {
    setSending(true);
    const failure = await onDecide(decision);
    setProblem(failure);
    setSending(false);
  };

  return (
    <section
      aria-labelledby={`mem-${id}`}
      className="space-y-2 rounded-frame border-2 border-[var(--warn)] bg-[var(--warn-bg)] p-3"
    >
      <h3 id={`mem-${id}`} className="font-bold">Ghi nhớ nội dung này?</h3>
      <p className="whitespace-pre-wrap rounded-control border border-[var(--line)] bg-[var(--surface)] px-3 py-2">
        {proposal.text}
      </p>
      <p className="text-xs text-[var(--muted)]">
        Khoá: {proposal.key}.{proposal.replaces ? " Sẽ thay mục đang có cùng khoá." : ""}
      </p>
      {problem && <Alert tone="bad">{problem}</Alert>}
      <div className="flex gap-2">
        <Button disabled={sending} onClick={() => void decide("approve")}>Duyệt</Button>
        <Button variant="outline" disabled={sending} onClick={() => void decide("deny")}>
          Từ chối
        </Button>
      </div>
    </section>
  );
}
