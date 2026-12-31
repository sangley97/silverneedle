import type { FindingInfo } from "@/state/run-reducer";
import { formatLocation } from "@/lib/location";

export interface FindingGroup {
  text: string;
  count: number;
  // Mọi vị trí file:dòng, theo thứ tự phát hiện, kể cả vị trí lặp. Phát hiện không gắn file thì không có mục.
  places: string[];
}

// Gom các phát hiện cùng câu thành một mục.
export function groupFindings(findings: FindingInfo[]): FindingGroup[] {
  const groups = new Map<string, FindingGroup>();
  for (const f of findings) {
    const text = f.note ?? `${f.ruleId} · ${f.severity}`;
    const group = groups.get(text) ?? { text, count: 0, places: [] };
    group.count += 1;
    const where = formatLocation(f.file, f.line);
    if (where) group.places.push(where);
    groups.set(text, group);
  }
  return [...groups.values()];
}
