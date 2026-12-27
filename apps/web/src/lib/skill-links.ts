// Link kiểm tra riêng cho một skill trong repo: https://github.com/<chủ>/<repo>/tree/<commit>/<thư mục>.
// Cùng dạng với link thư mục mà API nhận (core/workflow/fetch.py, parse_github_url).
export function skillTreeUrl(sourceUrl: string, commit: string, dir: string): string {
  const base = sourceUrl.trim().replace(/\/+$/, "").replace(/\.git$/, "");
  return dir === "." ? `${base}/tree/${commit}` : `${base}/tree/${commit}/${dir}`;
}
