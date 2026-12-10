# Architecture Record · Day 24 · Track 3 · Nguyễn Tuấn Hiếu

## 1. System overview

CLI đọc từng case, tạo một `Investigation` riêng. Coordinator lấy order trước, dùng từ khoá chỉ để chọn miền cần điều tra. Dữ liệu MCP quyết định loại vấn đề, số tiền và trách nhiệm. Các specialist là vai trò có quyền tool cố định trong cùng tiến trình Python; không dùng LLM hay framework agent bên ngoài.

```text
Input → Coordinator → Order → Payment / Refund / Shipment → Policy → Verifier → Output
                         │                 │                            │
                         └── ResilientGateway → MCP                     └── Trace
```

## 2. Agent ownership

| Actor | Input | Trách nhiệm | Output/handoff |
| --- | --- | --- | --- |
| Coordinator | case và các handoff | Chọn nhánh, ghép output; không có quyền tool riêng | Draft cho verifier |
| Order/item | case_id, order_id/seller_id đã xác nhận | Chỉ `get_order`, `get_order_items`, `get_seller` | Trạng thái đơn, items, seller IDs; found=false dừng điều tra |
| Payment | case_id, order_id | Chỉ `get_payments`; lọc captured, so authorization và tổng tiền với items + freight | Duplicate ưu tiên trước overcharge; split hợp lệ khi tổng khớp |
| Shipment | case_id, order_id | Chỉ `get_shipment`; so ngày lịch giao với ngày hẹn, thời điểm bàn giao với deadline item muộn nhất | Shipment ID, carrier ID, ngày giao/bàn giao |
| Refund | case_id, order_id | Chỉ `get_refunds`; kiểm trạng thái, requested_at, expected_by và SLA | Pending: không tạo refund mới; failed: đề nghị reissue |
| Policy | case_id, topic | Chỉ `get_policy`; refund, refund_sla, payments, late_delivery, data_sources | Evidence chính sách áp dụng, không dùng lời khách làm luật |
| Verifier | Draft, ledger evidence của case | Không gọi tool; kiểm invariant độc lập với lời khách | PASS hoặc downgrade về manual review |

`OWNERS` được kiểm trước mọi tool call. Order unavailable có items rỗng thì không đoán seller ID. Với nhiều seller, trách nhiệm ở cấp seller nhưng party_id=null vì shipment cấp đơn chưa xác định seller cụ thể.

## 3. Giao tiếp giữa các agent

Envelope giao việc gồm case_id, actor/target, tool và arguments đã xác nhận; trả về data cùng evidence_ref trong ledger. Mỗi lời gọi đi theo `task_assigned → tool_result_consumed → handoff`. Verifier nhận draft bằng CHECK_DRAFT rồi trả VERIFIED hoặc NEEDS_MANUAL_REVIEW. Không có vòng lặp giao việc: mỗi nhánh hữu hạn; retry chỉ ở gateway, tối đa 3 attempts, timeout 60 giây/attempt. Trace không chứa lời khách, prompt hoặc dữ liệu cá nhân.

## 4. Evidence lifecycle

`EvidenceGateway` kiểm response bằng public schema trước khi trả. Specialist lưu nguyên evidence trong ledger theo ref, emit consumed và handoff kèm ref. Output trích toàn bộ ledger đã dùng, verifier kiểm đúng tập ref và entity ID xuất hiện trong data. Ledger chỉ sống trong một `solve_case`; CLI gọi `forget_case` sau mỗi case. Không đọc file server; audit/provenance chỉ do lệnh package/verify có sẵn kiểm tra.

Nhánh thanh toán dùng order + item + payment + policy; nhánh giao trễ dùng order + shipment + item + policy; nhánh refund dùng order + item + payment + refund + refund_sla. Thiếu đơn vẫn trích evidence found=false. GatewayError chuyển sang fallback của CLI; trace các ref đã nhận trước lỗi vẫn được package bảo toàn.

## 5. Failure policy

| Failure | Retry? | Fallback | Trace event/code |
| --- | --- | --- | --- |
| MCP timeout / 5xx / 429 | Có: tối đa 3 lần, exponential backoff + jitter, `call_timeout` 60s (`resilience.py`) | Hết lần retry thì `GatewayError(transient)`, case ra `insufficient_evidence` (`fallback.py`) | `verification_completed`, `FALLBACK_TOOL_TRANSIENT` |
| Not found | Không: cache âm theo idempotency key | `try_call` để agent hạ cấp kết luận, hoặc fallback của CLI | `FALLBACK_TOOL_NOT_FOUND` |
| Response sai evidence contract | Không | Fallback, không dùng dữ liệu đó | `FALLBACK_TOOL_INVALID_RESPONSE` |
| LLM lỗi / timeout / JSON hỏng | Failover qua provider kế tiếp, circuit breaker (`llm_gateway.py`) | Rule fallback bắt buộc | Không trace prompt; ghi `provider` vào attributes nếu cần |
| Source conflict | Không | Gọi policy data_sources, ưu tiên shipment; nếu policy không xác định thì manual review | data_conflicts: delivered_at, sources order/shipment, selected_source shipment, CARRIER_TRACKING_AUTHORITATIVE |
| Invalid specialist result / thiếu trường | Không | MissingEvidence/KeyError/TypeError/lỗi số học → giữ evidence đã nhận, không hoàn tiền, confidence 0.2 | verification_completed; cause REQUIRED_FACT_MISSING hoặc lý do cụ thể |

Kiểm thử offline: `day24 simulate` và `pytest` (xem `docs/resilience.md`).

Retry phải có giới hạn và idempotent. Không chuyển missing evidence thành dữ liệu phỏng đoán.

## 6. Verification invariants

- Tổng Decimal của refund_lines đúng bằng recommended_refund_brl, không âm; làm tròn 2 chữ số HALF_UP.
- no_action hoàn 0; action_required có hành động; insufficient_evidence confidence ≤ 0.3 và hoàn 0.
- Tập ref output đúng ledger của case hiện tại; mỗi ref có consumed trước handoff; miền evidence bắt buộc khớp issue.
- Affected entities khớp ledger, ID và party_id cụ thể phải xuất hiện trong MCP data; không thêm ID từ lời khách.
- late_delivery_seller chỉ quy cho seller; late_delivery_logistics chỉ quy cho logistics_provider. Multi-seller không đoán party_id.
- Confidence nằm trong [0,1]: 0.97 thường, 0.98 khi bác lời khai bằng ngày giao, 0.95 khi nguồn xung đột đã giải quyết, 0.2 khi thiếu evidence. Đây là mức thiết kế, chưa hiệu chỉnh bằng nhãn thật.
- CLI kiểm schema output trước khi ghi. Verifier không đạt invariant thì tạo fallback, không sửa tay kết quả.

## 7. Reproducibility

Python 3.11.9, CPU, rules-only (`LLM_PROVIDER` rỗng), xử lý tuần tự 100 case; không có tham số model hay GPU. Giữ nguyên RetryPolicy: 3 attempts, base_delay 0.5s, max_delay 8s, jitter 0.25, call_timeout 60s. Không chỉnh markers vì lỗi thực `503 service unavailable, try again` đã được nhận diện.

Thư viện trong lần chạy: mcp 2.3.0, httpx2 2.18.1, jsonschema 4.26.0, python-dotenv 1.2.4, pytest 8.4.2, ruff 0.17.6, uvicorn 0.56.0. pyproject giữ khoảng phiên bản gốc; không có lock toàn bộ dependency, nên cần các phiên bản này nếu muốn tái lập môi trường gần nhất. Dữ liệu olist-v2 được build-world kiểm hash. Fault injection và jitter không đặt seed từ CLI; số retry/fallback có thể khác giữa lần chạy.

Lệnh kiểm: `python -m pytest -q tests src/student_agent/test_workflow.py advanced/tests` (65 test gốc + 12 workflow + 21 bonus = 98 PASS); `ruff check advanced src/student_agent/workflow.py src/student_agent/test_workflow.py`; `day24 simulate`. Regression nằm trong module mới để giữ nguyên tests/ theo RULES; chỉ dùng dữ liệu synthetic, không đưa evidence test vào submission.

Commit dự đoán gốc `9b2e126` có trước thí nghiệm đầu tiên. Lần tái lập có thêm commit dự đoán cục bộ `0162438` trước khi chạy; đã biết số đo lần trước nên không coi đây là dự đoán mù. Thí nghiệm khởi động server riêng cho mỗi mức 0 / 0.05 / 0.2; cổng 8001 / 8002 / 8003, MCP_ENDPOINT tương ứng trong môi trường tiến trình. Sau đó khởi động lại server không lỗi, `day24 run --note final`, `day24 validate`, `day24 package`, `day24 verify --mssv 2A202603374`. CSV hiện tại chỉ có 4 lần chạy mới, không phục hồi số đo hay ZIP cũ. Bản nộp gồm code, báo cáo và artifacts tái lập này cùng hai bonus.

### 7.1. Hai bài bonus

`advanced/case_review/server.py` là MCP Apps server độc lập, chỉ đọc outputs và trace nộp bài. Bốn tool cung cấp duyệt, danh sách và đánh dấu; flags ghi riêng vào `review/flags.jsonl`, idempotent theo case/reason. UI resource dùng Apps extension của MCP SDK, MIME `text/html;profile=mcp-app`. Host local cung cấp hai lớp iframe sandbox và cầu nối JSON-RPC kiểm nguồn message, vòng initialize và visibility. Reviewer không gọi Evidence Gateway và không tạo evidence ref mới.

`advanced/ag_ui/server.py` chạy nguyên solve_case qua ObservingGateway/ObservingTrace. AttemptSource quan sát lời gọi thật bên trong ResilientGateway, phát CUSTOM khi retry; không thay thuật toán retry. AG-UI SDK 1.0.0 và EventEncoder tạo SSE. Timeline public đi qua STATE_DELTA, output giữ riêng trong bộ nhớ theo thread (tối đa 128 phiên); chat chỉ tra output phía server. Mọi tool call có đủ START/ARGS/END/RESULT, step giao việc được đóng cả khi lỗi. Browser huỷ request thì task và session MCP bị huỷ theo; timeout toàn run 240s. Không đưa prompt, raw exception, key hoặc dữ liệu khách nguyên bản lên frontend.

Trace AG-UI lưu file UUID riêng, không ghi vào trace chính, outputs hay runs.csv. `advanced/demo.py` dùng Playwright 1.65.3 với Chromium/Edge headless, khởi động mock fault=0.05 và hai UI local, lưu ảnh cùng sự kiện thực trong advanced/evidence. SHA-256 của output/trace/CSV/ZIP/workflow bài chính phải giữ nguyên trước và sau demo. Hướng dẫn và giới hạn single-process nằm ở `advanced/README.md`.
