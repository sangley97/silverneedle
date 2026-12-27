// Khung Diễn biến tự cuộn theo dòng mới nhất, trừ khi người dùng đã cuộn lên.
// Coi là "ở cuối" khi còn cách đáy không quá `slack` px (sai số làm tròn và dòng đang trượt vào).
export function isAtBottom(scrollTop: number, scrollHeight: number, clientHeight: number, slack = 24): boolean {
  return scrollHeight - scrollTop - clientHeight <= slack;
}
