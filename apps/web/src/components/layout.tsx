import { Link, NavLink, Outlet } from "react-router";
import { NeedleLogo } from "@/components/needle";
import { cn } from "@/lib/utils";

const navClass = ({ isActive }: { isActive: boolean }) =>
  cn(
    "rounded-tag px-3 py-2 hover:bg-[var(--gun-2)] hover:text-[var(--on-gun)]",
    isActive ? "bg-[var(--gun-2)] text-[var(--on-gun)]" : "text-[var(--soft-on-gun)]",
  );

export function Layout() {
  return (
    <div className="min-h-screen">
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:fixed focus:left-3 focus:top-3 focus:z-50 focus:rounded-control focus:bg-[var(--surface)] focus:px-3 focus:py-2"
      >
        Bỏ qua và tới nội dung chính
      </a>
      <header className="bg-[var(--gun)] text-[var(--on-gun)]">
        <div className="wrap flex min-h-14 flex-wrap items-center justify-between gap-x-6 gap-y-1 py-2">
          <Link to="/" className="flex items-center gap-2 font-[family-name:var(--font-heading)] text-lg font-bold">
            <NeedleLogo />
            SilverNeedle
          </Link>
          <nav aria-label="Chính" className="flex gap-1 text-sm">
            <NavLink to="/" end className={navClass}>
              Kiểm tra
            </NavLink>
            <NavLink to="/library" className={navClass}>
              Thư viện
            </NavLink>
          </nav>
        </div>
      </header>
      <main id="main">
        <Outlet />
      </main>
    </div>
  );
}

// Trang nằm trong khung 1120px. Trang có dải nền rộng hết màn hình thì không đi qua đây.
export function Contained() {
  return (
    <div className="wrap py-8">
      <Outlet />
    </div>
  );
}
