import type { ApprovalInfo } from "@/state/run-reducer";
import { Button } from "@/components/ui/button";

export function ApprovalCard({
  approval,
  onAnswer,
}: {
  approval: ApprovalInfo;
  onAnswer: (id: string, decision: "approve" | "deny") => void;
}) {
  return (
    <section
      aria-labelledby={`apr-${approval.approvalId}`}
      className="rounded-frame border-2 border-[var(--warn)] bg-[var(--warn-bg)] p-4"
    >
      <h2 id={`apr-${approval.approvalId}`} className="text-base font-bold">
        Cần bạn duyệt: {approval.action}
      </h2>
      <p className="mt-1 text-sm">Lý do: {approval.reason}</p>
      <p className="mono mt-1 text-[var(--muted)]">{approval.approvalId}</p>
      <div className="mt-3 flex gap-2">
        <Button onClick={() => onAnswer(approval.approvalId, "approve")}>Duyệt</Button>
        <Button variant="outline" onClick={() => onAnswer(approval.approvalId, "deny")}>
          Từ chối
        </Button>
      </div>
    </section>
  );
}
