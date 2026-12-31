// Khung Diễn biến tự cuộn theo dòng mới nhất, trừ khi người dùng đã cuộn lên.
// Coi là "ở cuối" khi còn cách đáy không quá `slack` px (sai số làm tròn và dòng đang trượt vào).
export function isAtBottom(scrollTop: number, scrollHeight: number, clientHeight: number, slack = 24): boolean {
  return scrollHeight - scrollTop - clientHeight <= slack;
}

// Sau một sự kiện cuộn: còn theo dòng mới hay không. Sự kiện do chính code cuộn có thể tới trễ, lúc khung
// đã cao thêm; chỉ việc người dùng cuộn lên (scrollTop giảm) mới làm thôi theo.
export function stillFollowing(
  following: boolean,
  previousTop: number,
  scrollTop: number,
  scrollHeight: number,
  clientHeight: number,
): boolean {
  return isAtBottom(scrollTop, scrollHeight, clientHeight) || (following && scrollTop >= previousTop);
}
