import { describe, expect, it } from "vitest";
import {
  describeGaps,
  FAILED_TEXT,
  GITLEAKS_FAILED_TEXT,
  GITLEAKS_NOT_FOUND_TEXT,
  insufficientReasons,
  MAX_REASON_LINES,
  NOT_FOUND_TEXT,
  OSV_FAILED_TEXT,
  OSV_NETWORK_TEXT,
  OSV_NOT_FOUND_TEXT,
  summarizeReasons,
} from "@/domain/reasons";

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

describe("describeGaps", () => {
  it("phân tích chạy chưa đầy đủ, dù có dấu hai chấm hay không, hiện câu tiếng Việt", () => {
    const lines = [
      "skillspector: analyzer static_patterns_tool_misuse: status degraded",
      "skillspector: analyzer semantic_x: status: failed",
    ];
    const out = describeGaps(lines);
    expect(out).toEqual([
      {
        text: "Một phân tích của máy quét chạy chưa đầy đủ",
        count: 2,
        originals: lines,
      },
    ]);
  });

  it("dòng không có câu tiếng Việt hiện thông điệp, câu gốc luôn có trong danh sách", () => {
    const out = describeGaps(["skillspector: x.md: some unusual text", "chạy thử: không chạy mã của dự án"]);
    expect(out.map((g) => g.text)).toEqual(["some unusual text", "chạy thử: không chạy mã của dự án"]);
    expect(out[0].originals).toEqual(["skillspector: x.md: some unusual text"]);
  });

  it("hai máy quét cùng báo một file thiếu thành một dòng, đếm hai lần", () => {
    const lines = [
      "install_check: SKILL.md: chạy install.sh nhưng file không có trong skill",
      "skillspector: SKILL.md: chạy install.sh nhưng file không có trong skill",
    ];
    const out = describeGaps(lines);
    expect(out).toHaveLength(1);
    expect(out[0].text).toBe("chạy install.sh nhưng file không có trong skill");
    expect(out[0].count).toBe(2);
    expect(out[0].originals).toEqual(lines);
  });

  it("gom các dòng cùng một câu tiếng Việt và đếm", () => {
    const out = describeGaps([
      "skillspector: big.bin: size_limit reached",
      "skillspector: other.bin: too large",
    ]);
    expect(out).toHaveLength(1);
    expect(out[0].text).toBe("File quá lớn để máy quét đọc hết");
    expect(out[0].count).toBe(2);
  });
});

describe("máy quét không chạy được", () => {
  it("dòng lỗi cũ 'program not found' hiện câu tiếng Việt, không chỉ tên máy quét", () => {
    expect(summarizeReasons(["skillspector: program not found: skillspector"])).toEqual([NOT_FOUND_TEXT]);
  });

  it("câu mới từ máy quét giữ nguyên và có tên máy quét ở đầu dòng", () => {
    const line = "skillspector: Chưa chạy được SkillSpector vì không tìm thấy chương trình. Cài SkillSpector 2.14.0 (start-windows.cmd), hoặc đặt SILVERNEEDLE_SKILLSPECTOR_BIN, rồi chạy lại lượt.";
    expect(summarizeReasons([line])).toEqual([NOT_FOUND_TEXT]);
  });

  it("'Chưa quét' với câu tiếng Anh cũ hiện câu tiếng Việt", () => {
    const out = describeGaps(["skillspector: skill: scanner failed; nothing reliable scanned"]);
    expect(out.map((g) => g.text)).toEqual([FAILED_TEXT]);
  });
});

describe("Gitleaks không chạy được", () => {
  it("giữ câu của Gitleaks, không đổi thành câu của SkillSpector", () => {
    for (const text of [GITLEAKS_NOT_FOUND_TEXT, GITLEAKS_FAILED_TEXT]) {
      expect(summarizeReasons([`gitleaks: ${text}`])).toEqual([text]);
      expect(describeGaps([`gitleaks: skill: ${text}`]).map((g) => g.text)).toEqual([text]);
    }
  });
});

describe("OSV-Scanner", () => {
  it.each([OSV_NOT_FOUND_TEXT, OSV_NETWORK_TEXT, OSV_FAILED_TEXT])("giữ đúng câu của OSV: %s", (sentence) => {
    expect(summarizeReasons([`osv-scanner: ${sentence}`])).toEqual([sentence]);
    expect(summarizeReasons([`osv-scanner: thư viện: ${sentence}`])).toEqual([sentence]);
  });

  it("bỏ cả câu cố định cũ lẫn mới", () => {
    const lines = [
      "thư viện phụ thuộc: không cài và không quét",
      "thư viện phụ thuộc: chỉ tra phiên bản ghi trong file, không cài và không đọc mã thư viện",
    ];
    expect(insufficientReasons([], lines)).toEqual(["Phạm vi quét chưa đầy đủ, máy quét không nêu chi tiết."]);
  });
});
