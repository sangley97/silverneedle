// Link kiểm tra riêng cho một skill trong repo: https://github.com/<chủ>/<repo>/tree/<commit>/<thư mục>.
// Cùng dạng với link thư mục mà API nhận (core/workflow/fetch.py, parse_github_url).
// Tên thư mục dùng được trong link /tree/: chỉ A-Z, a-z, 0-9, "_", "." và "-" (đúng quy tắc API).
// Tên có dấu cách hoặc chữ có dấu tiếng Việt sẽ bị API từ chối 422, nên không hiện nút cho các thư mục đó.
const LINKABLE_PART = /^[A-Za-z0-9_.-]+$/;
export function isLinkableDir(dir: string): boolean {
  return dir === "." || dir.split("/").every((part) => part !== "" && part !== "." && part !== ".." && LINKABLE_PART.test(part));
}

export function skillTreeUrl(sourceUrl: string, commit: string, dir: string): string {
  const base = sourceUrl.trim().replace(/\/+$/, "").replace(/\.git$/, "");
  return dir === "." ? `${base}/tree/${commit}` : `${base}/tree/${commit}/${dir}`;
}
