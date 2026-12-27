import { useState } from "react";
import { useNavigate } from "react-router";
import { Button } from "@/components/ui/button";
import { Alert } from "@/components/ui/alert";
import { createRun } from "@/api/client";
import { skillTreeUrl } from "@/lib/skill-links";

// Repo có nhiều skill: cả repo đã được quét, và mỗi skill có nút kiểm tra riêng qua link /tree/<commit>/<thư mục>.
export function SkillList({ sourceUrl, commit, skills }: { sourceUrl: string; commit: string; skills: string[] }) {
  const navigate = useNavigate();
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  if (skills.length < 2) return null;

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

  return (
    <section aria-labelledby="skills-title">
      <h2 id="skills-title" className="mb-1 font-bold">Repo có {skills.length} skill</h2>
      <p className="mb-2 text-sm text-[var(--soft)]">Cả repo đã được quét ở trên. Mỗi skill có thể kiểm tra riêng.</p>
      <ul className="space-y-2">
        {skills.map((dir) => (
          <li key={dir} className="flex items-center justify-between gap-3">
            <span className="mono text-sm">{dir}</span>
            <Button type="button" disabled={busy !== null} onClick={() => check(dir)}>
              {busy === dir ? "Đang gửi…" : "Kiểm tra skill này"}
            </Button>
          </li>
        ))}
      </ul>
      {error && <Alert tone="bad" role="alert" className="mt-2">{error}</Alert>}
    </section>
  );
}
