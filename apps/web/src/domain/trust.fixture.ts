// Mẫu source.trust cho test, đúng dạng của core/events/models.py.
import type { SourceTrust } from "./trust";

export function report(overrides: Partial<SourceTrust> = {}): SourceTrust {
  return {
    repo: {
      status: "ok",
      full_name: "owner/example-skill",
      moved_to: null,
      stars: 12,
      forks: 3,
      created_at: "2025-01-01T00:00:00Z",
      pushed_at: "2026-12-20T00:00:00Z",
      license: "MIT",
      archived: false,
      parent: null,
    },
    owner: { status: "ok", login: "owner", type: "organization", created_at: "2019-01-01T00:00:00Z", verified: true },
    stars: { status: "too_few", weeks: [], truncated: false, peak_7d: null },
    advisories: { status: "none", items: [], more: false },
    scorecard: { status: "none" },
    certificates: { status: "none", items: [] },
    same_name: { status: "none" },
    flags: [],
    fetched_at: "2027-01-01T00:00:00+00:00",
    cached: false,
    ...overrides,
  };
}
