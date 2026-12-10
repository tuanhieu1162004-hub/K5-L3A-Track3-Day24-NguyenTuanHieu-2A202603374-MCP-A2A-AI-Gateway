# Bonus Day 24: MCP Apps và AG-UI

Chạy lệnh từ thư mục gốc repo, Python 3.11+. Hai demo dùng lại bài chính trên máy,
không cần tài khoản LLM và không triển khai lên dịch vụ ngoài.

## Cài đặt và kiểm thử

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[dev,advanced]"
.\.venv\Scripts\python.exe -m pytest -q advanced/tests
.\.venv\Scripts\ruff.exe check advanced
```

Các test bonus nằm trong `advanced/tests/`, không sửa thư mục `tests/` của đề.
Test dùng dữ liệu synthetic trong thư mục tạm; ref test không đi vào bài nộp.
Môi trường đã chạy: MCP 2.3.0, AG-UI protocol 1.0.0, Playwright 1.65.3.
Để kiểm cả bài chính lẫn bonus:

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests src/student_agent/test_workflow.py advanced/tests
```

## 1. MCP Apps: duyệt case

Cần có `outputs/*.json` và `traces/trace.jsonl` từ lần chạy bài chính.

```powershell
.\.venv\Scripts\python.exe -m advanced.case_review.host
```

Mở <http://127.0.0.1:8010>. Chọn case, xem assessment, số tiền và từng refund line,
trách nhiệm, xung đột nguồn, timeline và agent đã dùng từng evidence ref. Ref không có
`tool_result_consumed` được hiển thị là **Không liên kết**. Nút đánh dấu ghi riêng
`review/flags.jsonl`; không sửa output gốc. Cùng `(case_id, reason_code)` chỉ ghi một dòng,
kể cả sau khi khởi động lại server.

Server MCP `case-review` có thể kết nối trực tiếp bằng stdio:

```powershell
.\.venv\Scripts\python.exe -m advanced.case_review.server --root .
```

Để tích hợp vào MCP host khác, đặt command là đường dẫn tuyệt đối tới Python trong
`.venv`, args là `-m advanced.case_review.server --root <đường_dẫn_repo>`, và cwd là
thư mục repo. Host cần hỗ trợ extension `io.modelcontextprotocol/ui`.

| Tool | Bề mặt | Kết quả |
|---|---|---|
| `review_case(case_id)` | model / app | Text fallback có nghĩa và structuredContent, UI `ui://case-review/review.html` |
| `flag_case(case_id, reason_code)` | app | Lưu cờ riêng, trả `created=false` nếu đã tồn tại |
| `list_cases()` | model / app | Các case có output trên máy |
| `list_flagged()` | model / app | Các cờ đã lưu |

`Apps` của MCP SDK gắn metadata UI và resource MIME `text/html;profile=mcp-app`.
Host local trong `case_review/host.py` đọc resource và gọi tool bằng `Client(server)`
in-process. Hai iframe sandbox (proxy và view) chuyển tiếp JSON-RPC qua postMessage;
view chỉ nhận từ parent và host chỉ nhận từ iframe proxy của mình. Host đợi
initialized mới chuyển tool-input/result, lọc visibility ở cầu nối model/app, và xử lý
size-changed. UI dùng `textContent` khi hiển thị dữ liệu; không tải script CDN.
Đây là host demo cục bộ, không phải bản triển khai đầy đủ mọi tính năng host như
fullscreen, OAuth hay mở liên kết ngoài. Chỉ chạy một process reviewer để khoá ghi
flag trong bộ nhớ bao phủ mọi lời gọi.

Nguồn giao thức: [MCP Apps stable 2026-01-26](https://github.com/modelcontextprotocol/ext-apps/blob/main/specification/2026-01-26/apps.mdx).

## 2. AG-UI: timeline và chat

Mở hai terminal, đều chạy từ thư mục gốc repo:

```powershell
# Terminal 1: nguồn evidence, đọc key trong .env trên máy
.\.venv\Scripts\day24.exe mock-server --fault-rate 0.05
```

```powershell
# Terminal 2: UI
.\.venv\Scripts\python.exe -m advanced.ag_ui.server
```

Mở <http://127.0.0.1:8020>, nhập case và bấm **Chạy điều tra**. Khi hoàn tất,
hỏi “Hoàn bao nhiêu?”, “Ai chịu trách nhiệm?”, “Bằng chứng nào?” hoặc “Kết luận?”.
Chat chỉ đọc output trong bộ nhớ backend theo threadId; không tin output trong
state do trình duyệt gửi, không gọi MCP lần nữa và không dùng LLM.

- `POST /api/agui` nhận `RunAgentInput`, trả SSE bằng AG-UI Python `EventEncoder`.
- `RUN_STARTED` đầu tiên; đúng một `RUN_FINISHED` hoặc `RUN_ERROR` kết thúc.
- Gateway observer giữ thứ tự START → ARGS → END → RESULT, chung toolCallId.
  Tool result chỉ có ref, domain, found, số attempts; không stream dữ liệu khách.
- `AttemptSource` nằm bên trong `ResilientGateway`, quan sát attempts thực tế.
  `CUSTOM(mcp_attempt)` cho thấy transient đang được retry; không tự thêm retry.
- Trace observer ghép STEP_STARTED/FINISHED theo lần giao việc, thêm mỗi trace
  event vào `/timeline/-`. STATE_SNAPSHOT khởi tạo state, STATE_DELTA cập nhật
  `/output` và `/status`. Frontend tự parse SSE theo từng chunk và áp JSON Patch.
- Chạy đúng `student_agent.workflow.solve_case`, không sửa solver. Trace demo nằm
  ở `traces/agui-trace-<uuid>.jsonl`, không trộn vào trace nộp bài, không ghi output
  vào `outputs/` và không thêm dòng vào `results/runs.csv`.
- Khi đóng tab hoặc bấm Dừng: huỷ producer, huỷ lời gọi MCP đang chờ và đóng session.
  Hết 240 giây cũng kết thúc bằng RUN_ERROR. Lỗi solver, kể cả NotImplementedError,
  được chuyển thành lỗi rõ ràng; không đưa raw exception chứa bí mật ra UI.
- Một thread chỉ chạy một yêu cầu tại một thời điểm; giữ tối đa 128 kết quả trong
  bộ nhớ một process. Khởi động lại backend sẽ mất phiên chat. Chỉ dùng ở localhost.

Nguồn: [AG-UI events](https://docs.ag-ui.com/concepts/events).

## Demo trình duyệt và ảnh minh chứng

```powershell
.\.venv\Scripts\python.exe -m pip install playwright
.\.venv\Scripts\python.exe -m advanced.demo
```

Script dùng Edge/Chrome có sẵn ở đường dẫn Windows thông dụng, chạy headless.
Có thể chỉ định `--browser <path>`; nếu dùng Chromium do Playwright quản lý thì
cài trước bằng `python -m playwright install chromium`. Không mở cửa sổ trình
duyệt mới cho người dùng.

Demo tự khởi động và dừng đúng ba process của nó: MCP fault=0.05 ở 8031, MCP Apps
host ở 8010 và AG-UI ở 8020. Nếu cổng đang dùng, chọn `--mcp-port`, `--review-port`,
`--agui-port` khác; không dừng service có sẵn. Demo duyệt 3 case, đánh dấu case 021,
rồi chạy điều tra case 021 và chat. Vì retry ngẫu nhiên, script có thể chạy nhiều
lần điều tra bonus (tối đa 40) để chụp được ví dụ có retry thật; mọi lần thử được
ghi lại trong demo-results. Đây là demo UI, không phải lần chạy thí nghiệm `fault=...`
trong CSV. Không chọn lọc hay thay số liệu của bài chính.

Minh chứng được tạo sau khi demo chạy thành công:

- `evidence/mcp-apps-review.png`: host, 3 case đã duyệt, case được đánh dấu.
- `evidence/agui-timeline-chat.png`: timeline, retry và câu trả lời chat.
- `evidence/agui-events.json`: sự kiện thực của lần điều tra minh hoạ và chat.
- `evidence/demo-results.json`: số lần thử, số retry, câu trả lời và kiểm tra hash.

Script so sánh SHA-256 của toàn bộ output bài chính, trace nộp bài, CSV, ZIP và
workflow trước/sau; bonus không được làm đổi những tệp này.

## Trả lời câu hỏi thảo luận

**MCP Apps.** Tách reviewer khỏi Evidence Gateway để quyền duyệt không mở rộng
quyền truy vấn evidence. Nên để con người xem khi confidence thấp, khoản hoàn lớn
hoặc dữ liệu xung đột. postMessage chỉ chuyển các field kết quả và sự kiện đã lọc;
không chuyển key, `.env`, prompt, dữ liệu khách nguyên bản hay suy luận riêng.

**AG-UI.** Tool result tóm tắt giảm lộ dữ liệu và dung lượng stream. Snapshot dùng
để khởi tạo/đồng bộ lại toàn bộ state; delta biểu diễn thay đổi kể từ snapshot.
Tab đóng thì huỷ task và session MCP, tránh tiếp tục điều tra vô ích; phiên bị
huỷ không được ghi thành một kết quả hoàn tất.
