export const PLACES_SHOWN = 3;

// Các vị trí file:dòng của một mục: 3 vị trí đầu, còn lại mở bằng nút. Đường dẫn từ repo chỉ hiện dạng chữ.
export function Places({ places, open, onToggle }: { places: string[]; open: boolean; onToggle: () => void }) {
  if (places.length === 0) return null;
  const rest = places.length - PLACES_SHOWN;
  return (
    <>
      <ul className="mono text-[var(--soft)]">
        {(open ? places : places.slice(0, PLACES_SHOWN)).map((place, i) => (
          <li key={i}>{place}</li>
        ))}
      </ul>
      {rest > 0 && (
        <button
          type="button"
          aria-expanded={open}
          onClick={onToggle}
          className="mt-1 cursor-pointer rounded-tag bg-[var(--background)] px-2 py-0.5 text-xs font-semibold text-[var(--soft)] hover:text-[var(--ink)]"
        >
          {open ? "Thu gọn" : `Xem thêm ${rest} vị trí`}
        </button>
      )}
    </>
  );
}
