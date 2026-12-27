import { useState, type FormEvent } from "react";
import { useNavigate } from "react-router";
import { Button } from "@/components/ui/button";
import { Alert } from "@/components/ui/alert";
import { createRun } from "@/api/client";
import { EXAMPLE_LINKS } from "@/fake/library";
import { checkUrl } from "@/lib/check-url";

export function CheckPage() {
  const [value, setValue] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const navigate = useNavigate();

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const err = checkUrl(value);
    if (err) {
      setError(err);
      return;
    }
    setBusy(true);
    const made = await createRun(value.trim(), "skill");
    setBusy(false);
    if (!made.ok) {
      setError(made.message);
      return;
    }
    navigate(`/runs/${made.runId}`);
  };

  return (
    <>
      <h1 className="mb-2 text-3xl font-extrabold">Kiểm tra skill trước khi cài</h1>
      <p className="mb-6 max-w-2xl text-[var(--soft)]">
        Dán link repo GitHub. SilverNeedle đọc mã và chạy máy quét tĩnh trước khi đưa ra nhãn.
      </p>

      <form onSubmit={submit} className="mb-3 flex flex-col gap-2 sm:flex-row" noValidate>
        <label className="sr-only" htmlFor="repo-url">Link repo GitHub</label>
        <input
          id="repo-url"
          value={value}
          onChange={(e) => {
            setValue(e.target.value);
            if (error) setError(null);
          }}
          placeholder="https://github.com/tên/repo"
          aria-invalid={error ? true : undefined}
          aria-describedby={error ? "url-error" : undefined}
          className="min-w-0 flex-1 rounded-md border border-[var(--line)] bg-white px-3 py-2 font-mono text-sm"
        />
        <Button type="submit" disabled={busy}>{busy ? "Đang gửi…" : "Kiểm tra"}</Button>
      </form>
      {error && (
        <Alert tone="bad" role="alert" className="mb-4">
          <span id="url-error">{error}</span>
        </Alert>
      )}

      <section aria-labelledby="ex-title" className="mt-8">
        <h2 id="ex-title" className="mb-2 text-sm font-bold">Thử với ví dụ có sẵn</h2>
        <ul className="flex flex-col gap-2">
          {EXAMPLE_LINKS.map((link) => (
            <li key={link}>
              <button
                type="button"
                onClick={() => {
                  setValue(link);
                  setError(null);
                }}
                className="mono rounded-md border border-[var(--line)] bg-white px-3 py-2 text-left text-[var(--blue)] hover:bg-slate-50"
              >
                {link}
              </button>
            </li>
          ))}
        </ul>
      </section>
    </>
  );
}
