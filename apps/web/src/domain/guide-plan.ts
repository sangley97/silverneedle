import type { LabelKey } from "@/domain/labels";

// Quyết định cách hiện phần "Cách bắt đầu" theo nhãn. Nhãn do code quyết; agent không tham gia.
export interface StartPlan {
  showStart: boolean;
  warning: string | null; // dòng cảnh báo hiện ngay trên phần Cách bắt đầu
  hiddenReason: string | null; // câu nói vì sao phần Cách bắt đầu bị ẩn
}

export function startPlan(label: LabelKey | null): StartPlan {
  switch (label) {
    case "NOT_RECOMMENDED":
      return {
        showStart: false,
        warning: null,
        hiddenReason:
          "Đã ẩn phần Cách bắt đầu vì nhãn là Không nên cài. Không chạy thử skill này theo các bước trong hướng dẫn trước khi có người xem lại mã; lý do nằm ở nhãn và phần lưu ý.",
      };
    case "REVIEW":
      return {
        showStart: true,
        warning: "Cần xem kỹ: đọc các lý do và lưu ý ở phần trên trước khi làm theo phần Cách bắt đầu.",
        hiddenReason: null,
      };
    case "INSUFFICIENT":
      return {
        showStart: true,
        warning: "Chưa đủ thông tin: các bước dưới đây chưa được kiểm tra đầy đủ.",
        hiddenReason: null,
      };
    default:
      return { showStart: true, warning: null, hiddenReason: null };
  }
}
