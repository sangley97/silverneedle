import { describe, expect, it } from "vitest";
import { MAX_REASON_LINES, summarizeReasons } from "@/domain/reasons";

const LP = "skillspector: scripts/file.py: Without declared permissions the skill's intent is opaque.";

describe("summarizeReasons", () => {
  it("gom các dòng giống nhau thành một dòng kèm số lần", () => {
    const lines = Array.from({ length: 19 }, (_, i) => `skillspector: part${i}.py: Without declared permissions the skill's intent is opaque.`);
    expect(summarizeReasons(lines)).toEqual(["Skill không khai báo quyền nên khó biết ý định của nó (19 lần)"]);
  });

  it("viết tiếng Việt cho lý do máy quét hay gặp, và giữ nguyên lý do lạ", () => {
    expect(summarizeReasons([LP])).toEqual(["Skill không khai báo quyền nên khó biết ý định của nó"]);
    expect(summarizeReasons(["skillspector: big.bin: size_limit reached"])).toEqual([
      "File quá lớn để máy quét đọc hết",
    ]);
    expect(summarizeReasons(["skillspector: x.md: some unusual text"])).toEqual(["some unusual text"]);
  });

  it("phân tích chạy chưa đầy đủ có câu tiếng Việt", () => {
    expect(summarizeReasons(["skillspector: analyzer static_patterns_tool_misuse: status degraded"])).toEqual([
      "Một phân tích của máy quét chạy chưa đầy đủ",
    ]);
  });

  it("gom dòng đường dẫn không khớp của pdf thành một câu tiếng Việt", () => {
    const line = "skillspector: SKILL.md: A local path-like reference does not match any bundled artifact, such as a file the skill writes at runtime.";
    expect(summarizeReasons([line, line, line])).toEqual([
      "Một đường dẫn trong SKILL.md không khớp file nào trong skill, nên không kiểm tra được (3 lần)",
    ]);
  });

  it("bỏ dòng phân tích LLM đang tắt và dòng chỉ quét thư mục", () => {
    expect(summarizeReasons([
      "các phân tích bằng LLM: đang tắt nên không chạy: semantic_x",
      "scan: chỉ quét thư mục pkg; phần còn lại của repo chưa xem",
    ])).toEqual([]);
  });

  it("chỉ hiện tối đa năm dòng rồi gom phần còn lại", () => {
    const lines = Array.from({ length: 8 }, (_, i) => `skillspector: f.md: unusual message ${i}`);
    const out = summarizeReasons(lines);
    expect(out).toHaveLength(MAX_REASON_LINES + 1);
    expect(out[MAX_REASON_LINES]).toBe("và 3 lý do khác");
  });
});
