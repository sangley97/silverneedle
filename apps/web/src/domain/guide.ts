// Hướng dẫn cho người mới, đọc từ GET /api/runs/{id}/guide (core/guide/run.py, result.json).
// Dữ liệu đến từ repo đang kiểm tra nên được kiểm tra hình dạng trước khi hiển thị. Hiển thị dạng chữ, không HTML.

export const GUIDE_SECTIONS = ["what", "when", "start", "features", "cautions"] as const;
export type GuideSection = (typeof GUIDE_SECTIONS)[number];

export const GUIDE_SECTION_TITLES: Record<GuideSection, string> = {
  what: "Dùng để làm gì",
  when: "Khi nào nên dùng",
  start: "Cách bắt đầu",
  features: "Tính năng đặc biệt",
  cautions: "Giới hạn và lưu ý",
};

export interface GuideCitation {
  file: string;
  line: number;
  quote: string;
}

export interface GuidePoint {
  text: string;
  citations: GuideCitation[];
}

export interface GuideDoc {
  status: "done" | "failed" | "skipped";
  reason: string;
  sections: Record<GuideSection, GuidePoint[]>;
  unknown: string[];
}

// Trạng thái không có hướng dẫn: đang viết, hoặc lượt không có bước này. Có lý do để hiển thị.
export interface GuideMissing {
  status: "pending" | "missing";
  reason: string;
}

export type GuideResponse = GuideDoc | GuideMissing;

function isObject(v: unknown): v is Record<string, unknown> {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

export function parseCitation(v: unknown): GuideCitation | null {
  if (!isObject(v)) return null;
  if (typeof v.file !== "string" || typeof v.quote !== "string") return null;
  if (typeof v.line !== "number" || !Number.isInteger(v.line) || v.line < 1) return null;
  return { file: v.file, line: v.line, quote: v.quote };
}

function parsePoint(v: unknown): GuidePoint | null {
  if (!isObject(v) || typeof v.text !== "string" || !Array.isArray(v.citations)) return null;
  const citations = v.citations.map(parseCitation);
  // Mỗi ý phải có ít nhất một trích dẫn hợp lệ; ý nào hỏng thì bỏ, không hiện ý không có căn cứ.
  const valid = citations.filter((c): c is GuideCitation => c !== null);
  if (valid.length === 0) return null;
  return { text: v.text, citations: valid };
}

export function parseGuide(value: unknown): GuideResponse | null {
  if (!isObject(value) || typeof value.status !== "string") return null;
  if (value.status === "pending" || value.status === "missing") {
    return { status: value.status, reason: typeof value.reason === "string" ? value.reason : "" };
  }
  if (value.status !== "done" && value.status !== "failed" && value.status !== "skipped") return null;
  const reason = typeof value.reason === "string" ? value.reason : "";
  const raw = isObject(value.sections) ? value.sections : {};
  const sections = Object.fromEntries(
    GUIDE_SECTIONS.map((key) => {
      const list = Array.isArray(raw[key]) ? (raw[key] as unknown[]) : [];
      return [key, list.map(parsePoint).filter((p): p is GuidePoint => p !== null)];
    }),
  ) as Record<GuideSection, GuidePoint[]>;
  const unknown = Array.isArray(value.unknown) ? value.unknown.filter((u): u is string => typeof u === "string") : [];
  return { status: value.status, reason, sections, unknown };
}

export function isGuideMissing(guide: GuideResponse): guide is GuideMissing {
  return guide.status === "pending" || guide.status === "missing";
}

export function hasGuideText(doc: GuideDoc): boolean {
  return GUIDE_SECTIONS.some((key) => doc.sections[key].length > 0) || doc.unknown.length > 0;
}
