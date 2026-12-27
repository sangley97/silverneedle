const GITHUB_REPO = /^https:\/\/github\.com\/[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+\/?$/;

// Trả về thông báo lỗi tiếng Việt, hoặc null nếu link được nhận.
export function checkUrl(raw: string): string | null {
  const url = raw.trim();
  if (!GITHUB_REPO.test(url)) {
    return "Chỉ nhận link repo GitHub dạng https://github.com/tên/repo.";
  }
  // Giả lập: repo riêng tư hoặc không tồn tại, GitHub trả 404.
  if (url.includes("private")) {
    return "Không mở được repo này. Có thể repo riêng tư hoặc không tồn tại. Bản này chỉ kiểm tra repo công khai.";
  }
  return null;
}
