import { describe, expect, it } from "vitest";
import { isActive, memoryNote, parseQaRow, questionLength, questionProblem, QA_MAX_CHARS } from "@/domain/qa";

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

describe("memoryNote", () => {
  it("nói rõ mục đã lưu, mục bị từ chối, và không nói gì khi không có ghi nhớ", () => {
    expect(memoryNote({ saved: "saved reply-length: created", linesRead: 1, proposal: null })).toBe("Đã lưu vào ghi nhớ: «reply-length».");
    expect(memoryNote({ saved: "refused: proposal is not a verbatim part of the question", linesRead: 0, proposal: null }))
      .toBe("Chưa lưu vào ghi nhớ: không xác định được phần cần nhớ trong câu hỏi.");
    expect(memoryNote({ saved: "", linesRead: 0, proposal: null })).toBeNull();
    expect(memoryNote({ saved: "", linesRead: 2, proposal: null })).toBe("Đã dùng ghi nhớ để chọn cách trả lời.");
    expect(memoryNote(null)).toBeNull();
  });

  it("đề xuất đang chờ: đọc đúng nội dung, và dòng ghi chú chỉ hiện khi không có thẻ", () => {
    const proposal = { key: "reply-length", text: "trả lời ngắn", replaces: true };
    const base = { qid: "a".repeat(32), question: "x", status: "done", points: [], unknown: [] };
    const mine = parseQaRow({ ...base, memory: { saved: "proposed", lines_read: 0, proposal } });
    expect(mine?.memory?.proposal).toEqual(proposal);
    expect(memoryNote(mine!.memory)).toBeNull();
    const other = parseQaRow({ ...base, memory: { saved: "proposed", lines_read: 0 } });
    expect(memoryNote(other!.memory)).toBe("Đề xuất ghi nhớ đang chờ người hỏi duyệt.");
    expect(memoryNote({ saved: "rejected", linesRead: 0, proposal: null })).toBe("Đã từ chối, không ghi nhớ nội dung này.");
    expect(memoryNote({ saved: "expired", linesRead: 0, proposal: null })).toBe("Đề xuất ghi nhớ đã quá 24 giờ nên đã bỏ.");
    const broken = parseQaRow({ ...base, memory: { saved: "proposed", lines_read: 0, proposal: { key: 1 } } });
    expect(broken?.memory?.proposal).toBeNull();
  });

  it("parseQaRow đọc ghi nhớ của câu hỏi, và không đọc nội dung ghi nhớ", () => {
    const row = parseQaRow({
      qid: "a".repeat(32), question: "Ghi nhớ: trả lời ngắn", status: "done", reason: "hoàn tất", answer: "",
      commit: "b".repeat(40), label: "Cần xem kỹ", created_at: "2026-12-28T00:00:00+00:00", points: [], unknown: [],
      memory: { saved: "saved reply-length: created", lines_read: 0 },
    });
    expect(row?.memory).toEqual({ saved: "saved reply-length: created", linesRead: 0, proposal: null });
    const plain = parseQaRow({ qid: "a".repeat(32), question: "x", status: "done", points: [], unknown: [] });
    expect(plain?.memory).toBeNull();
  });
});
