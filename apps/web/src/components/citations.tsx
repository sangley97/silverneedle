import { useState } from "react";
import type { GuideCitation } from "@/domain/guide";

// file:dòng luôn hiện; bấm vào thì mở câu trích. Câu trích lấy từ repo nên chỉ hiện dạng chữ.
export function Citations({ citations }: { citations: GuideCitation[] }) {
  return (
    <ul className="mt-1.5 space-y-1">
      {citations.map((c, i) => (
        <li key={i}>
          <Citation citation={c} />
        </li>
      ))}
    </ul>
  );
}

function Citation({ citation }: { citation: GuideCitation }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        className="mono cursor-pointer rounded-tag bg-[var(--background)] px-2 py-0.5 text-left text-[var(--soft)] hover:text-[var(--ink)]"
      >
        {citation.file}:{citation.line}
      </button>
      {open && <p className="mono mt-1 rounded-tag bg-[var(--background)] px-3 py-2">“{citation.quote}”</p>}
    </>
  );
}
