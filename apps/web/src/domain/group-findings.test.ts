import { describe, expect, it } from "vitest";
import type { FindingInfo } from "@/state/run-reducer";
import { groupFindings } from "@/domain/group-findings";

const finding = (seq: number, note: string | null, file: string | null, line: number | null): FindingInfo => ({
  seq,
  note,
  file,
  line,
  scanner: "skillspector",
  ruleId: "AS3",
  severity: "HIGH",
  kind: "other",
  tier: "note",
});

describe("groupFindings", () => {
  it("cùng câu thì một nhóm, giữ thứ tự và không bỏ vị trí nào, kể cả vị trí lặp", () => {
    const groups = groupFindings([
      finding(1, "Câu A", "README.md", 3),
      finding(2, "Câu B", "a.py", 1),
      finding(3, "Câu A", "README.md", 9),
      finding(4, "Câu A", "README.md", 9),
      finding(5, "Câu A", null, null),
    ]);
    expect(groups).toEqual([
      { text: "Câu A", count: 4, places: ["README.md:3", "README.md:9", "README.md:9"] },
      { text: "Câu B", count: 1, places: ["a.py:1"] },
    ]);
  });

  it("không có câu thì gom theo mã luật và mức độ", () => {
    expect(groupFindings([finding(1, null, "a", null)])).toEqual([{ text: "AS3 · HIGH", count: 1, places: ["a"] }]);
  });
});
