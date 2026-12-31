import { useId, type ReactNode } from "react";
import type { LabelKey } from "@/domain/labels";
import { cn } from "@/lib/utils";

// Cây kim vẽ tay. Chỉ để trang trí: chữ bên cạnh mới mang nội dung.

// Ánh bạc chạy ngang thân kim. Mỗi SVG cần một id riêng.
function Silver({ id }: { id: string }) {
  return (
    <linearGradient id={id}>
      <stop offset="0" stopColor="#7f909d" />
      <stop offset=".45" stopColor="#f7fafb" />
      <stop offset="1" stopColor="#6b7d8a" />
    </linearGradient>
  );
}

export function NeedleLogo({ className }: { className?: string }) {
  return (
    <svg aria-hidden="true" width="12" height="26" viewBox="0 0 12 26" className={className}>
      <path
        fill="#dfe7ec"
        fillRule="evenodd"
        d="M6 0c2 0 3 2 3 5L6.6 26H5.4L3 5c0-3 1-5 3-5Zm0 2.5c-.8 0-1 1-1 2.5s.2 3 1 3 1-1.5 1-3-.2-2.5-1-2.5Z"
      />
    </svg>
  );
}

// Một lớp file: tấm hình thoi và tên file bên phải.
function Layer({ d, fill, stroke, x, y, children }: { d: string; fill: string; stroke: string; x: number; y: number; children: ReactNode }) {
  return (
    <>
      <path d={d} fill={fill} stroke={stroke} />
      <text x={x} y={y}>{children}</text>
    </>
  );
}

// Trang Kiểm tra: kim xuyên qua ba lớp file của một skill.
export function NeedleScene({ className }: { className?: string }) {
  const id = useId();
  return (
    <svg aria-hidden="true" viewBox="0 0 380 330" className={cn("block w-full", className)}>
      <defs>
        <Silver id={id} />
      </defs>
      <g className="font-mono" fontSize="14" fill="#dbe5ec">
        <Layer d="M190 236 340 276 190 316 40 276Z" fill="#30485c" stroke="#5d788c" x={246} y={320}>README.md</Layer>
        <Layer d="M190 176 340 216 190 256 40 216Z" fill="#3a556bdd" stroke="#7790a2" x={272} y={256}>scripts/</Layer>
        <Layer d="M190 116 340 156 190 196 40 156Z" fill="#48667ddd" stroke="#97adbc" x={272} y={196}>SKILL.md</Layer>
      </g>
      <ellipse cx="190" cy="156" rx="15" ry="5" fill="var(--gun)" />
      <path
        fill={`url(#${id})`}
        fillRule="evenodd"
        d="M190 4c7 0 10 8 10 20l-4 132h-12l-4-132c0-12 3-20 10-20Zm0 10c-3 0-4 5-4 13s1 15 4 15 4-7 4-15-1-13-4-13Z"
      />
      <g fill="#e9eff3" opacity=".5">
        <path d="M185 156h10l-3 60h-4Z" />
        <path d="M188 216h4l-2 58Z" />
      </g>
      <circle cx="190" cy="274" r="5" fill="var(--warn-on-gun)" />
      <circle cx="190" cy="274" r="12" fill="none" stroke="var(--warn-on-gun)" opacity=".5" />
    </svg>
  );
}

const TIP: Record<LabelKey, string> = {
  NOT_RECOMMENDED: "var(--bad)",
  REVIEW: "var(--warn)",
  NO_ISSUES_SEEN: "var(--ok)",
  INSUFFICIENT: "var(--unk)",
};

// Đầu kim mang màu của nhãn; chưa có nhãn thì màu bạc.
export function NeedleVerdict({ label = null, className }: { label?: LabelKey | null; className?: string }) {
  const id = useId();
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 34 260"
      preserveAspectRatio="xMidYMin slice"
      className={cn("block h-[220px] w-[34px]", className)}
    >
      <defs>
        <Silver id={id} />
      </defs>
      <path fill={`url(#${id})`} d="M10 0h14l-2 150H12Z" />
      <path style={{ fill: label ? TIP[label] : "var(--silver)" }} d="M12 150h10l-5 60Z" />
    </svg>
  );
}
