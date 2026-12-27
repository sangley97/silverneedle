import type { LabelKey } from "@/domain/labels";

// Dữ liệu thư viện giả. Tên skill đều là tên bịa, không phải repo thật, và nhãn không phản ánh repo nào.
export interface LibraryRow {
  goal: string;
  skill: string;
  kind: "skill" | "plugin" | "repo";
  label: LabelKey;
  checkedOn: string;
}

export const FAKE_LIBRARY: LibraryRow[] = [
  { goal: "Tìm hiểu một chủ đề", skill: "vi--du/tom-tat-nhanh-skill", kind: "skill", label: "REVIEW", checkedOn: "2026-12-27" },
  { goal: "Làm giao diện đẹp hơn", skill: "vi--du/ve-giao-dien-mau", kind: "skill", label: "NO_ISSUES_SEEN", checkedOn: "2026-12-26" },
  { goal: "Viết test", skill: "vi--du/kiem-thu-mau", kind: "skill", label: "NO_ISSUES_SEEN", checkedOn: "2026-12-26" },
  { goal: "Tải video", skill: "vi--du/tai-video-demo", kind: "skill", label: "NOT_RECOMMENDED", checkedOn: "2026-12-25" },
];

export const EXAMPLE_LINKS = [
  "https://github.com/vi--du/tom-tat-nhanh-skill",
  "https://github.com/vi--du/tai-video-demo",
  "https://github.com/vi--du/kiem-thu-mau",
];
