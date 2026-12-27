import { useState } from "react";
import { useNavigate } from "react-router";
import { Button } from "@/components/ui/button";
import { Alert } from "@/components/ui/alert";
import { createRun } from "@/api/client";
import { isLinkableDir, skillTreeUrl } from "@/lib/skill-links";

// Repo có nhiều skill: cả repo đã được quét, và mỗi skill có nút kiểm tra riêng qua link /tree/<commit>/<thư mục>.
export function SkillList({
  sourceUrl,
  commit,
  skills,
  total,
}: {
  sourceUrl: string;
  commit: string;
  skills: string[];
  total: number;
}) {
  const navigate = useNavigate();
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  if (total < 2) return null;

  const check = async (dir: string) => {
    setBusy(dir);
    setError(null);
    const made = await createRun(skillTreeUrl(sourceUrl, commit, dir), "skill");
    setBusy(null);
    if (!made.ok) {
      setError(made.message);
      return;
    }
    navigate(`/runs/${made.runId}`);
  };

  const heading = total > skills.length ? `Repo có ${total} skill, hiện ${skills.length}` : `Repo có ${total} skill`;
  return (
    <section aria-labelledby="skills-title">
      <h2 id="skills-title" className="mb-1 font-bold">{heading}</h2>
      <p className="mb-2 text-sm text-[var(--soft)]">Cả repo đã được quét ở trên. Mỗi skill có thể kiểm tra riêng.</p>
      <ul className="space-y-2">
        {skills.map((dir) => (
          <li key={dir} className="flex items-center justify-between gap-3">
            <span className="mono text-sm">{dir}</span>
            {isLinkableDir(dir) ? (
              <Button type="button" disabled={busy !== null} onClick={() => check(dir)}>
                {busy === dir ? "Đang gửi…" : "Kiểm tra skill này"}
              </Button>
            ) : (
              <span className="text-xs text-[var(--soft)]">Không tạo được link riêng: tên thư mục có dấu cách hoặc chữ có dấu.</span>
            )}
          </li>
        ))}
      </ul>
      {error && <Alert tone="bad" role="alert" className="mt-2">{error}</Alert>}
    </section>
  );
}
