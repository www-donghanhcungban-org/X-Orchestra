# Vận hành X-Orchestra 0.1

## Cài đặt và môi trường

Môi trường ưu tiên: Ubuntu/Linux hoặc Ubuntu trong WSL; Python 3.11+ và Git. Nếu có nhiều môi trường Windows/WSL, dùng cùng một môi trường cho X-Orchestra, Git và các CLI. Bản này chưa có `.exe` hay desktop UI. AI-Launch có thể mở một terminal WSL với lệnh `xorchestra mission ...`; connector riêng vẫn là roadmap.

Venv của coordinator không tự được cài vào worktree dự án. Với project Python có test cần dependency, dùng executable tuyệt đối của venv dự án trong `checks`. Với JavaScript, đảm bảo cách cài dependency trong worktree đã được cấu hình phù hợp; X-Orchestra không tự chạy `npm install` từ plan. Mọi check chạy trong cwd của task nhận code phụ thuộc.

## Lệnh và exit code

| Lệnh | Tác dụng |
| --- | --- |
| `init --out FILE` | Tạo config mới, từ chối ghi đè |
| `doctor --config FILE [--json]` | Kiểm tra CLI/help/version; không đăng nhập hoặc gọi model |
| `plan GOAL --repo REPO --out FILE` | Gọi manager trong checkout chỉ dành cho lập kế hoạch |
| `validate PLAN --config FILE` | Kiểm tra kế hoạch, dependency, scopes và capability names |
| `run PLAN --repo REPO` | Chạy một plan đã có |
| `mission GOAL --repo REPO` | Lập kế hoạch rồi thực thi |
| `runs` | Liệt kê 20 run gần nhất trong state directory |
| `status RUN --json` | Đọc trạng thái máy xử lý được |
| `report RUN` | Đọc báo cáo khi run đã kết thúc |
| `resume RUN` | Tiếp tục pending/interrupted, không chạy lại succeeded |
| `resume RUN --retry-failed` | Cấp một đợt attempt hữu hạn mới cho failed |
| `demo` | Luồng xác định không có AI thật |

Exit `0`: thao tác thành công hoặc run completed. Exit `1`: run còn task failed/blocked, hoặc doctor phát hiện interface chưa sẵn sàng. Exit `2`: input/config/runtime-level error. Exit `130`: người dùng Ctrl+C. `completed` đánh giá công việc/check/integration; lỗi summary được ghi riêng và hiển thị trong CLI/report.

`--no-summary` trên run/mission/resume/demo bỏ lượt gọi manager tổng hợp cuối. `--state-dir` chọn thư mục chứa state mới; `XORCHESTRA_STATE_DIR` là lựa chọn mặc định toàn môi trường. Không đặt state trong repo đang chạy.

## Dữ liệu một run

Mỗi run gồm `state.sqlite3`, `plan.json`, `config.json`, `runner.lock`, `tasks/<id>/attempt-N/`, `worktrees/`, nhánh/worktree `integration` khi có patch, và `report.md`/`report.json`/`events.json` khi kết thúc. Mỗi attempt giữ prompt, stdout/stderr, process journal, kết quả hoặc lỗi, checks và patch riêng.

SQLite task state là nguồn phục hồi. Events dùng để quan sát thứ tự; không phải transaction ledger hoàn hảo cho tác động ngoài hệ thống. Không sửa database hoặc patch thủ công rồi tiếp tục run. Config được snapshot khi khởi tạo; sửa config ngoài repo không âm thầm thay đổi quyền của run đang dở.

## Dependency và review đúng cách

Nếu C phụ thuộc A và B, C được tạo từ base commit và nhận patch riêng của mọi tổ tiên đúng một lần, theo thứ tự topo. Patch của C chỉ chứa delta của C so với baseline đã có A/B. Conflict làm task/integration thất bại và giữ worktree để kiểm tra.

Để kiểm tra **kết quả kết hợp**, tạo một task review phụ thuộc toàn bộ các task triển khai liên quan, rồi gắn các check có thật cho task đó. Chạy unit test riêng trong nhánh A không chứng minh tổ hợp A+B đúng. Bản 0.1 không tự đoán command kiểm thử, không phân tích câu trả lời tự nhiên thành phán quyết pass/fail và không tự tạo vòng sửa theo review.

## Tiếp tục sau lỗi

1. Đọc `status` và report/log của task thất bại.
2. Sửa nguyên nhân thuộc môi trường, chẳng hạn CLI chưa đăng nhập, quota hoặc executable/check thiếu. Config snapshot của run không tự cập nhật; nếu cần đổi agent/check hoặc plan, tạo run mới.
3. Dùng `resume RUN` cho việc bị ngắt; thêm `--retry-failed` khi muốn thử lại việc thất bại.
4. Hệ thống giữ task đã succeeded và xác minh hash patch trước khi dùng lại. Nếu process journal `running` hoặc `unknown` còn tiến trình/nhóm sống, runtime từ chối chạy trùng. Không tự gửi tín hiệu hủy tới PID thu hồi từ journal vì PID có thể được tái sử dụng.

Mỗi đợt retry bị giới hạn bởi `max_attempts` trong plan, từ 1 đến 5. Không có retry vô hạn, backoff thông minh, đổi provider tự động hoặc budget tiền/token toàn cục. Một failure do quota thường cần xử lý nguyên nhân trước khi retry. Resume không tự biết tác động lên dịch vụ ngoài đã xảy ra hay chưa.

## Xem và áp dụng kết quả

CLI in `Branch`, `Review` và `Report`. Mở đường dẫn `Review` để xem source cuối và chạy kiểm tra. Từ checkout gốc có thể xem `git diff <base-commit> <integration-branch>`; chỉ merge khi đã review. Không cần checkout integration branch vào thư mục gốc vì nhánh đó đang được gắn với worktree riêng.

Không có auto-push, auto-PR hoặc auto-deploy trong 0.1. Người dùng chọn quy trình Git tiếp theo phù hợp với repo của mình.

## Dọn dữ liệu

0.1 chưa tự dọn artifact. Run state có thể lớn vì nhiều worktree, log và patch. Chỉ dọn khi không còn coordinator/worker, đã lưu kết quả cần giữ và đã quyết định không resume run đó.

Dùng `git worktree list` ở repo gốc để xác định worktree của run. Dùng lệnh Git thông thường để remove từng worktree đã sạch; worktree còn thay đổi/conflict cần review trước. Sau khi các worktree đã tháo khỏi Git và kết quả quan trọng đã được giữ, có thể xóa thư mục state của run. Đừng xóa hàng loạt thư mục state trước khi hiểu những worktree/nhánh nào vẫn đang tham chiếu.

## Quy mô và chi phí

Khởi đầu với 2–3 worker đồng thời và đo RAM, thời gian, lỗi quota, tỷ lệ test đạt và thời gian review. Số CPU cao không tự tạo thêm task độc lập hoặc quota model. `max_parallel` giới hạn một run; `agents.<name>.max_parallel` giới hạn một agent alias trong run, không cộng gộp mọi alias cùng provider.

Đo hiệu quả bằng cùng một nhiệm vụ và cùng tiêu chí kiểm tra giữa 1 worker và nhiều worker. Không suy ra tiết kiệm tiền từ số task chạy song song: context, review, retry và manager đều có thể tăng lượng token.
