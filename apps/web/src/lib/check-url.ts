// Cùng quy tắc với core/workflow/fetch.py (parse_github_url): repo, hoặc thư mục trong repo qua /tree/<nhánh>/<thư mục>.
const SEG = "[A-Za-z0-9_.-]+";
const REPO = new RegExp(`^https://github\\.com/${SEG}/${SEG}(?:\\.git)?/?$`);
const TREE = new RegExp(`^https://github\\.com/(${SEG})/(${SEG})/tree/(${SEG})(?:/(.+?))?/?$`);
const SEG_ONLY = new RegExp(`^${SEG}$`);

// Trả về thông báo lỗi tiếng Việt, hoặc null nếu link được nhận.
export function checkUrl(raw: string): string | null {
  const url = raw.trim();
  const tree = TREE.exec(url);
  if (!REPO.test(url) && !tree) {
    return "Chỉ nhận link repo GitHub dạng https://github.com/tên/repo, hoặc thư mục dạng .../tree/nhánh/thư-mục.";
  }
  const [owner, repo] = tree ? [tree[1], tree[2]] : url.replace(/^https:\/\/github\.com\//, "").replace(/\/$/, "").split("/");
  const name = repo.replace(/\.git$/, "");
  if (owner === "." || owner === ".." || name === "" || name === "." || name === "..") {
    return "Tên chủ hoặc repo trong link không hợp lệ.";
  }
  if (tree) {
    const [, , , ref, subdir] = tree;
    if (ref.startsWith("-")) return "Tên nhánh trong link không hợp lệ.";
    if (subdir !== undefined) {
      const bad = subdir.split("/").some((part) => part === "" || part === "." || part === ".." || !SEG_ONLY.test(part));
      if (bad) return "Thư mục trong link không hợp lệ: không dùng '..' hay ký tự lạ.";
    }
  }
  // Giả lập: repo riêng tư hoặc không tồn tại, GitHub trả 404.
  if (url.includes("private")) {
    return "Không mở được repo này. Có thể repo riêng tư hoặc không tồn tại. Bản này chỉ kiểm tra repo công khai.";
  }
  return null;
}
