import { Alert } from "@/components/ui/alert";

// Mọi màn hình đều hiện dòng này: dữ liệu trên màn hình là giả.
export function FakeBanner() {
  return (
    <Alert tone="fake" className="mb-6">
      <strong>Dữ liệu giả.</strong> Màn hình này dùng sự kiện giả để thử giao diện. Kết luận và số liệu không phải kết quả quét thật.
    </Alert>
  );
}
