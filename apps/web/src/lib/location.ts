// Vị trí file:dòng. API có thể để trống file hoặc dòng; không in "null:null".
export function formatLocation(file: string | null, line: number | null): string | null {
  if (!file) return null;
  return line === null ? file : `${file}:${line}`;
}

// Số lượt hoặc số dòng: trống thì hiện dấu gạch ngang, không in "null".
export function formatOptional(n: number | null | undefined): string {
  return n === null || n === undefined ? "—" : String(n);
}
