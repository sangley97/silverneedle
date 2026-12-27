import type { LabelKey } from "@/domain/labels";

// Dữ liệu thư viện giả. Không phải kết quả quét thật.
export interface LibraryRow {
  goal: string;
  skill: string;
  kind: "skill" | "plugin" | "repo";
  label: LabelKey;
  checkedOn: string;
}

export const FAKE_LIBRARY: LibraryRow[] = [
  { goal: "Tìm hiểu một chủ đề", skill: "mvanhorn/last30days-skill", kind: "skill", label: "REVIEW", checkedOn: "2026-12-27" },
  { goal: "Làm giao diện đẹp hơn", skill: "Ví dụ B (giả)", kind: "skill", label: "NO_ISSUES_SEEN", checkedOn: "2026-12-26" },
  { goal: "Viết test", skill: "Ví dụ C (giả)", kind: "skill", label: "NO_ISSUES_SEEN", checkedOn: "2026-12-26" },
  { goal: "Tải video", skill: "Ví dụ D (giả)", kind: "skill", label: "NOT_RECOMMENDED", checkedOn: "2026-12-25" },
];

export const EXAMPLE_LINKS = [
  "https://github.com/mvanhorn/last30days-skill",
  "https://github.com/example/video-helper",
  "https://github.com/example/unit-test-kit",
];

