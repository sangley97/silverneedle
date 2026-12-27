import { Link, NavLink, Outlet } from "react-router";

export function Layout() {
  return (
    <div className="min-h-screen">
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:fixed focus:left-3 focus:top-3 focus:z-50 focus:rounded focus:bg-white focus:px-3 focus:py-2"
      >
        Bỏ qua và tới nội dung chính
      </a>
      <header className="border-b border-[var(--line)] bg-white">
        <div className="mx-auto flex max-w-5xl flex-wrap items-center gap-x-8 gap-y-2 px-4 py-3">
          <Link to="/" className="text-lg font-extrabold tracking-tight text-[var(--ink)]">
            SilverNeedle
          </Link>
          <nav aria-label="Chính" className="flex gap-6 text-sm">
            <NavLink
              to="/"
              end
              className={({ isActive }) =>
                isActive ? "border-b-2 border-[var(--blue)] pb-1 font-semibold" : "pb-1 text-[var(--soft)]"
              }
            >
              Kiểm tra
            </NavLink>
            <NavLink
              to="/library"
              className={({ isActive }) =>
                isActive ? "border-b-2 border-[var(--blue)] pb-1 font-semibold" : "pb-1 text-[var(--soft)]"
              }
            >
              Thư viện
            </NavLink>
          </nav>
        </div>
      </header>
      <main id="main" className="mx-auto max-w-5xl px-4 py-8">
        <Outlet />
      </main>
    </div>
  );
}
