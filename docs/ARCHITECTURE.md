# Kiến trúc X-Orchestra 0.1

**Ngày thiết kế: 01/12/2026.** Phạm vi thực thi: [README.md](../README.md). Cơ sở lựa chọn và nguồn nghiên cứu: [RESEARCH.md](RESEARCH.md). Giao thức từng CLI: [PROVIDERS.md](PROVIDERS.md).

## 1. Mục tiêu và ranh giới

X-Orchestra điều phối các **CLI đã cài và đăng nhập trên máy**. Một manager có thể dùng AI để chuyển mục tiêu thành kế hoạch; runtime kiểm tra kế hoạch và chạy các worker theo dependency. Worker có thể dùng những CLI hoặc model khác nhau, hoặc nhiều profile của cùng một CLI.

Lõi dùng Python 3.11+ và thư viện chuẩn. X-Orchestra không tự gọi HTTP API của nhà cung cấp model và không quản lý kho API key. CLI con vẫn có cơ chế xác thực, công cụ, cấu hình và giới hạn riêng. Việc hệ điều phối không cần API key riêng không đồng nghĩa các CLI con miễn phí hoặc không cần tài khoản.

Thiết kế phục vụ một người vận hành trên một máy với một Git repository cho mỗi run. Một run giữ được lịch sử và artifact đủ để kiểm tra sau khi hoàn tất hoặc lỗi. Đây chưa phải distributed scheduler, hệ phân quyền nhiều tenant hay sandbox bảo mật.

## 2. Luồng chính

```mermaid
flowchart TD
    G["Mục tiêu và cấu hình"] --> M["Manager CLI"]
    M --> P["Plan JSON"]
    P --> V["Kiểm tra hợp đồng"]
    V --> S["Scheduler DAG"]
    S --> W["Worktree và patch dependency"]
    W --> A["Worker CLI"]
    A --> C["Checks và capture patch"]
    C --> D["State và artifacts"]
    D --> S
    D --> R["Báo cáo"]
    D --> I["Nhánh tích hợp riêng"]
```

Chu trình từ state về scheduler là tiến triển qua tập task đã định nghĩa. Nó không có nghĩa runtime tự tạo thêm task hay tự mở một vòng sửa lỗi không giới hạn.

Người dùng có thể xem kế hoạch trước khi chạy. Lệnh `mission` biểu thị yêu cầu lập kế hoạch rồi thực thi. Các lệnh và flags chính xác được mô tả trong README; kiến trúc không tạo một luồng xác nhận riêng ngoài hành vi của CLI.

## 3. Ranh giới module

| Module | Trách nhiệm | Điều không nên làm |
|---|---|---|
| `models.py` | Hợp đồng `AgentSpec`, `TaskSpec`, `Config`, `Plan`; validation nghiêm ngặt | Thực thi command lấy từ output model |
| `config.py` | Đọc cấu hình agent, manager, concurrency và check tin cậy | Tự đổi provider/model theo phỏng đoán |
| `providers.py` | Dựng argv, chạy CLI, đọc envelope, timeout/output cap, log, hủy process | Gộp mọi CLI thành một parser giả định chung; tự bật YOLO |
| `workspace.py` | Kiểm tra Git repo, worktree, dependency baseline, capture patch, integration | Reset worktree đang tồn tại hoặc checkout nhánh người dùng |
| `store.py` | SQLite, events và trạng thái run/task/attempt | Coi dữ liệu đã ghi là bằng chứng mọi tác động bên ngoài đã hoàn tất |
| `engine.py` | Gọi manager, lập lịch DAG, chạy check, truyền artifact, giới hạn đồng thời | Để LLM quyết định logic dependency hoặc sửa argv cấu hình |
| `cli.py` | Giao diện lệnh, output cho người vận hành | Che failed/blocked task bằng một thông báo thành công chung |
| `demo_agent.py` | Worker xác định để kiểm chứng orchestration offline | Giả vờ là model thật hoặc chứng minh chất lượng coding của AI |

## 4. Hợp đồng dữ liệu

### AgentSpec

Agent là một profile có tên, không chỉ tên một model.

| Trường | Ý nghĩa |
|---|---|
| `name` | Tên profile để task tham chiếu |
| `provider` | Adapter CLI cần sử dụng |
| `model` | Model được CLI hỗ trợ; có thể không chỉ định |
| `command` | Argv đã cấu hình cho adapter `command` |
| `max_parallel` | Trần số tiến trình đồng thời của profile |
| `timeout` | Thời hạn một lần gọi |
| `description` | Mô tả vai trò/capability để manager chọn đúng profile |

Manager cũng là một `AgentSpec`. Vai trò manager và worker không bắt buộc dùng hai hãng khác nhau. Profile theo vai trò giúp thay model mà không đổi logic của scheduler.

### TaskSpec

| Trường | Ý nghĩa và quy tắc |
|---|---|
| `id` | ID ổn định, khớp `[a-z][a-z0-9_-]{0,47}` |
| `title` | Tên công việc để theo dõi |
| `prompt` | Nhiệm vụ cụ thể, đầu ra mong muốn |
| `agent` | Tên agent đã có trong config |
| `depends_on` | Danh sách ID phải thành công trước khi task chạy |
| `access` | `read` hoặc `write`; task ghi phải khai báo `paths` |
| `paths` | Scope file literal: file cụ thể, thư mục kết thúc `/`, hoặc `.` |
| `checks` | Tên check đã cấu hình, không phải lệnh shell |
| `max_attempts` | Ngân sách attempt hữu hạn cho lượt thực thi; mặc định 1, tối đa 5. Tiếp tục task bị ngắt hoặc chủ động retry task lỗi cấp một ngân sách mới có cùng trần; lịch sử attempt vẫn cộng dồn |

Path không phải glob. Ví dụ `src/auth/` là prefix thư mục; `src/auth.py` là một file cụ thể; `src/*.py` không phải cú pháp scope hợp lệ. Scope rộng `.` cho phép nhiều thay đổi hơn và giảm giá trị của kiểm tra phạm vi; nên khai báo file/thư mục cụ thể khi nhiệm vụ đủ rõ.

`Plan` có `version`, `goal` và `tasks`. `Config` chứa agents, tên manager, giới hạn đồng thời toàn cục, giới hạn output và bảng checks. Các command check là tuple argv tin cậy.

### Kế hoạch từ AI là dữ liệu chưa tin cậy

Validation phải hoàn tất trước khi chạy worker: ID trùng, dependency không tồn tại, self-dependency, cycle, agent/check chưa đăng ký hoặc đường dẫn không hợp lệ đều là lỗi. JSON parse thành công không đủ để chấp nhận kế hoạch.

Một review task hợp lệ cần dependency tới các task nó review. Một task không khai báo dependency sẽ không được scheduler tự thêm quan hệ dựa trên tiêu đề hoặc ý nghĩa prompt. Manager và người vận hành phải biểu diễn đúng quan hệ đó trong plan.

## 5. Scheduler và concurrency

Một task chỉ sẵn sàng khi trạng thái của **tất cả dependency trực tiếp** là `succeeded`. Scheduler đồng thời phải giữ hai giới hạn: tổng số worker đang chạy và số worker đang dùng mỗi agent profile.

| Trạng thái task | Diễn giải |
|---|---|
| `pending` | Chưa chạy, đang chờ dependency hoặc slot |
| `running` | Đã bắt đầu một attempt |
| `succeeded` | Attempt đã hoàn thành các bước kỹ thuật yêu cầu |
| `failed` | Task không hoàn thành trong chính sách attempt hiện tại |
| `blocked` | Không thể tiếp tục vì dependency không thành công |
| `interrupted` | Coordinator bị ngắt trong khi attempt đang chạy; cần kiểm tra lifecycle trước khi tiếp tục |

Một task lỗi không được làm các task phụ thuộc coi như đã nhận được kết quả. Các nhánh độc lập có thể vẫn hoàn thành trong giới hạn scheduler. Khi không còn tiến triển hợp lệ, run kết thúc với trạng thái thể hiện phần việc chưa hoàn tất.

Attempt mới cần workspace mới; không âm thầm reset một workspace thất bại để tái sử dụng. Mỗi attempt giữ bằng chứng riêng. Trong một lượt chạy, scheduler có thể retry task thất bại đến trần `max_attempts`. Sau khi ngân sách đó đã hết, chạy lại task `failed` cần `resume --retry-failed`; `resume` đơn thuần không tự cấp thêm lượt thử cho task đã thất bại. Retry là cơ chế hữu hạn cho task đã có, không phải manager tự phân rã lại cả dự án.

Review bằng AI trong 0.1 là task bình thường trong DAG. Nếu muốn “implement → review → sửa → kiểm tra”, phải định nghĩa workflow và điều kiện hoàn thành phù hợp; phiên bản này không tự đọc câu nhận xét rồi tạo một vòng repair động.

## 6. Dependency và Git worktree

### Baseline ban đầu

Run bắt đầu từ một repository có commit HEAD và working tree sạch, bao gồm tracked/untracked state theo kiểm tra của workspace manager. Repo chưa có commit hoặc đang có thay đổi phải được xử lý rõ ràng trước khi chạy. Mục tiêu là tránh việc người dùng tưởng runtime đã đưa thay đổi chưa commit vào mọi worker.

Mỗi task attempt có detached worktree riêng trong run directory. Các lệnh Git của lớp workspace tắt hooks và dùng identity commit xác định. Nhánh đang checkout của người dùng không bị chuyển.

### Materialize dependency trước khi gọi worker

```mermaid
flowchart TD
    A["A: tạo interface"] --> B["B: backend"]
    A --> C["C: frontend"]
    B --> D["D: kiểm tra tích hợp"]
    C --> D
```

Với graph trên:

1. A chạy từ base commit; xuất patch riêng của A.
2. B và C xuất phát từ base commit, áp patch A rồi chốt dependency baseline.
3. B xuất patch chỉ gồm thay đổi của B; C làm tương tự.
4. D xuất phát từ base commit, áp **A, B, C mỗi patch một lần** theo thứ tự topo; D nhận cả source code lẫn kết quả text của dependencies.

Workspace manager dùng `git apply --index --3way` để áp các patch. Conflict là lỗi cần được báo và giữ evidence; runtime không giải quyết bằng cách ghi đè im lặng.

Dependency baseline phải tách khỏi patch của worker. Nếu xuất cả A trong patch B rồi xuất cả A trong patch C, D có thể bị áp A lặp. Hợp đồng `Snapshot.patch` luôn là patch riêng của task so với `Workspace.baseline`.

### Capture và phạm vi ghi

Capture xem cả thay đổi tracked và untracked; kiểm tra scope path; từ chối thay đổi ở task read; kiểm tra file credentials và symlink thoát phạm vi; sau đó tạo snapshot/patch riêng. Việc worker tự tạo commit không được phép làm mất thay đổi khỏi phép so sánh: baseline cố định mới là mốc diff.

Đây là **kiểm tra kết quả xuất ra**. Nó không ngăn tuyệt đối một worker có shell truy cập filesystem khác trong khi chạy. Những thay đổi hoặc tác động bên ngoài worktree không thể được coi là đã rollback chỉ vì capture thất bại.

### Tích hợp

Integration tạo worktree và branch riêng từ base commit, áp patch thành công theo thứ tự topo và commit. Nó không checkout/merge nhánh hiện tại. Nếu đích có trạng thái không chắc chắn hoặc conflict, runtime dừng và giữ evidence thay vì thay thế dữ liệu đang có.

Runtime không tự chạy một bộ test tổng quát sau khi tạo branch tích hợp. Để kiểm tra tổ hợp thay đổi, plan phải có một task downstream với `depends_on` bao phủ mọi task ghi liên quan, trực tiếp hoặc qua dependency bắc cầu, và khai báo các `checks` phù hợp. Worktree của task đó mới chứa tổ hợp code cần kiểm tra. Các test chỉ chạy riêng ở từng nhánh không chứng minh không có lỗi tương tác giữa các nhánh.

## 7. Process adapter

`run_agent` nhận agent, prompt, cwd/worktree, access, đường dẫn log và output cap; trả `ProcessResult` hoặc `ProviderError`. Mỗi adapter chịu trách nhiệm biến output riêng của provider thành kết quả text và metadata có nghĩa.

Yêu cầu chung:

- Chạy executable bằng argv; không nội suy prompt thành shell command.
- Gửi input theo giao thức CLI được hỗ trợ; adapter `command` gửi prompt thô qua stdin.
- Ghi stdout/stderr tăng dần và giữ giới hạn cho từng log.
- Báo lỗi rõ với missing executable, timeout, quá output, exit khác 0 hoặc envelope thất bại/sai định dạng.
- Yêu cầu kết thúc process group khi task bị hủy, hết timeout hoặc vượt output cap; ghi process journal để kiểm tra trước khi thử lại. Process đã tự tách khỏi group hoặc tác vụ ở dịch vụ bên ngoài không thuộc bảo đảm này.
- Không tự thêm cờ bỏ toàn bộ permission hoặc YOLO.

`doctor` kiểm tra executable, version/capability theo adapter. Nó không đăng nhập và không phải lời xác nhận một tài khoản còn quota hay một lượt AI thực đã chạy thành công.

Chế độ access chỉ có thể được thực thi mạnh đến mức CLI/provider cho phép. Với generic `command`, command cấu hình là mã tin cậy do người vận hành chọn; runtime không thể suy ra quyền shell của chương trình đó. Chi tiết tương thích, chế độ thử nghiệm và hạn chế nền tảng nằm trong [PROVIDERS.md](PROVIDERS.md).

## 8. Check, review và ý nghĩa của thành công

Check được định nghĩa trong config bằng argv và được task gọi bằng tên. Plan AI không được tự biến một chuỗi tùy ý thành command. Tuy nhiên, một check như Python/npm/build vẫn thực thi code trong repository; tên check có trong config không biến code dự án thành an toàn đối với mọi máy.

Báo cáo phân biệt:

| Mức bằng chứng | Điều chứng minh | Điều không chứng minh |
|---|---|---|
| Process hoàn tất | CLI trả kết quả hợp lệ theo adapter | Chức năng người dùng đúng |
| Capture thành công | Thay đổi xuất ra phù hợp các kiểm tra workspace | Không có tác động bên ngoài workspace |
| Check thành công | Các command cấu hình đã chạy và đạt exit condition | Mọi yêu cầu sản phẩm được bao phủ |
| AI review | Một model đã đọc và đưa đánh giá | Đánh giá chắc chắn đúng |
| Human acceptance | Người dùng chấp nhận kết quả theo nhu cầu | Không còn bất kỳ lỗi tiềm ẩn nào |

`succeeded` là trạng thái kỹ thuật trong hợp đồng runtime, không thay thế human acceptance. Không được viết báo cáo “đã test trên Claude/Codex thật” nếu lần kiểm tra chỉ dùng fake process.

Các check chạy trong worktree của chính task sau khi worker trả kết quả và trước bước capture. Chỉ một task có đủ dependency mới kiểm tra được tổ hợp patch tương ứng. Review bằng model, bản tổng hợp cuối run và việc tạo branch tích hợp không tự kích hoạt thêm build/test. Người dùng cần đưa bước kiểm tra cuối mong muốn vào DAG.

## 9. Persistence và resume

Mỗi run có SQLite state, kế hoạch, events, attempt history và artifact trên đĩa. Run lock ngăn hai scheduler đồng thời thao tác cùng run. Trạng thái cần được ghi ở các ranh giới có ý nghĩa: trước khi thực thi, sau kết quả worker/check, sau capture và khi task kết thúc.

Hành vi tiếp tục được định nghĩa rõ theo trạng thái:

| Trạng thái trước `resume` | Hành vi |
|---|---|
| `succeeded` | Giữ nguyên; xác minh patch đã lưu trước khi dùng tiếp, không gọi lại worker |
| `pending` | Tiếp tục khi dependency và slot cho phép |
| `running` hoặc `interrupted` | Kiểm tra process journal; chỉ khi không còn process/group đã ghi nhận đang sống mới phục hồi về `pending` và cấp tối đa `max_attempts` lượt mới |
| `failed` | Giữ thất bại nếu thiếu `--retry-failed`; có flag này mới cấp thêm tối đa `max_attempts` lượt |
| `blocked` | Đánh giá lại dependency; vẫn blocked nếu task bắt buộc chưa thành công |
| Run đã `completed` | Trả trạng thái hiện có; không khởi động lại task |

Trước khi tiếp tục và trước mỗi attempt mới, engine đọc process journal của các attempt trước, kể cả journal của check. Trạng thái journal `running` hoặc `unknown` yêu cầu kiểm tra liveness. Trên POSIX, runtime kiểm tra process group được tạo cho CLI, vì process cha đã thoát vẫn có thể để lại process con cùng group. Nếu group/process còn sống hoặc việc kiểm tra bị từ chối quyền, runtime từ chối retry và giữ bằng chứng để người vận hành kiểm tra. Guard này cũng áp dụng với retry tự động trong cùng lượt chạy; nó đóng ngân sách retry hiện tại thay vì lặp lại việc từ chối liên tục.

Runtime không tự gửi tín hiệu hủy tới một PID chỉ vì đã đọc thấy nó trong journal cũ: hệ điều hành có thể đã dùng lại PID đó. Journal lỗi hoặc không thể kiểm tra không được coi là bằng chứng process đã kết thúc. Đây là kiểm tra các process đã ghi nhận, không phải phát hiện mọi daemon tự tách, remote job hoặc tác động bên ngoài.

Các lần tiếp tục giữ lịch sử attempt cộng dồn. Ngân sách hữu hạn áp dụng cho từng lượt được yêu cầu, không phải trần tuyệt đối cho toàn bộ thời gian tồn tại của run. Dependency không đạt phải tiếp tục được coi là chưa đạt; không dùng output dang dở làm kết quả thành công.

Không tuyên bố exactly-once cho tác động bên ngoài. Ví dụ worker đã gọi một dịch vụ bên ngoài rồi process bị ngắt trước khi runtime ghi thành công: chạy lại có thể lặp tác động đó. Worktree và SQLite giải quyết trạng thái cục bộ, không tự cung cấp transaction xuyên hệ thống.

Không tự dọn workspace sau run. Giữ lại log, patch và worktree giúp điều tra lỗi. Khi có cleanup ở phiên bản sau, cần nhận diện đúng tài nguyên của run, trạng thái chưa tích hợp và điều kiện xóa.

## 10. Ranh giới tin cậy

| Thành phần | Mức tin cậy thiết kế | Kiểm soát |
|---|---|---|
| Config và argv checks | Người vận hành tin cậy | Model chỉ được tham chiếu tên đã đăng ký |
| Plan do manager sinh | Chưa tin cậy | Schema, ID, dependency, cycle, path và reference validation |
| Prompt/kết quả worker | Nội dung có thể sai hoặc chứa chỉ dẫn không phù hợp | Không đưa trực tiếp thành executable; gắn với task/attempt |
| Source repository và scripts | Code sẽ được CLI/check sử dụng | Chọn repo tin cậy; workspace isolation không phải OS sandbox |
| Native CLI | Chạy với quyền/quy tắc riêng | Adapter không tự bypass; công bố hạn chế provider |
| Logs và artifacts | Có thể chứa code hoặc nội dung riêng tư | Giữ trong run local; không giả định đã redaction toàn bộ |

X-Orchestra không sao chép credential stores để tạo tài khoản AI mới. Các adapter dùng môi trường thực thi theo CLI, vì vậy không được tự nhận rằng secret trong environment không bao giờ tới process con. Chặn file nhạy cảm khi capture nhằm tránh xuất chúng vào patch; đó không phải cơ chế ngăn đọc hoặc ngăn truyền dữ liệu.

## 11. Quyết định phạm vi và đánh đổi

| Quyết định | Lợi ích | Chi phí/giới hạn |
|---|---|---|
| Python chuẩn, không runtime dependency bên ngoài | Dễ cài, đọc và kiểm chứng lõi | Tự viết validation, process và persistence nhỏ |
| CLI subprocess thay vì gọi provider API trực tiếp | Tận dụng CLI/auth/toolchain người dùng có | Giao thức và flags thay đổi theo phiên bản |
| DAG tĩnh sau planning | Dễ dự đoán, audit và resume | Chưa tự replan hoặc thêm task động |
| Worktree cho từng attempt | Không đè workspace của nhau, giữ evidence | Dùng thêm dung lượng, cần materialize dependency |
| Patch riêng theo task | Truyền code chính xác, tránh lặp dependency chung | Conflict và rename/binary cần test thực tế |
| SQLite cho một run | State bền vững không cần server ngoài | Chưa hướng đến nhiều scheduler phân tán |
| Concurrency có trần | Kiểm soát số tiến trình và quota sử dụng | Không phải autoscaling CPU/RAM |
| Check bằng tên cấu hình | AI không được mở thêm command tùy ý | Người vận hành cần chọn check thực sự có giá trị |

## 12. Phần chưa nằm trong 0.1

Chưa có dashboard, HTTP API, MCP server, mobile controller, hàng đợi cloud, distributed workers, container/VM sandbox, chi phí tổng hợp thống nhất giữa provider, reviewer tự tạo task sửa mới hoặc auto-merge main. Tích hợp trực tiếp Agent Desktop, X-Working và X-Templates cũng chưa hoàn thành.

Thứ tự phát triển hợp lý là: chứng minh tính đúng của scheduler/workspace; chạy smoke test trên từng CLI thực; bổ sung capabilities/version matrix; rồi mới thêm một giao diện quan sát. API/MCP nên gọi lại cùng engine và state store, không tạo scheduler thứ hai với quy tắc khác.

## 13. Bằng chứng cần có trước khi mở rộng

Các kiểm thử có ý nghĩa trực tiếp với thiết kế gồm: dependency cycle và reference sai; giới hạn đồng thời; downstream bị blocked khi upstream lỗi; resume giữ task thành công; process timeout và output cap; worker tự commit; thay đổi ngoài scope; dependency hình thoi; patch conflict; integration không đổi nhánh người dùng.

Những kiểm thử này chứng minh thuộc tính runtime ở mức tương ứng. Chạy CLI thật phải báo riêng provider, phiên bản, môi trường và loại công việc đã thử. Kết quả benchmark về tốc độ/chi phí cần cùng tiêu chí chấp nhận, không chỉ cùng prompt hoặc cùng số worker.
