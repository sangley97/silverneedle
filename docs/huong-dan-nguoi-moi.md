# SilverNeedle: hướng dẫn cho người mới

Tài liệu này dành cho người mới dùng công cụ viết code có hỗ trợ skill, plugin hoặc repo. Mọi ý đều lấy từ mã và tài liệu trong repo (dẫn nguồn ở từng mục). Chỗ nào chưa có trong repo, tài liệu ghi rõ là chưa có.

## 1. SilverNeedle dùng để làm gì

SilverNeedle đọc một skill, plugin hoặc repo trên GitHub, quét các file trong đó tìm dấu hiệu rủi ro, rồi cho bạn một nhãn và hai danh sách: phần đã quét và phần chưa quét. Nguồn: [README.md](../README.md), [docs/brief.md](brief.md).

Nó không thay bạn đọc code. Nó chỉ cho biết cần xem phần nào trước khi cài.

## 2. Khi nào nên dùng

- Trước khi cài một skill, plugin hoặc repo công khai trên GitHub mà bạn chưa biết rõ làm gì.
- Khi README dài, viết tiếng Anh, hoặc có số sao cao nhưng bạn không biết nó có đọc dữ liệu riêng hay chạy lệnh trên máy không. Số sao không cho biết điều đó (nguồn: [docs/brief.md](brief.md)).

Chưa nên dùng SilverNeedle để:

- Kiểm tra repo riêng tư hoặc cần đăng nhập. Bản này chỉ nhận repo công khai (nguồn: [apps/web/src/lib/check-url.ts](../apps/web/src/lib/check-url.ts)).
- Chạy thử một skill. SilverNeedle không chạy mã của dự án được kiểm tra; máy quét chỉ đọc văn bản (nguồn: [CLAUDE.md](../CLAUDE.md), mục "Quy tắc cứng").

## 3. Bắt đầu nhanh trên Windows

Theo [README.md](../README.md):

1. Cài Python 3.12, Node.js (LTS) và git. Nếu thiếu, file khởi động sẽ báo rõ thiếu gì.
2. Nhấp đúp `start-windows.cmd` ở thư mục gốc. Lần đầu, file tự tạo môi trường Python, cài gói, cài SkillSpector 2.14.0 và tải OSV-Scanner 2.8.1. Bước này mất vài phút.
3. Trang mở khi API và giao diện đã sẵn sàng. Cổng được chọn tự động; cửa sổ ghi cổng đang dùng.
4. Đóng cửa sổ đó để tắt API và giao diện do nó bật.
5. Nếu SkillSpector cài lỗi, SilverNeedle vẫn chạy, nhưng kết quả sẽ là "Chưa đủ thông tin" cho tới khi cài được.

Với hệ điều hành khác Windows: repo chỉ có file khởi động cho Windows. Repo không ghi cách chạy trên macOS hay Linux, nên tài liệu này không nói về điều đó.

## 4. Dán link nào

Ô kiểm tra nhận hai dạng (nguồn: [core/workflow/fetch.py](../core/workflow/fetch.py), [apps/web/src/lib/check-url.ts](../apps/web/src/lib/check-url.ts)):

- Cả repo: `https://github.com/<chủ>/<repo>`
- Một thư mục trong repo: `https://github.com/<chủ>/<repo>/tree/<nhánh hoặc commit>/<thư mục>`

Link khác (trang khác, gist, link có `..` trong đường dẫn) bị từ chối ngay, không tạo lượt kiểm tra.

Ba link mẫu có trong trang chủ (nguồn: [apps/web/src/lib/examples.ts](../apps/web/src/lib/examples.ts)). Trong repo chỉ có ghi nhận rằng chúng đã chạy hoàn tất qua API cục bộ. Tài liệu này không ghi nhãn của chúng, vì chưa mở lại kết quả để kiểm tra.

## 5. Đọc nhãn

Có bốn nhãn. Không có nhãn "an toàn" (nguồn: [core/verdict/verdict.py](../core/verdict/verdict.py), phần mô tả đầu file).

| Nhãn | Nghĩa là gì |
|---|---|
| **Không nên cài** | Có dấu hiệu nghiêm trọng: gói đã được báo là độc hại; hoặc lệnh tải về rồi chạy nằm trong file code (script, mã nguồn), có file và dòng cụ thể; hoặc có việc gửi dữ liệu ra ngoài nằm sát chỗ đọc thông tin đăng nhập. |
| **Cần xem kỹ** | Có cảnh báo cần người đọc xem trước khi cài, ví dụ lệnh tải rồi chạy trong file hướng dẫn, script cài đặt, hoặc phát hiện mức cao đủ tin cậy. Nhãn này không có nghĩa là dự án độc hại. |
| **Chưa đủ thông tin** | Không đủ dữ liệu để kết luận: máy quét lỗi hoặc hết giờ, agent điều tra dừng giữa chừng, phạm vi quét thiếu, hoặc ngôn ngữ chính chưa được hỗ trợ. Kết quả này không bao giờ được hiểu là "không có vấn đề". |
| **Chưa thấy vấn đề trong phần đã quét** | Không có cảnh báo nào trong phần đã quét, và phần đó được quét đủ. Đây chỉ là câu nói về phần đã quét. Phần chưa quét vẫn có thể có vấn đề. |

Nhãn quyết định bằng code từ kết quả máy quét. Mô hình ngôn ngữ chỉ có thể nâng mức cảnh báo, không hạ được (nguồn: [CLAUDE.md](../CLAUDE.md), [docs/brief.md](brief.md)).

Dưới nhãn có các cảnh báo không đổi nhãn (gọi là "lưu ý"). Chúng vẫn hiện trên trang, kèm file và dòng. Ví dụ: một phát hiện mức thấp, hoặc một phát hiện mức cao nhưng độ tin cậy dưới 0,7 (nguồn: phần mô tả trong [core/verdict/verdict.py](../core/verdict/verdict.py)).

## 6. Đã quét gì, chưa quét gì

Mỗi kết quả có hai danh sách:

- **Đã quét:** tên máy quét, phiên bản và số file đã đọc.
- **Chưa quét:** phần không được xem, kèm lý do.

Với mọi repo, danh sách "chưa quét" luôn có bốn dòng (nguồn: `NOT_SCANNED_ALWAYS` trong [core/workflow/check.py](../core/workflow/check.py)):

- Chạy thử: không chạy mã của dự án.
- Thư viện phụ thuộc: chỉ tra phiên bản ghi trong file, không cài và không đọc mã thư viện.
- File nhị phân: không đọc nội dung.
- Lịch sử commit: không quét.

Ngoài ra còn có thể có: file vượt giới hạn, và các máy quét báo phạm vi thiếu (ví dụ file bị bỏ qua). Giới hạn hiện tại trong mã: tối đa 5 000 file và 100 MB cho một repo (nguồn: [core/workflow/fetch.py](../core/workflow/fetch.py)).

Kết quả gắn với một commit. Nếu repo có commit mới hơn, trang kết quả sẽ báo và yêu cầu kiểm tra lại trước khi cài (nguồn: [apps/web/src/pages/result-page.tsx](../apps/web/src/pages/result-page.tsx)).

## 7. Tính năng đặc biệt

- **Link thư mục.** Link dạng `/tree/<nhánh>/<thư mục>` chỉ quét thư mục đó. Phần còn lại của repo không được đọc (nguồn: comment trong [core/workflow/check.py](../core/workflow/check.py)). Khi đó, danh sách "chưa quét" có thêm một dòng "chỉ quét thư mục <thư mục>; phần còn lại của repo chưa xem" (nguồn: [core/workflow/check.py](../core/workflow/check.py)).
- **Nút Dừng.** Khi lượt đang chạy, trang chạy có nút Dừng (nguồn: [apps/web/src/pages/run-page.tsx](../apps/web/src/pages/run-page.tsx)).
- **Nhật ký sự kiện.** Mỗi lượt ghi lại các bước, máy quét và phát hiện. Nhật ký không ghi nội dung file hay bí mật (nguồn: [docs/events-api.md](events-api.md)).
- **Chỉ nghe trên máy bạn.** API chỉ mở ở 127.0.0.1 (nguồn: [docs/events-api.md](events-api.md)).

## 8. Những gì bản này chưa có

Đây là phần quan trọng nhất để không hiểu sai kết quả:

- **Hướng dẫn do agent viết là bản nháp có căn cứ.** Nó chỉ có khi lượt chạy tới bước viết hướng dẫn và agent soát lại giữ ý đó. Mỗi ý có file và dòng trích dẫn; ý không có trích dẫn hợp lệ bị bỏ. Phần không rõ được ghi ở mục "Chưa biết". Nếu trang không có hướng dẫn, lý do được ghi ngay trên trang (nguồn: [core/guide/run.py](../core/guide/run.py), [apps/web/src/components/guide-view.tsx](../apps/web/src/components/guide-view.tsx)).
- **Hỏi đáp có giới hạn.** Câu hỏi về nhãn hoặc an toàn được code trả lời bằng nhãn và lý do đã ghi, không qua mô hình. Câu hỏi khác do agent trả lời từ một số đoạn đã quét, mỗi ý có file, dòng và trích dẫn, và có bước kiểm tra lại. Máy chưa cài claude CLI thì câu hỏi báo lỗi thay vì trả lời (nguồn: [core/qa/run.py](../core/qa/run.py), [apps/web/src/components/qa-panel.tsx](../apps/web/src/components/qa-panel.tsx)).
- **Thư viện chỉ liệt kê lượt đã có kết luận.** Dữ liệu đọc từ nhật ký sự kiện của API cục bộ; mỗi cặp link và commit hiện lượt mới nhất (nguồn: [apps/api/main.py](../apps/api/main.py), `_library_rows`; [apps/web/src/pages/library-page.tsx](../apps/web/src/pages/library-page.tsx)).
- **Quét repo thường còn hạn chế.** Máy quét đang có là install_check, SkillSpector và OSV-Scanner. OSV-Scanner chỉ tra phiên bản ghi trong file khoá npm, Python và dòng `==` trong requirements (tra trực tuyến ở api.osv.dev, nên tên và phiên bản gói được gửi đi, và kết quả có thể đổi theo ngày); hệ thư viện khác chưa hỗ trợ. Chưa có máy quét mã bằng luật riêng (nguồn: `default_scanners` trong [core/workflow/check.py](../core/workflow/check.py)). Ngôn ngữ mục tiêu của bản đầu là Python và JavaScript/TypeScript (nguồn: [docs/brief.md](brief.md)).
- **Không kiểm tra hành vi khi chạy thật.** Đây là giới hạn cố ý, không phải thiếu sót.

## 9. Câu hỏi thường gặp

**Nhãn "Chưa thấy vấn đề" có nghĩa là an toàn không?**
Không. Nó chỉ nói về phần đã quét, và máy quét có thể bỏ sót (nguồn: [docs/brief.md](brief.md), mục "Giới hạn cần nói rõ").

**Vì sao "Cần xem kỹ" không đồng nghĩa với "Không nên cài"?**
Vì nhãn chỉ lên "Không nên cài" khi có một trong các dấu hiệu nghiêm trọng đã nêu ở mục 5. Các cảnh báo khác chỉ đưa tới "Cần xem kỹ" hoặc chỉ là lưu ý (nguồn: mô tả quy tắc trong [core/verdict/verdict.py](../core/verdict/verdict.py)).

**Vì sao cùng một repo có thể đổi nhãn sau này?**
Vì kết quả gắn với commit. Repo đổi commit thì kết quả cũ không còn bảo đảm.

**Tôi không hiểu một cảnh báo thì làm gì?**
Mở file và dòng được ghi trong cảnh báo và đọc đoạn đó. Nếu vẫn chưa rõ, đừng cài cho đến khi hiểu, hoặc hỏi người bạn tin cậy. Hỏi đáp có trích file và dòng, nhưng vẫn cần tự đọc đoạn đó.

## Nguồn

- [README.md](../README.md)
- [docs/brief.md](brief.md)
- [CLAUDE.md](../CLAUDE.md)
- [core/verdict/verdict.py](../core/verdict/verdict.py)
- [core/workflow/check.py](../core/workflow/check.py)
- [core/workflow/fetch.py](../core/workflow/fetch.py)
- [apps/web/src/lib/check-url.ts](../apps/web/src/lib/check-url.ts)
- [apps/web/src/lib/examples.ts](../apps/web/src/lib/examples.ts)
- [apps/web/src/pages/result-page.tsx](../apps/web/src/pages/result-page.tsx)
- [apps/web/src/pages/run-page.tsx](../apps/web/src/pages/run-page.tsx)
- [apps/web/src/pages/library-page.tsx](../apps/web/src/pages/library-page.tsx)
- [docs/events-api.md](events-api.md)
