# Báo cáo Day 24 · Track 3 · Nguyễn Tuấn Hiếu · 2A202603374

Fork: https://github.com/tuanhieu1162004-hub/K5-L3A-Track3-Day24-NguyenTuanHieu-2A202603374-MCP-A2A-AI-Gateway

## 0. Dự đoán (trước thí nghiệm)

Commit dự đoán: commit đầu tiên thêm báo cáo này, thông điệp `Du doan thi nghiem Day 24`.

Giả sử khoảng 500 lời gọi logic cho 100 case, tối đa 3 attempts/lời gọi, lỗi độc lập với xác suất p. Số retry kỳ vọng xấp xỉ N(p+p²); số lời gọi thất bại sau retry xấp xỉ Np³. Một case dừng khi nguồn bắt buộc không trả lời, nên số request thực tế có thể giảm.

| Điều kiện | Dự đoán retries | Dự đoán fallback_cases | Vì sao |
|---|---:|---:|---|
| fault=0 | 0 | 0 | Không tiêm lỗi mạng; đơn không tồn tại vẫn là evidence found=false, không phải lỗi gateway. |
| fault=0.05 | 20–40 | 0–1 | Khoảng 26 retry/500 request; xác suất hết 3 attempts là 0.000125. |
| fault=0.2 | 100–150 | 2–6 | Khoảng 120 retry/500 request; xác suất hết 3 attempts là 0.008. |

Các khoảng là dự đoán, không phải số đo. Phần đối chiếu, bảng số liệu và phân tích case được bổ sung sau khi chạy thật.

## 1. Thí nghiệm độ bền

Chưa chạy thí nghiệm; chưa có số đo.

## 2. Naive so với resilient

Chưa chạy `day24 simulate`.

## 3. Phân tích 3 case

Chỉ phân tích sau khi có output và evidence thực qua MCP.

## 4. Giới hạn

| Phần mô phỏng | Hệ quả cho kết luận |
|---|---|
| Dữ liệu Olist 2016–2018 cộng tình huống refund và lỗi thanh toán được sinh thêm | Không suy tỷ lệ lỗi kinh doanh thực tế từ 100 case này. |
| Lời khiếu nại sinh theo mẫu tiếng Anh | Bộ luật nhận diện chủ đề chưa chứng minh hiệu quả với tiếng Việt, mơ hồ hoặc nhiều ý. |
| Gateway local, lỗi 503 tiêm ngẫu nhiên | Retry chưa được kiểm chứng với mất kết nối dài hạn hoặc lỗi tương quan giữa dịch vụ. |
| Scorer so với đáp án có sẵn | Schema/provenance hợp lệ không chứng minh kết luận nghiệp vụ đúng trong vận hành thực. |

## 5. Ghi nhận hỗ trợ

Dùng Codex để đọc yêu cầu, triển khai workflow, chạy kiểm tra và soạn báo cáo từ số đo thực tế. Đã đọc README, RULES, SUBMISSION, RUBRIC, GUIDE, tài liệu MCP/resilience và schema công khai. Không trao đổi với người học khác trong phiên làm bài này. Người nộp cần tự đọc và giải thích được code theo RULES.

## 6. Bonus

Không thực hiện; tập trung phần bắt buộc.

## Ghi ch? t?i l?p tr?n m?y

B?n l?m tr??c ?? ???c ho?n t?c theo y?u c?u. L?n b? sung n?y kh?i ph?c code c?a ch?nh phi?n l?m b?i v? ch?y m?i to?n b? s? ?o, output, trace v? ZIP. D? ?o?n g?c n?m trong commit 9b2e126, c? tr??c th? nghi?m ??u ti?n. ?? bi?t k?t qu? l?n tr??c (20 retry ? 0.05; 93 retry v? 3 fallback ? 0.2), n?n l?n n?y l? t?i l?p, kh?ng tuy?n b? d? ?o?n m?. Gi? nguy?n c?c kho?ng d? ?o?n g?c ?? ??i chi?u. Commit c?c b? th?m l?i b?o c?o n?y ???c t?o tr??c c?c l?n t?i l?p; kh?ng push.
