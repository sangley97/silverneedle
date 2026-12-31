// Sự kiện source.trust (core/events/models.py, SourceTrust): kiểu dữ liệu và các câu suy ra từ nó.
// Thông tin tham khảo, không đổi nhãn.

interface Section<S extends string> {
  status: S;
  reason?: string | null;
}

export interface SourceTrust {
  repo: Section<"ok" | "unavailable"> & {
    full_name?: string | null;
    moved_to?: string | null;
    stars?: number | null;
    forks?: number | null;
    created_at?: string | null;
    pushed_at?: string | null;
    license?: string | null;
    archived?: boolean | null;
    parent?: string | null;
  };
  owner: Section<"ok" | "unavailable"> & {
    login?: string | null;
    type?: "organization" | "user" | null;
    created_at?: string | null;
    verified?: boolean | null;
  };
  stars: Section<"ok" | "too_few" | "unavailable"> & {
    weeks: { start: string; count: number }[];
    truncated?: boolean;
    peak_7d?: number | null;
  };
  advisories: Section<"ok" | "none" | "unavailable"> & {
    items: { id: string; severity?: string | null; published_at?: string | null; url?: string | null }[];
    more?: boolean;
  };
  scorecard: Section<"ok" | "none" | "unavailable"> & { score?: number | null; date?: string | null; url?: string | null };
  certificates: Section<"ok" | "none" | "unavailable"> & {
    items: {
      name: string;
      result: "matches" | "mismatch" | "unverified" | "parent";
      detail: string;
      url?: string | null;
    }[];
  };
  same_name: Section<"flagged" | "copy" | "common" | "none" | "unavailable"> & {
    other?: string | null;
    url?: string | null;
  };
  flags: {
    code: "stars_burst" | "few_forks" | "owner_lookalike" | "same_name" | "certificate_mismatch";
    section: "stars" | "certificates" | "same_name";
    text: string;
  }[];
  fetched_at: string;
  cached?: boolean;
}

// Máy chủ ghi "hết lượt" chung cho mọi nơi; phần chính chỉ lấy từ GitHub.
const GITHUB_OUT_OF_CALLS = "GitHub tạm hết lượt gọi, hãy thử lại sau";
const RATE_LIMIT = "máy chủ báo hết lượt gọi";

const MAIN = [
  ["repo", "thông tin repo"],
  ["stars", "sao"],
  ["advisories", "cảnh báo"],
  ["same_name", "trùng tên"],
] as const;
const EXTRA = [
  ["owner", "chủ repo"],
  ["scorecard", "Scorecard"],
  ["certificates", "chứng chỉ"],
] as const;

function missing(t: SourceTrust, key: (typeof MAIN | typeof EXTRA)[number][0]): boolean {
  if (t[key].status === "unavailable") return true;
  // Một huy hiệu mà nơi cấp không trả lời cũng là phần chưa lấy được (core/trust/__init__.py).
  return key === "certificates" && t.certificates.items.some((i) => i.detail.startsWith("Không tra được"));
}

// Dòng thu gọn. Thiếu một phần chính thì không được nói là chưa thấy gì bất thường.
export function summaryLine(t: SourceTrust): string {
  const main = MAIN.filter(([key]) => missing(t, key));
  const extra = EXTRA.filter(([key]) => missing(t, key));
  const count = t.flags.length > 0 ? `Có ${t.flags.length} điểm nên xem.` : null;
  const names = [...main, ...extra].map(([, name]) => name).join(", ");

  if (main.length > 0) {
    const reasons = main.map(([key]) => t[key].reason ?? "không rõ lý do");
    const reason = reasons.includes(RATE_LIMIT) ? GITHUB_OUT_OF_CALLS : [...new Set(reasons)].join("; ");
    const gap = `Chưa tra được ${names}: ${reason}.`;
    return count ? `${count} ${gap}` : gap;
  }
  const head = count ?? "Chưa thấy điểm bất thường trong phần đã tra.";
  return extra.length > 0 ? `${head} Chưa lấy được: ${names}.` : head;
}

export function licenseText(license: string | null | undefined): string {
  return !license || license === "NOASSERTION" ? "GitHub không nhận ra giấy phép" : license;
}

const LINKS = ["https://github.com/", "https://www.bestpractices.dev/", "https://scorecard.dev/"];

export function safeUrl(url: string | null | undefined): string | null {
  return url && LINKS.some((start) => url.startsWith(start)) ? url : null;
}

const DAY = 86_400_000;

// Tuổi tính tới lúc lấy dữ liệu, để lượt lưu lại vẫn hiện đúng như khi tra.
export function age(since: string | null | undefined, at: string): string {
  const days = Math.floor((Date.parse(at) - Date.parse(since ?? "")) / DAY);
  if (!Number.isFinite(days) || days < 0) return "không rõ";
  if (days < 31) return `${days} ngày`;
  if (days < 366) return `${Math.floor(days / 30.44)} tháng`;
  return `${Math.floor(days / 365.25)} năm`;
}
