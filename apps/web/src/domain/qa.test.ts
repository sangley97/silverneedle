import { describe, expect, it } from "vitest";
import { isActive, parseQaRow, questionLength, questionProblem, QA_MAX_CHARS } from "@/domain/qa";

const CITE = { file: "SKILL.md", line: 3, quote: "Dùng để tóm tắt văn bản." };

describe("questionProblem", () => {
  it("không cho gửi câu trống, và chặn câu dài quá 300 ký tự", () => {
    expect(questionProblem("   ")).toBe("Nhập câu hỏi trước khi gửi.");
    expect(questionProblem("a".repeat(QA_MAX_CHARS))).toBeNull();
    expect(questionProblem("a".repeat(QA_MAX_CHARS + 1))).toBe(`Câu hỏi dài quá ${QA_MAX_CHARS} ký tự.`);
  });

  it("đếm theo ký tự, không theo đơn vị mã UTF-16", () => {
    expect(questionLength("😀😀")).toBe(2);
  });
});

describe("parseQaRow", () => {
  it("đọc một câu hỏi đã trả lời, bỏ ý không có trích dẫn hợp lệ", () => {
    const row = parseQaRow({
      qid: "a".repeat(32), question: "Làm gì?", status: "done", reason: "hoàn tất", answer: "",
      commit: "b".repeat(40), label: "Cần xem kỹ", created_at: "2026-12-28T00:00:00+00:00",
      points: [
        { text: "Skill dùng để tóm tắt.", citations: [CITE] },
        { text: "Ý không có căn cứ.", citations: [{ file: "x", line: 0, quote: "q" }] },
      ],
      unknown: ["Không rõ cách cài.", 7],
    });
    expect(row?.status).toBe("done");
    expect(row?.points.map((p) => p.text)).toEqual(["Skill dùng để tóm tắt."]);
    expect(row?.unknown).toEqual(["Không rõ cách cài."]);
    expect(row?.createdAt).toBe("2026-12-28T00:00:00+00:00");
  });

  it("trạng thái lạ hoặc thiếu câu hỏi thì không hiển thị", () => {
    expect(parseQaRow({ qid: "x", question: "q", status: "hacked" })).toBeNull();
    expect(parseQaRow({ qid: "x", status: "done" })).toBeNull();
    expect(parseQaRow("không phải đối tượng")).toBeNull();
  });

  it("đang chờ hoặc đang trả lời là còn hoạt động", () => {
    expect(isActive("queued")).toBe(true);
    expect(isActive("running")).toBe(true);
    expect(isActive("done")).toBe(false);
  });
});
