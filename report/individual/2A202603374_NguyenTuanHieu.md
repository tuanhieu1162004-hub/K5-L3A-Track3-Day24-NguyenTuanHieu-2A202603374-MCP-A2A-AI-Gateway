# Báo cáo Day 24 · Track 3 · Nguyễn Tuấn Hiếu · 2A202603374

Fork: https://github.com/tuanhieu1162004-hub/K5-L3A-Track3-Day24-NguyenTuanHieu-2A202603374-MCP-A2A-AI-Gateway

## 0. Dự đoán (trước thí nghiệm)

Commit dự đoán: `9b2e126`, thông điệp `Du doan thi nghiem Day 24`, trước các run `fault=...`.

Giả sử khoảng 500 lời gọi logic cho 100 case, tối đa 3 attempts/lời gọi, lỗi độc lập với xác suất p. Số retry kỳ vọng xấp xỉ N(p+p²); số lời gọi thất bại sau retry xấp xỉ Np³. Một case dừng khi nguồn bắt buộc không trả lời, nên số request thực tế có thể giảm.

| Điều kiện | Dự đoán retries | Dự đoán fallback_cases | Vì sao |
|---|---:|---:|---|
| fault=0 | 0 | 0 | Không tiêm lỗi mạng; đơn không tồn tại vẫn là evidence found=false, không phải lỗi gateway. |
| fault=0.05 | 20–40 | 0–1 | Khoảng 26 retry/500 request; xác suất hết 3 attempts là 0.000125. |
| fault=0.2 | 100–150 | 2–6 | Khoảng 120 retry/500 request; xác suất hết 3 attempts là 0.008. |

Đối chiếu: fault=0 đúng 0 retry/0 fallback; fault=0.05 ghi 20 retry/0 fallback, nằm trong khoảng dự đoán; fault=0.2 ghi 93 retry, thấp hơn khoảng 100–150, và 3 fallback nằm trong khoảng 2–6. Sai lệch retry do ước lượng ban đầu 500 request, trong khi workflow thực dùng 407 request ở fault=0 và 399 request ở fault=0.2 (case lỗi dừng sớm). Với N=399, kỳ vọng N(0.2+0.2²)=95.76 retry, gần 93 đo được. Một lần chạy ngẫu nhiên chưa đủ để kết luận phân phối thực nghiệm hay độ tin cậy thống kê.

## 1. Thí nghiệm độ bền

Nguồn: `results/runs.csv`; mỗi run đủ 100 case, xử lý tuần tự, cùng workflow SHA `2b5530396826`, mặc định 3 attempts, timeout 60s và jitter 0.25. Server local được khởi động riêng cho mỗi điều kiện, không đặt seed; cổng lần lượt 8001/8002/8003, không tiêm latency.

| note | workflow_sha | requests | server_calls | retries | failures | fallback_cases |
|---|---|---:|---:|---:|---:|---:|
| fault=0 | 2b5530396826 | 407 | 407 | 0 | 0 | 0 |
| fault=0.05 | 2b5530396826 | 407 | 427 | 20 | 0 | 0 |
| fault=0.2 | 2b5530396826 | 399 | 492 | 93 | 3 | 3 |
| final | 2b5530396826 | 407 | 407 | 0 | 0 | 0 |

Trong lần fault=0.05, retry che toàn bộ lỗi gateway: failures=0 và fallback_cases=0 sau 20 retry. Tại fault=0.2, có 3 lời gọi vẫn thất bại sau 3 attempts. `failures` là số lời gọi logic thất bại sau cơ chế retry, không phải tổng lần nhận 503. Tại fault=0.2 có 96 attempts lỗi (93 retry cộng 3 attempts cuối thất bại), 396 requests thành công, tổng server_calls=492.

Không có lời gọi trùng trong workflow hiện tại: cache_hits=0 ở cả 3 điều kiện. Vì vậy server_calls − requests đúng bằng retries: 0 ở fault=0, 20 ở fault=0.05 và 93 ở fault=0.2. Không lấy thí nghiệm này để tuyên bố cache làm giảm calls; hiệu quả dedup được kiểm riêng bằng simulate.

Ba case gateway fallback tại fault=0.2: `L3A_MOCK_063` lỗi get_policy, `L3A_MOCK_090` lỗi get_payments, `L3A_MOCK_094` lỗi get_order; đều là transient 503 hết 3 attempts. CLI tạo insufficient_evidence, confidence=0.2, hoàn 0 BRL, cần manual review. Với lần final không lỗi, các case này lần lượt là late_delivery_seller, refund_pending, late_delivery_seller. Fallback bảo toàn khả năng chạy tiếp, nhưng thiếu evidence có thể làm case bị 0 điểm.

Hai run dev được giữ nguyên: SHA `4d9cf210ba66` là bản trước khi bổ sung verifier kiểm miền evidence và ID; SHA `2b5530396826` là bản hoàn thiện. Cả hai dùng note dev, không phải thí nghiệm. Không chạy lại thí nghiệm sau khi xem số đo; final chạy không lỗi theo yêu cầu để gói nộp không giữ fallback do fault=0.2. Lần final có 100 output, 1721 trace events, 407 refs; 9 output insufficient_evidence là đơn không tồn tại có evidence found=false, khác với fallback_cases của CLI (=0).

## 2. Naive so với resilient

Kết quả thực của `day24 simulate` (offline):

| Scenario | Naive | Calls naive | Resilient | Calls resilient | Retry | Dedup | LLM provider |
|---|---|---:|---|---:|---:|---:|---|
| happy_path | OK | 4 | OK | 4 | 0 | 0 | — |
| transient_timeout | CRASH | 2 | OK | 3 | 1 | 0 | — |
| server_503_twice | CRASH | 1 | OK | 4 | 2 | 0 | — |
| hung_call | OK | 2 | OK | 3 | 1 | 0 | — |
| full_outage | CRASH | 2 | FALLBACK | 4 | 2 | 0 | — |
| not_found | CRASH | 1 | FALLBACK | 1 | 0 | 0 | — |
| bad_response | CRASH | 2 | FALLBACK | 2 | 0 | 0 | — |
| duplicate_calls | OK | 5 | OK | 2 | 0 | 3 | — |
| llm_primary_down | CRASH | 1 | OK | 1 | 0 | 0 | secondary |
| llm_bad_json | CRASH | 1 | OK | 1 | 0 | 0 | secondary |
| llm_all_down | CRASH | 1 | FALLBACK | 1 | 0 | 0 | rule_fallback |

Ở server_503_twice, naive dừng ngay call đầu; resilient phân loại 503 là transient, backoff có giới hạn rồi retry 2 lần, hoàn tất với 4 calls. Ở duplicate_calls, cache theo `(case_id, tool, args)` cùng cơ chế chia sẻ in-flight giảm calls từ 5 xuống 2, dedup=3. full_outage vẫn fallback sau giới hạn retry, không biến thiếu dữ liệu thành kết luận chắc chắn. not_found chỉ gọi 1 lần vì không retry lỗi vĩnh viễn. Các scenario LLM chỉ kiểm gateway có sẵn; workflow bài nộp không sử dụng LLM.

## 3. Phân tích 3 case

Các ref dưới đây lấy từ output và consumed events của lần final, khớp gói ZIP. Nội dung bản ghi được kiểm qua MCP; không đọc dữ liệu server trực tiếp.

### 3.1 L3A_MOCK_007 — insufficient_evidence

Khách nói đã trả tiền cho order `17730abfa8d9d28e57620c6e99043790` nhưng không nhận thông tin. Coordinator giao order-agent gọi get_order. Ref `ev_MOCK_lL3DWUg-M-5hLxZVrDtQaFiwvMxsbQMR` trả found=false. Agent handoff SOURCE_NOT_FOUND; không gọi payment hay đoán số tiền từ lời khách. Verifier chấp nhận insufficient_evidence / needs_investigation, confidence 0.2, hoàn 0 BRL và ESCALATE_TO_MANUAL_REVIEW. Không dùng unsupported_claim vì không có bản ghi để bác lời khai.

### 3.2 L3A_MOCK_021 — xung đột nguồn

Khách nói đơn `be8e82214fcaada34c6b645f54e20737` trễ 22 ngày. Order-agent get_order có ngày giao 2018-01-08 17:35:24, trong khi shipment-agent get_shipment cho 2018-01-09 19:35:24. Ngày hẹn là 2017-12-18; ngày giao theo shipment trễ 22 ngày lịch. Policy-agent lấy data_sources để chọn shipment, ghi data_conflicts với selected_source=shipment; late_delivery quy định hoàn tổng freight.

| Tool / vai trò | Ref final |
|---|---|
| get_order / order-agent | ev_MOCK_NYYrdkBPkkauU8jh9F8QuYGRg7QtxUht |
| get_shipment / shipment-agent | ev_MOCK_ylIfAutq7dUz_RffEywyNCNOlZTfbxqx |
| get_policy(data_sources) / policy-agent | ev_MOCK_8u-eVGVStEOvD37RX0bWyRERhWoZ8IHw |
| get_policy(late_delivery) / policy-agent | ev_MOCK_FeBC9kPWe0bX96X4qgVkGRWuuFmhPdw- |
| get_order_items / order-agent | ev_MOCK_H2dCiBg6jIS__NDun20tx6O8KMKMCuEq |

Bàn giao 2017-11-29 18:59:01 trước shipping_limit_date 2017-12-04 03:31:44, nên late_delivery_logistics, trách nhiệm carrier_loggi. Hoàn 14.10 BRL, bằng freight item; confidence 0.95 vì phải giải quyết xung đột. Không lấy số ngày trong lời khách làm căn cứ, dù ở case này nó khớp shipment.

### 3.3 L3A_MOCK_022 — chưa chắc seller cụ thể

Khách nói đơn `e6b23db78d4473c921fb9315e04b5c0f` trễ 11 ngày. Shipment cho ngày giao 2017-05-18, ngày hẹn 2017-05-12: trễ 6 ngày lịch, khác lời khách. Order ghi 2017-05-17, nên dùng policy data_sources chọn shipment. Bàn giao 2017-05-04 11:36:47 sau deadline item 2017-04-26 21:01:54; xác định late_delivery_seller theo policy.

| Tool / vai trò | Ref final |
|---|---|
| get_order / order-agent | ev_MOCK_-EMxowtL3j7_bA8y3LHUWWZ6XMQOaC_2 |
| get_shipment / shipment-agent | ev_MOCK_jSwLENZsMuV9BjWlMNvvVekkHgv3XxQj |
| get_policy(data_sources) / policy-agent | ev_MOCK_rilyJkpVmcwU5sImFVzA71v3ZKMrIoZE |
| get_policy(late_delivery) / policy-agent | ev_MOCK_KWQ65uwQyNkNXil8Re-WcuYHxLSTmc8J |
| get_order_items / order-agent | ev_MOCK_R8Ftal57kJ2aRL5YaXsNkQOYU96vozzh |

Hai item thuộc hai seller khác nhau: freight 19.21 + 13.44 = 32.65 BRL. Output hoàn 32.65 BRL, party_type=seller, party_id=null, confidence 0.95. Điểm chưa chắc là seller nào bàn giao muộn vì gateway chỉ có shipment cấp đơn. Không tự quy lỗi cho seller đầu tiên; muốn phân bổ trách nhiệm cụ thể cần evidence bàn giao từng item/seller hoặc chuyển người vận hành xem xét. Chưa có scorer riêng nên không khẳng định case đạt điểm nghiệp vụ tối đa.

## 4. Giới hạn

| Phần mô phỏng | Hệ quả cho kết luận |
|---|---|
| Dữ liệu Olist 2016–2018 cộng tình huống refund và lỗi thanh toán được sinh thêm | Không suy tỷ lệ lỗi kinh doanh thực tế từ 100 case này. |
| Lời khiếu nại sinh theo mẫu tiếng Anh | Bộ luật nhận diện chủ đề chưa chứng minh hiệu quả với tiếng Việt, mơ hồ hoặc nhiều ý. |
| Gateway local, lỗi 503 tiêm ngẫu nhiên | Retry chưa được kiểm chứng với mất kết nối dài hạn hoặc lỗi tương quan giữa dịch vụ. |
| Scorer so với đáp án có sẵn | Schema/provenance hợp lệ không chứng minh kết luận nghiệp vụ đúng trong vận hành thực. |

Ngoài ra, từ khoá chọn nhánh chỉ được kiểm trên mẫu tiếng Anh của đề. Đơn có nhiều refund, refund quá hạn hoặc thiếu timestamp chuyển manual review; chưa có chính sách đủ để tự quyết các trường hợp đó. Không có nhãn để hiệu chỉnh confidence 0.95/0.97/0.98. Bộ kiểm chứng submission kiểm tính hợp lệ, không thay thế scorer nghiệp vụ.

## 5. Ghi nhận hỗ trợ

Dùng Codex để đọc yêu cầu, triển khai workflow, chạy kiểm tra và soạn báo cáo từ số đo thực tế. Đã đọc README, RULES, SUBMISSION, RUBRIC, GUIDE, tài liệu MCP/resilience và schema công khai. Không trao đổi với người học khác trong phiên làm bài này. Người nộp cần tự đọc và giải thích được code theo RULES.

## 6. Bonus

Không thực hiện; tập trung phần bắt buộc.
