# X-Orchestra

**Một AI điều phối. Nhiều AI CLI. Mỗi agent một nhiệm vụ có thể kiểm chứng.**

X-Orchestra nhận mục tiêu, nhờ một CLI AI tạo kế hoạch có cấu trúc, rồi chạy các nhiệm vụ độc lập song song bằng Claude Code, Codex, Antigravity, Gemini CLI hoặc chương trình CLI riêng. Mỗi task có Git worktree riêng; task sau nhận cả code và báo cáo của task trước. Trạng thái được lưu bằng SQLite để có thể tiếp tục sau gián đoạn.

**Phiên bản 0.1.0 — alpha, ưu tiên Linux/Ubuntu/WSL.** Python 3.11+, Git, không có dependency Python lúc chạy. Chạy demo không cần tài khoản AI. Adapter thật cần CLI đã được cài và đăng nhập trong cùng môi trường.

[Nghiên cứu các công cụ đã có](docs/RESEARCH.md) · [Kiến trúc](docs/ARCHITECTURE.md) · [CLI và provider](docs/PROVIDERS.md) · [Hướng dẫn vận hành](docs/OPERATIONS.md) · [Giới hạn và bảo mật](SECURITY.md)

## 1. Luồng hoạt động

```mermaid
flowchart TD
    G["Mục tiêu của bạn"] --> M["AI điều phối: lập kế hoạch JSON"]
    M --> V["Kiểm tra agent, dependency và phạm vi file"]
    V --> S["Scheduler và SQLite"]
    S --> A["Worker A: Claude Code"]
    S --> B["Worker B: Codex"]
    A --> R["Worker review: nhận code của A và B"]
    B --> R
    R --> I["Nhánh tích hợp và báo cáo"]
    S -. "trạng thái, logs, patch" .-> E["Bằng chứng cục bộ"]
```

AI quyết định **nên làm gì và giao cho ai**. Chương trình quyết định **khi nào task đủ điều kiện chạy**, giới hạn số tiến trình, lưu kết quả và xử lý lỗi. Không cần tốn thêm một lượt model để kiểm tra một dependency đã hoàn tất hay chưa.

## 2. Chạy thử trong hai phút

Trong terminal Ubuntu/WSL hoặc Linux có Python 3.11+ và Git:

```bash
git clone https://github.com/www-donghanhcungban-org/X-Orchestra.git
cd X-Orchestra
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
xorchestra demo
```

Demo chạy trọn luồng lập kế hoạch → hai worker song song → reviewer phụ thuộc cả hai → unit test → nhánh tích hợp → báo cáo. **Các worker demo là subprocess xác định, không phải model AI.** Không có request đến nhà cung cấp, chi phí AI hoặc yêu cầu API key.

Kết quả có dạng:

```text
RUN  greeting             demo-coder-a / command (attempt 1)
RUN  numbers              demo-coder-b / command (attempt 1)
DONE greeting             1 changed file(s), 0 check(s)
DONE numbers              1 changed file(s), 0 check(s)
RUN  review               demo-reviewer / command (attempt 1)
DONE review               0 changed file(s), 1 check(s)
Status: completed
Summary: succeeded
```

Lệnh in đường dẫn report, worktree và nhánh Git để xem. Demo tạo một repo mẫu riêng; không sửa source X-Orchestra.

Có thể chạy từ source khi chưa muốn cài package:

```bash
PYTHONPATH=src python3 -m xorchestra demo
```

## 3. Dùng các CLI AI thật

### Bước 1: chuẩn bị CLI và cấu hình

Cài và đăng nhập từng CLI theo tài liệu nhà cung cấp trong [PROVIDERS.md](docs/PROVIDERS.md). Nếu chạy X-Orchestra trong WSL, các executable và phiên đăng nhập cũng phải có trong WSL. Đăng nhập ứng dụng ở Windows không tự chứng minh CLI trong WSL đã đăng nhập.

Tại repo muốn làm việc:

```bash
cd /duong-dan/du-an-cua-ban
xorchestra init
```

Lệnh tạo `xorchestra.json`, không ghi đè file đã có. Mặc định có `planner` dùng Claude, `implementer` dùng Codex và `reviewer` dùng Claude. Bạn được đổi provider, model và vai trò; không có xếp hạng model được hard-code.

Cấu hình là **lệnh cục bộ được tin cậy**. Chỉnh `checks` thành các lệnh kiểm tra có thật của dự án, ví dụ:

```json
"checks": {
  "unit": ["npm", "test", "--", "--run"],
  "build": ["npm", "run", "build"]
}
```

Đây là ví dụ cho dự án có các npm script tương ứng; X-Orchestra không tự cài dependency. Với Python có thể dùng `python3 -m unittest discover -s tests`. Test/build có thể thực thi mã của repo nên chỉ chạy cấu hình và dự án bạn tin cậy.

Commit cấu hình nếu nó nằm trong repo mục tiêu, hoặc giữ nó bên ngoài và truyền `--config /path/to/xorchestra.json`. Checkout mục tiêu phải sạch và có commit ban đầu.

```bash
git add xorchestra.json
git commit -m "Configure X-Orchestra team"
xorchestra doctor
```

`doctor` kiểm tra executable và các cờ cần thiết. Nó không gọi model, không đọc credential và không chứng minh quota/đăng nhập còn hiệu lực.

### Bước 2: giao mục tiêu

```bash
xorchestra mission \
  "Thêm chức năng tìm kiếm sản phẩm. Chia phần backend và giao diện thành task riêng; review và chạy các checks đã cấu hình." \
  --repo . --config xorchestra.json
```

`mission` nghĩa là **lập kế hoạch và thực thi ngay trong các worktree riêng**. Khi muốn đọc hoặc chỉnh kế hoạch trước:

```bash
xorchestra plan "Mục tiêu của bạn" --repo . --out ../my-plan.json
xorchestra validate ../my-plan.json
xorchestra run ../my-plan.json --repo .
```

Lưu plan ngoài repo mục tiêu để checkout vẫn sạch. Nếu lưu trong repo, commit nó trước `run`.

### Bước 3: xem và tiếp tục công việc

```bash
xorchestra runs
xorchestra status /duong-dan/run
xorchestra report /duong-dan/run
xorchestra status /duong-dan/run --json
xorchestra resume /duong-dan/run
xorchestra resume /duong-dan/run --retry-failed
```

Task đã thành công được giữ nguyên. `resume` tiếp tục việc đang chờ/bị ngắt; `--retry-failed` cho phép một đợt attempt hữu hạn mới với task thất bại. Nếu còn tiến trình cũ được phát hiện đang sống, hệ thống từ chối chạy trùng. `Ctrl+C` yêu cầu hủy worker và giữ bằng chứng để tiếp tục.

Sau khi hoàn tất, nhánh `xorchestra/<run-id>` và worktree tích hợp chứa code kết quả. Mở worktree này để xem diff và chạy kiểm tra bổ sung. X-Orchestra không tự merge vào nhánh hiện tại, push hay deploy.

## 4. Các provider

| `provider` | Executable | Trạng thái trong 0.1 |
| --- | --- | --- |
| `claude` | `claude` | Adapter headless JSON; safe mode; công cụ đọc/ghi theo task; shell không được bật trong preset |
| `codex` | `codex` | Adapter `exec` JSONL; approval `never`; sandbox đọc hoặc workspace-write |
| `antigravity` | `agy` | Adapter stream JSON; thử nghiệm; plan mode là chỉ dẫn, không phải sandbox |
| `gemini` | `gemini` | Adapter JSON cho tài khoản enterprise/API còn được hỗ trợ |
| `command` | Theo mảng `command` | CLI riêng qua argv/stdin/stdout; không parse envelope AI và không áp policy quyền của provider |

Google công bố chuyển quyền sử dụng Gemini CLI cá nhân/free/AI Pro/Ultra sang Antigravity CLI từ **18/06/2026**; Gemini CLI vẫn phục vụ các hình thức enterprise/API được nêu trong [thông báo chính thức](https://developers.googleblog.com/an-important-update-transitioning-gemini-cli-to-antigravity-cli/). Cấu hình và hướng dẫn phân biệt hai trường hợp này.

Không bắt buộc dùng nhiều hãng: bạn có thể khai báo nhiều agent cùng `provider`, đặt `model` khác nhau hoặc giữ model mặc định của CLI. Có thể đổi agent điều phối bằng trường `manager`. [examples/team.json](examples/team.json) minh họa đội có ba loại CLI; [examples/codex-only.json](examples/codex-only.json) dùng một CLI với nhiều vai trò.

Adapter thật được kiểm thử bằng executable/envelope giả lập và đối chiếu tài liệu. **Chưa chứng nhận chạy đầu-cuối trên tài khoản/model thật của mọi provider.** CLI thay đổi nhanh; cờ không còn hỗ trợ sẽ báo lỗi, không tự bỏ cờ kiểm soát quyền.

## 5. Hợp đồng nhiệm vụ

```json
{
  "version": 1,
  "goal": "Thêm tìm kiếm và kiểm tra kết quả",
  "tasks": [
    {
      "id": "backend",
      "title": "Triển khai phần tìm kiếm",
      "agent": "implementer",
      "prompt": "Thực hiện phần tìm kiếm trong module API, báo cáo các thay đổi và giới hạn.",
      "depends_on": [],
      "access": "write",
      "paths": ["src/api/"],
      "checks": [],
      "max_attempts": 1
    },
    {
      "id": "review",
      "title": "Review thay đổi",
      "agent": "reviewer",
      "prompt": "Đọc code sau thay đổi; tìm lỗi và báo cáo bằng chứng, không sửa file.",
      "depends_on": ["backend"],
      "access": "read",
      "paths": [],
      "checks": [],
      "max_attempts": 1
    }
  ]
}
```

`paths` là tên file chính xác hoặc prefix thư mục kết thúc bằng `/`; không dùng glob, đường dẫn tuyệt đối hay `..`. `.` nghĩa là toàn bộ repo và chỉ nên dùng khi đã cân nhắc phạm vi. Hai task ghi độc lập không được có phạm vi chồng lấn. Thêm dependency hoặc thu hẹp phạm vi để sửa kế hoạch.

`checks` chỉ được chọn tên đã có trong cấu hình. Manager không được thêm shell command hoặc executable vào plan. Một task review cần phụ thuộc **tất cả phần triển khai liên quan** để checks của nó kiểm tra code đã kết hợp. Danh sách checks rỗng nghĩa là **không có check cấu hình nào được chạy**, không phải tất cả kiểm thử đã đạt.

## 6. Những gì bản này có

| Khả năng | 0.1 |
| --- | --- |
| Manager CLI tự tạo task JSON | Có; output sai hợp đồng bị từ chối trước khi chạy worker |
| Nhiều CLI/model theo agent | Có; executable giữ xác thực riêng |
| DAG, giới hạn song song toàn cục và từng agent | Có |
| Worktree riêng từng attempt | Có; không reset checkout gốc |
| Truyền code dependency, không chỉ tóm tắt | Có; patch của từng tổ tiên áp đúng một lần theo topo |
| SQLite, logs, process journal, status/report | Có |
| Timeout, giới hạn output, Ctrl+C, retry/resume hữu hạn | Có; không bảo đảm exactly-once cho tác động ngoài Git |
| Checks argv từ cấu hình; phát hiện ghi ngoài scope | Có; kiểm tra Git-visible changes sau thực thi |
| Nhánh tích hợp và báo cáo Markdown/JSON | Có |
| Tự sửa lại theo phán quyết reviewer | Chưa; review là task tường minh, chưa có vòng replan tự động |
| Live peer chat, MCP server, web dashboard, remote workers | Roadmap |
| Budget tiền/token thống nhất, sandbox container bắt buộc | Roadmap |
| Connector trực tiếp AI-Launch / X-Working / X-Templates | Roadmap; CLI/JSON hiện có là điểm tích hợp |

## 7. Lưu trữ, chi phí và giới hạn

Mặc định run ở `~/.local/state/xorchestra`, hoặc `$XDG_STATE_HOME/xorchestra`. Đặt `XORCHESTRA_STATE_DIR` hoặc `--state-dir` khi muốn đổi. State phải nằm **ngoài repo mục tiêu**; worktree và artifacts được giữ lại để debug. Xem [OPERATIONS.md](docs/OPERATIONS.md) trước khi dọn.

Không gọi API model trực tiếp, không thu thập API key và không có telemetry của X-Orchestra. CLI con vẫn áp dụng chính sách dữ liệu, hạn mức và chi phí của nhà cung cấp. Đăng nhập sẵn không có nghĩa là dùng miễn phí hoặc không giới hạn. State/log có thể chứa nội dung dự án.

Git worktree tách thư mục làm việc, **không phải sandbox hệ điều hành**. CLI chạy với quyền của tài khoản hiện tại; Git config/objects, credential, mạng và các tiến trình có thể còn là tài nguyên dùng chung. Policy provider và kiểm tra patch không thay thế container/VM cho code không tin cậy. Không có lời hứa chống prompt injection tuyệt đối.

Các task trong một run được giới hạn theo `max_parallel`, mặc định 3. Đây không phải quota toàn máy hoặc toàn tài khoản: hai run và các agent alias cùng nhà cung cấp có thể cộng tải. Tăng worker chỉ có ích khi có đủ việc độc lập, RAM, quota và khả năng kiểm tra/tích hợp. Xem nghiên cứu để chọn cách vận hành phù hợp.

## 8. Phát triển và kiểm chứng

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
PYTHONPATH=src python3 -m xorchestra demo
```

Suite kiểm tra DAG không hợp lệ, input injection qua plan, provider envelopes, streaming log, timeout/process tree, resume, concurrency, dependency materialization, patch tamper, conflict và bảo toàn checkout gốc. [GitHub Actions](https://github.com/www-donghanhcungban-org/X-Orchestra/actions) chạy kiểm thử và demo trên Python 3.11–3.13/Linux; kết quả workflow là bằng chứng riêng, không suy ra từ cấu hình workflow.

Đọc [CONTRIBUTING.md](CONTRIBUTING.md) trước khi bổ sung provider. Các thay đổi adapter cần mẫu output thật đã loại bỏ thông tin nhạy cảm và test regression cho từng giao thức.

## 9. Vì sao xây thêm khi đã có công cụ tương tự?

[AWS CAO](https://github.com/awslabs/cli-agent-orchestrator), [Orchestrator.inc](https://github.com/OrchestratorInc/agent-orchestrator) và [Gas Town](https://github.com/gastownhall/gastown) đã có mô hình supervisor nhiều CLI. X-Orchestra là một lõi nhỏ, viết độc lập để dễ kiểm tra và tích hợp theo nhu cầu; không được xem là trưởng thành hơn các sản phẩm đó. Báo cáo [RESEARCH.md](docs/RESEARCH.md) đối chiếu 10 công cụ, phân biệt CLI supervisor với framework nhiều model, và giải thích các quyết định kiến trúc.

## License

MIT. Học ý tưởng kiến trúc từ tài liệu công khai; không sao chép mã upstream vào dự án.
