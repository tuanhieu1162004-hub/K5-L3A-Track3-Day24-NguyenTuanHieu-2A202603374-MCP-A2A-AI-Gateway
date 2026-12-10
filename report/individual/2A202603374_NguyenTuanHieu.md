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

Đối chiếu lần tái lập: fault=0 ghi 0 retry/0 fallback; fault=0.05 ghi 21 retry/0 fallback; fault=0.2 ghi 104 retry/2 fallback. Cả ba kết quả nằm trong các khoảng dự đoán gốc. Ước lượng ban đầu dùng 500 request, trong khi thực tế fault=0 có 407 request và fault=0.2 có 400 request vì case lỗi dừng sớm. Với N=400, kỳ vọng N(0.2+0.2²)=96.00 retry, so với 104 đo được. Một lần chạy ngẫu nhiên chưa đủ để suy ra độ tin cậy thống kê.

Bản làm trước đã được hoàn tác theo yêu cầu. Lần này khôi phục code của chính phiên làm bài và sinh mới toàn bộ số đo, output, trace, audit và ZIP. Dự đoán gốc trong commit `9b2e126` có trước thí nghiệm đầu tiên; commit cục bộ `0162438` ghi lại dự đoán và lý do tái lập trước tất cả run hiện tại. Đã biết kết quả lần trước (20 retry ở 0.05; 93 retry và 3 fallback ở 0.2), nên lần này là tái lập, không tuyên bố dự đoán mù. Không khôi phục kết quả chạy cũ, không sửa tay artifacts. Bản nộp sử dụng số đo và artifacts của lần tái lập này.

## 1. Thí nghiệm độ bền

Nguồn số liệu: `results/runs.csv` do CLI sinh mới. Mỗi điều kiện xử lý tuần tự 100 case, cùng workflow SHA, 3 attempts tối đa, timeout 60s, jitter 0.25; không tiêm latency và không đặt seed. Khởi động server riêng cho từng mức lỗi ở các cổng 8001/8002/8003, cập nhật MCP_ENDPOINT trong tiến trình chạy. Lần final khởi động lại server ở cổng 8001, fault-rate=0.

| note | workflow_sha | requests | server_calls | retries | failures | fallback_cases |
|---|---|---:|---:|---:|---:|---:|
| fault=0 | 2b5530396826 | 407 | 407 | 0 | 0 | 0 |
| fault=0.05 | 2b5530396826 | 407 | 428 | 21 | 0 | 0 |
| fault=0.2 | 2b5530396826 | 400 | 504 | 104 | 2 | 2 |
| final | 2b5530396826 | 407 | 407 | 0 | 0 | 0 |

Ở fault=0.05, 21 retry che được lỗi gateway trong lần chạy này: failures=0, fallback_cases=0. Ở fault=0.2, vẫn còn 2 lời gọi logic thất bại sau 3 attempts; fallback_cases=2. failures chỉ đếm lời gọi logic thất bại sau cơ chế retry, không đếm mọi attempt nhận 503. Tại fault=0.2 có 106 attempts lỗi, 398 request thành công, tổng server_calls=504.

cache_hits=0 ở cả ba mức lỗi: workflow không yêu cầu trùng tool/arguments trong một case. Vì vậy server_calls − requests bằng retries: 0 ở fault=0, 21 ở fault=0.05 và 104 ở fault=0.2. Không dùng số đo này để tuyên bố cache giảm calls; dedup được kiểm riêng bằng simulate.

Case fallback tại fault=0.2:

- `L3A_MOCK_001`: `get_order` nhận 503 hết 3 attempts. CLI chuyển insufficient_evidence / needs_investigation, confidence 0.2, hoàn 0 BRL. Ở lần final không lỗi, case là `canceled_order_paid`.
- `L3A_MOCK_025`: `get_order` nhận 503 hết 3 attempts. CLI chuyển insufficient_evidence / needs_investigation, confidence 0.2, hoàn 0 BRL. Ở lần final không lỗi, case là `late_delivery_logistics`.

Fallback cho phép chạy tiếp các case khác, nhưng thiếu evidence bắt buộc có thể làm case bị 0 điểm. Không chạy lại thí nghiệm để lựa số đẹp; lần final không lỗi là yêu cầu của đề. Cả bốn run tái lập được giữ trong CSV.

Lần final có 100 output, 1721 trace events và 407 ref riêng biệt; retries=0, failures=0, fallback_cases=0. Có 9 output insufficient_evidence do đơn không tồn tại với found=false; chúng khác fallback do lỗi gateway. Không chỉnh code sau run final.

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

Khách nói đã trả tiền cho order `17730abfa8d9d28e57620c6e99043790` nhưng không nhận thông tin. Coordinator giao order-agent gọi get_order. Ref `ev_MOCK_6ozbocY6uNnVMDZzuM2wTeEUMnwDxIHh` trả found=false. Agent handoff SOURCE_NOT_FOUND; không gọi payment hay đoán số tiền từ lời khách. Verifier chấp nhận insufficient_evidence / needs_investigation, confidence 0.2, hoàn 0 BRL và ESCALATE_TO_MANUAL_REVIEW. Không dùng unsupported_claim vì không có bản ghi để bác lời khai.

### 3.2 L3A_MOCK_021 — xung đột nguồn

Khách nói đơn `be8e82214fcaada34c6b645f54e20737` trễ 22 ngày. Order-agent get_order có ngày giao 2018-01-08 17:35:24, trong khi shipment-agent get_shipment cho 2018-01-09 19:35:24. Ngày hẹn là 2017-12-18; ngày giao theo shipment trễ 22 ngày lịch. Policy-agent lấy data_sources để chọn shipment, ghi data_conflicts với selected_source=shipment; late_delivery quy định hoàn tổng freight.

| Tool / vai trò | Ref final |
|---|---|
| get_order / order-agent | ev_MOCK_nzAdI_FI4zgh52OTgQivaKCeD0UFma_B |
| get_shipment / shipment-agent | ev_MOCK_ynwFthL-X0g-uEve8zY0FIx5MuiBPG-B |
| get_policy(data_sources) / policy-agent | ev_MOCK_p5El29lhJKqs64cO6lIom_ZyhuFDI9vi |
| get_policy(late_delivery) / policy-agent | ev_MOCK_3JUpefVH-snbh8KSoWGpKUV2YZ6Pg_a5 |
| get_order_items / order-agent | ev_MOCK_P9_6Zni1CEYptUryAyisr1vDLyLMRKq1 |

Bàn giao 2017-11-29 18:59:01 trước shipping_limit_date 2017-12-04 03:31:44, nên late_delivery_logistics, trách nhiệm carrier_loggi. Hoàn 14.10 BRL, bằng freight item; confidence 0.95 vì phải giải quyết xung đột. Không lấy số ngày trong lời khách làm căn cứ, dù ở case này nó khớp shipment.

### 3.3 L3A_MOCK_022 — chưa chắc seller cụ thể

Khách nói đơn `e6b23db78d4473c921fb9315e04b5c0f` trễ 11 ngày. Shipment cho ngày giao 2017-05-18, ngày hẹn 2017-05-12: trễ 6 ngày lịch, khác lời khách. Order ghi 2017-05-17, nên dùng policy data_sources chọn shipment. Bàn giao 2017-05-04 11:36:47 sau deadline item 2017-04-26 21:01:54; xác định late_delivery_seller theo policy.

| Tool / vai trò | Ref final |
|---|---|
| get_order / order-agent | ev_MOCK_QBYfMY1h5o8oZ5DgrntiBBO-3YRwchjH |
| get_shipment / shipment-agent | ev_MOCK_WjhiIgXZqp86_dppNGI7m6gniSPBWZwK |
| get_policy(data_sources) / policy-agent | ev_MOCK_fO-HSIxnK-OoauZSPZEHrScwSJZyeSP3 |
| get_policy(late_delivery) / policy-agent | ev_MOCK_LlKD77VtYO7uq9qLAlAeyK-D_ZJhEq3v |
| get_order_items / order-agent | ev_MOCK_QcoZLQqoQUhpv2dD0VRlGUtepL60Xf6R |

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

Dùng Codex để đọc yêu cầu, triển khai workflow, báo cáo từ số đo thực tế. Đã đọc README, RULES, SUBMISSION, RUBRIC, GUIDE, tài liệu MCP/resilience và schema công khai.

## 6. Bonus — MCP Apps và AG-UI

Đã thực hiện cả hai bài trong `advanced/`. Hướng dẫn cài đặt, chạy bằng PowerShell, cấu hình MCP stdio, giới hạn và câu hỏi thảo luận nằm ở [advanced/README.md](../../advanced/README.md).

### 6.1. MCP Apps: duyệt case và đánh dấu

Server `case-review` có review_case, flag_case, list_cases, list_flagged; sử dụng Apps extension của MCP SDK 2.3.0. review_case có `_meta.ui.resourceUri`, flag_case có `visibility=["app"]`, HTML resource có MIME `text/html;profile=mcp-app`. Text fallback vẫn trả được kết luận và số tiền cho host không hỗ trợ Apps.

Host local chạy ở cổng 8010, chứa sandbox proxy và view iframe, trao đổi JSON-RPC qua postMessage: initialize → initialized → tool-input/tool-result, tools/call và size-changed. Render dữ liệu bằng textContent, không tải CDN. Cầu nối của host kiểm tra visibility, chỉ nhận message từ iframe của mình. Server chỉ đọc output và trace chính; đánh dấu ghi riêng `review/flags.jsonl`.

Demo đã mở 3 case: L3A_MOCK_001, L3A_MOCK_007, L3A_MOCK_021. Case L3A_MOCK_021 được đánh dấu DATA_CONFLICT; chạy lại demo trả thông báo “Đánh dấu đã có, không tạo trùng.”. Cặp case/reason này chỉ có một dòng trong flags. Case 021 hiển thị 5 ref, đều liên kết với agent đã consumed; fixture riêng kiểm trường hợp ref không liên kết.

11 test MCP Apps PASS: client in-process `Client(server)`, metadata/resource MIME, text fallback, evidence linkage, 4 dạng path traversal, flag idempotent qua gọi đồng thời và khởi động lại, 4 reason_code không hợp lệ và host chặn model gọi tool app-only/cross-origin.

![MCP Apps: 3 case đã duyệt, case 021 và đánh dấu, evidence cùng timeline](../../advanced/evidence/mcp-apps-review.png)

### 6.2. AG-UI: điều tra trực tiếp và chat

App ở cổng 8020 chạy nguyên solve_case, bọc gateway/trace bằng observer. MCP tool → START/ARGS/END/RESULT; task/handoff → STEP_STARTED/STEP_FINISHED; mọi trace event → STATE_DELTA thêm timeline. Snapshot khởi tạo state; delta cuối thay output và status. EventEncoder của AG-UI SDK 1.0.0 tạo SSE; frontend tự đọc fetch ReadableStream và áp JSON Patch.

Demo dùng Evidence Gateway thật trên máy, `fault-rate=0.05`, cổng 8031. Lần minh hoạ thành công có 5 lời gọi tool logic, 1 retry thực và 20 sự kiện timeline, status=done. Để bắt được ví dụ có retry ngẫu nhiên, script đã thực hiện 1 lần điều tra bonus trong lượt demo cuối; từng lần được ghi ở [demo-results.json](../../advanced/evidence/demo-results.json). Các lần này không được ghi vào CSV thí nghiệm chính.

Chat hỏi “Hoàn bao nhiêu?” trong cùng thread nhận: “Case L3A_MOCK_021: đề xuất hoàn 14.10 BRL; trạng thái action_required.”. Số lời gọi tool không tăng khi chat. Backend chỉ dùng output lưu phía server, bỏ qua output giả trong state từ client. [agui-events.json](../../advanced/evidence/agui-events.json) chứa sự kiện thực của điều tra và chat; đã kiểm lại thứ tự cả hai run và replay state thu được case 021/status=done.

10 test AG-UI PASS: thứ tự tool/step/text và terminal events; replay snapshot/delta có đủ 5 event bắt buộc; retry và lọc dữ liệu; chat cùng thread và tách thread; NotImplementedError/RuntimeError/TimeoutError; outage MCP; case không hợp lệ; HTTP/SSE; huỷ request khi MCP đang chờ; huỷ ngay sau snapshot và khoá thread khi đang chạy. Các case parametrized được tính trong tổng 10 test.

Trace demo ghi `traces/agui-trace-<uuid>.jsonl`. Đóng tab hoặc bấm Dừng huỷ task và MCP session. Không stream key, prompt, raw exception hay toàn bộ dữ liệu khách. Không ghi output demo vào outputs chính.

![AG-UI: timeline, retry thật và chat theo output](../../advanced/evidence/agui-timeline-chat.png)

### 6.3. Kiểm tra bảo toàn bài chính và giới hạn bonus

Trình duyệt chạy headless bằng Playwright 1.65.3 với Edge/Chrome có sẵn; không tạo ảnh minh hoạ bằng AI. Demo không có page error. SHA-256 trước/sau của toàn bộ output bài chính, trace nộp, runs.csv, submission.zip và workflow bằng nhau (`submission_artifacts_unchanged=true`). 98 test toàn bài PASS: 65 test gốc + 12 workflow + 21 bonus. Lint PASS; verify bài chính vẫn 9/9 PASS.

Host MCP Apps là host demo local, không triển khai mọi tính năng như fullscreen/OAuth. Journal flags có khoá trong một process, không dùng nhiều worker ghi cùng file. AG-UI giữ tối đa 128 phiên trong RAM; restart mất lịch sử chat. Không suy retry của lượt demo được chọn ra tỷ lệ lỗi thống kê. Không thay hoặc chọn lại số đo thí nghiệm trong mục 1.

## 7. Kiểm tra trên máy

- `pytest -q tests src/student_agent/test_workflow.py`: 77 PASS (65 test gốc, 12 regression).
- `python -m pytest -q tests src/student_agent/test_workflow.py advanced/tests`: 98 PASS.
- `ruff check advanced src/student_agent/workflow.py src/student_agent/test_workflow.py`: PASS.
- `day24 build-world` và `day24 validate-inputs`: dữ liệu đúng hash, 100 case.
- `day24 validate`: 100 output / 1721 trace events hợp schema.
- `day24 package`: đã tạo submission/submission.zip từ lần final không lỗi.
- `day24 verify --mssv 2A202603374`: cả 9/9 mục PASS, 407 ref có provenance đúng key.
- Các thư mục và module được bảo vệ trong RULES giữ nguyên so với bản gốc.
- Commit dự đoán có trước thí nghiệm; bản nộp gồm code, báo cáo, CSV, ZIP và hai bonus. Người học tự nộp URL fork trên LMS.
