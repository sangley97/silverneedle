import type { ReactNode } from "react";
import { age, licenseText, safeUrl, summaryLine, type SourceTrust } from "@/domain/trust";
import { checkedDate } from "@/domain/library";
import type { RunState, RunStatus } from "@/state/run-reducer";
import type { Link } from "@/state/use-run";

// Khung này chỉ để tham khảo: không dùng màu của bốn nhãn.

const fmt = (n: number) => n.toLocaleString("vi-VN");
const date = (value: string | null | undefined) => (value && checkedDate(value)) || "không rõ";

const RESULT_TEXT = {
  matches: "Khớp với nơi cấp",
  mismatch: "Không khớp",
  unverified: "Không xác minh được",
  parent: "Của repo gốc",
} as const;

function Out({ url, children }: { url: string | null | undefined; children: ReactNode }) {
  const href = safeUrl(url);
  return href ? (
    <a href={href} target="_blank" rel="noopener noreferrer" className="underline">
      {children}
    </a>
  ) : (
    <span>{children}</span>
  );
}

function Part({ id, title, children }: { id: string; title: string; children: ReactNode }) {
  return (
    <section aria-labelledby={id} className="min-w-0 space-y-2">
      <h3 id={id} className="text-base font-bold">{title}</h3>
      {children}
    </section>
  );
}

const Missing = ({ reason }: { reason?: string | null }) => <p>Không lấy được: {reason ?? "không rõ lý do"}</p>;

function Flags({ trust, section }: { trust: SourceTrust; section: SourceTrust["flags"][number]["section"] }) {
  return trust.flags
    .filter((f) => f.section === section)
    .map((f) => (
      <p key={f.code} className="border-l-4 border-[var(--gun)] pl-3 font-semibold">
        {f.text}
      </p>
    ));
}

function Chart({ weeks, truncated }: { weeks: SourceTrust["stars"]["weeks"]; truncated: boolean }) {
  const top = weeks.reduce((best, w) => (w.count > best.count ? w : best), weeks[0]);
  const height = 60;
  return (
    <figure className="min-w-0">
      <svg
        aria-hidden="true"
        viewBox={`0 0 ${weeks.length} ${height}`}
        preserveAspectRatio="none"
        className="block h-24 w-full border-b border-[var(--line)] fill-[var(--gun-2)]"
      >
        {weeks.map((w, i) => {
          const h = top.count ? (w.count / top.count) * height : 0;
          return <rect key={w.start} x={i + 0.1} y={height - h} width={0.8} height={h} />;
        })}
      </svg>
      <figcaption className="mt-1 text-xs text-[var(--soft)]">
        Sao mỗi tuần, từ {date(weeks[0].start)} đến {date(weeks[weeks.length - 1].start)}
        {truncated && " (chỉ 120 tuần gần nhất)"}. Tuần nhiều nhất: {fmt(top.count)} sao, từ {date(top.start)}.
      </figcaption>
      <div className="sr-only">
        <table>
          <caption>Số sao mỗi tuần</caption>
          <thead>
            <tr><th scope="col">Tuần bắt đầu</th><th scope="col">Số sao</th></tr>
          </thead>
          <tbody>
            {weeks.map((w) => (
              <tr key={w.start}><td>{w.start}</td><td>{w.count}</td></tr>
            ))}
          </tbody>
        </table>
      </div>
    </figure>
  );
}

function Stars({ trust }: { trust: SourceTrust }) {
  const { repo, stars } = trust;
  return (
    <Part id="trust-stars" title="Sao">
      {repo.status === "ok" && (
        <p>
          {fmt(repo.stars ?? 0)} sao, {fmt(repo.forks ?? 0)} fork, repo {age(repo.created_at, trust.fetched_at)} tuổi.
        </p>
      )}
      {stars.status === "unavailable" && <Missing reason={stars.reason} />}
      {stars.status === "too_few" && <p>Quá ít sao để nhận xét.</p>}
      {stars.status === "ok" && stars.weeks.length > 0 && <Chart weeks={stars.weeks} truncated={stars.truncated ?? false} />}
      <Flags trust={trust} section="stars" />
    </Part>
  );
}

function Advisories({ trust }: { trust: SourceTrust }) {
  const a = trust.advisories;
  return (
    <Part id="trust-advisories" title="Cảnh báo chính thức">
      {a.status === "unavailable" && <Missing reason={a.reason} />}
      {a.status === "none" && (
        <p>Không tìm thấy cảnh báo nào trên GitHub cho repo này. Không có nghĩa là không có rủi ro.</p>
      )}
      {a.status === "ok" && (
        <>
          <ul className="list-disc space-y-1 pl-5">
            {a.items.map((item) => (
              <li key={item.id} className="[overflow-wrap:anywhere]">
                <Out url={item.url}>{item.id}</Out>, mức {item.severity ?? "không rõ"}, công bố {date(item.published_at)}
              </li>
            ))}
          </ul>
          {a.more && <p className="text-[var(--soft)]">Chỉ hiện 5 cảnh báo mới nhất.</p>}
          <p>Đây là lỗ hổng chủ repo đã công bố. Công bố lỗ hổng là việc bình thường, hãy xem bản bạn dùng đã vá chưa.</p>
        </>
      )}
    </Part>
  );
}

function Certificates({ trust }: { trust: SourceTrust }) {
  const { certificates: c, scorecard: s, owner } = trust;
  return (
    <Part id="trust-certificates" title="Chứng chỉ">
      {c.status === "unavailable" && <Missing reason={c.reason} />}
      {c.status === "none" && <p>Không thấy README nêu chứng chỉ, và không thấy hồ sơ OpenSSF Best Practices đạt chuẩn.</p>}
      {c.status === "ok" && (
        <ul className="space-y-1">
          {c.items.map((item) => (
            <li key={`${item.name} ${item.url ?? ""}`} className="[overflow-wrap:anywhere]">
              <Out url={item.url}>{item.name}</Out>: <strong>{RESULT_TEXT[item.result]}</strong>. {item.detail}
            </li>
          ))}
        </ul>
      )}
      <Flags trust={trust} section="certificates" />
      <p>
        <Out url={s.url}>OpenSSF Scorecard</Out>:{" "}
        {s.status === "ok"
          ? `${s.score?.toLocaleString("vi-VN")}/10, chấm ngày ${date(s.date)}. Đây là điểm tự động, không phải chứng chỉ.`
          : s.status === "none"
            ? "Chưa được chấm."
            : `Không lấy được: ${s.reason}`}
      </p>
      {owner.status === "ok" && owner.verified && <p>GitHub đã xác minh tên miền của tổ chức này.</p>}
    </Part>
  );
}

function SameName({ trust }: { trust: SourceTrust }) {
  const n = trust.same_name;
  return (
    <Part id="trust-name" title="Trùng tên">
      {n.status === "unavailable" && <Missing reason={n.reason} />}
      {n.status === "none" && <p>Không thấy dấu hiệu trùng tên cần lưu ý.</p>}
      {n.status === "common" && <p>Tên phổ biến: có nhiều repo nổi tiếng trùng tên, nên không báo.</p>}
      {n.status === "copy" && (
        <p className="[overflow-wrap:anywhere]">Đây là bản sao của <Out url={n.url}>{n.other}</Out>.</p>
      )}
      <Flags trust={trust} section="same_name" />
      {n.status === "flagged" && (
        <p className="[overflow-wrap:anywhere]">Repo để so: <Out url={n.url}>{n.other}</Out></p>
      )}
    </Part>
  );
}

function Facts({ trust }: { trust: SourceTrust }) {
  const { repo, owner } = trust;
  return (
    <div className="space-y-2 border-t border-[var(--line)] pt-3 [overflow-wrap:anywhere]">
      {repo.status === "unavailable" ? (
        <p>Thông tin repo không lấy được: {repo.reason}</p>
      ) : (
        <>
          {repo.archived && <p className="font-semibold">Repo đã lưu trữ, chủ repo không còn cập nhật.</p>}
          {repo.moved_to && <p className="font-semibold">Repo đã đổi tên hoặc chuyển chủ: {repo.moved_to}.</p>}
          <dl className="grid gap-x-6 gap-y-1 sm:grid-cols-2">
            <div><dt className="inline text-[var(--soft)]">Tuổi repo: </dt><dd className="inline">{age(repo.created_at, trust.fetched_at)}</dd></div>
            <div><dt className="inline text-[var(--soft)]">Cập nhật cuối: </dt><dd className="inline">{date(repo.pushed_at)}</dd></div>
            <div><dt className="inline text-[var(--soft)]">Giấy phép: </dt><dd className="inline">{licenseText(repo.license)}</dd></div>
            <div>
              <dt className="inline text-[var(--soft)]">Tuổi tài khoản chủ: </dt>
              <dd className="inline">
                {owner.status === "ok" ? age(owner.created_at, trust.fetched_at) : `không lấy được (${owner.reason})`}
              </dd>
            </div>
          </dl>
        </>
      )}
      <p className="text-xs text-[var(--soft)]">
        Dữ liệu lấy ngày {date(trust.fetched_at)}
        {trust.cached && ", một phần dùng lại từ lần tra trong 24 giờ qua"}.
      </p>
    </div>
  );
}

function absentText(step: RunState["steps"][string] | undefined, guideStep: typeof step, status: RunStatus, link: Link) {
  if (step === "skipped" || step === "failed") return "Lượt này không tra được nguồn.";
  if (step === "interrupted") return "Lượt bị ngắt trước khi kiểm tra xong nguồn.";
  if (step === "stopped") return "Lượt dừng trước khi kiểm tra xong nguồn.";
  // Lượt cũ đi thẳng từ nhãn sang hướng dẫn, không có bước kiểm tra nguồn.
  if (step === undefined && guideStep !== undefined) return "Lượt này chạy trước khi có phần kiểm nguồn.";
  if (status === "running") return "Đang kiểm tra nguồn…";
  if (link !== "ended") return "Đang tải…";
  if (status === "done") return "Lượt này chạy trước khi có phần kiểm nguồn.";
  return "Lượt dừng trước khi kiểm tra xong nguồn.";
}

export function TrustBox({
  trust,
  step,
  guideStep,
  status,
  link,
}: {
  trust: SourceTrust | null;
  step: RunState["steps"][string] | undefined;
  guideStep: RunState["steps"][string] | undefined;
  status: RunStatus;
  link: Link;
}) {
  return (
    <section
      aria-labelledby="trust-title"
      className="min-w-0 rounded-frame border border-[var(--line)] bg-[var(--surface)] p-[18px] text-sm"
    >
      <h2 id="trust-title" className="text-[17px] font-bold">Độ tin cậy của nguồn</h2>
      <p className="text-[var(--soft)]">Thông tin tham khảo, không ảnh hưởng tới nhãn bảo mật.</p>
      {trust ? (
        <details className="mt-3">
          <summary className="cursor-pointer rounded-tag font-semibold">{summaryLine(trust)}</summary>
          <div className="mt-4 grid gap-5 md:grid-cols-2">
            <Stars trust={trust} />
            <Advisories trust={trust} />
            <Certificates trust={trust} />
            <SameName trust={trust} />
          </div>
          <div className="mt-4">
            <Facts trust={trust} />
          </div>
        </details>
      ) : (
        <p className="mt-3">{absentText(step, guideStep, status, link)}</p>
      )}
    </section>
  );
}
