# Nghiên cứu: một AI điều phối nhiều AI qua CLI

**Ngày đối chiếu nguồn: 01/12/2026.**

## Kết luận và quyết định

Đã có công cụ thực hiện đúng ý tưởng này. **AWS CLI Agent Orchestrator, Orchestrator.inc và Gas Town** đều có cơ chế supervisor hoặc manager giao việc cho nhiều coding agent. X-Orchestra không coi mô hình “một quản lý, nhiều nhân viên AI” là phát minh mới. Mục tiêu của repo là hiện thực một phần lõi nhỏ, dễ đọc, dễ chạy thử và có thể tích hợp với hệ dự án X: CLI đã đăng nhập, kế hoạch có cấu trúc, công việc có phụ thuộc, workspace riêng, lịch sử bền vững và kết quả kiểm tra được.

Nếu cần sử dụng ngay một sản phẩm đầy đủ, nên thử công cụ có sẵn trước. Nếu cần sở hữu một lõi có thể thay đổi, hiểu được từng bước thực thi và kết nối với công cụ nội bộ, xây X-Orchestra là lựa chọn hợp lý. **Bản 0.1 không được xem là trưởng thành hơn các dự án đã có.**

Các kết luận về sản phẩm dưới đây dựa trên README, tài liệu và giấy phép của chính dự án. Chưa thực hiện benchmark, kiểm thử tải hoặc audit mã nguồn toàn diện của các đối thủ. “Tài liệu công bố có tính năng” khác với “đã kiểm chứng tính năng đó trong môi trường của người dùng”. Không dùng số sao GitHub hoặc lời quảng bá để suy ra chất lượng.

## 1. Phân biệt ba bài toán thường bị gộp chung

| Nhóm | Công cụ điều phối cái gì? | Ai thường chia việc? | Ví dụ |
|---|---|---|---|
| Quản lý phiên CLI | Terminal, workspace, nhánh Git, trạng thái agent | Người dùng, hoặc lớp điều phối bổ sung | Claude Squad; phần quản lý phiên của Agent Deck |
| Supervisor cho nhiều CLI | Các tiến trình Claude Code, Codex, Kiro và CLI khác | Một agent quản lý, kết hợp runtime điều phối | AWS CAO, Orchestrator.inc, Gas Town |
| Nhiều model trong một runtime | Agent/subagent hoặc workflow do một framework vận hành | Agent quản lý hoặc graph do lập trình viên định nghĩa | OpenCode, OmO, LangGraph, CrewAI |

Một sản phẩm có thể thuộc nhiều nhóm. Điểm phân biệt hữu ích là **quyền sở hữu runtime**: gọi CLI đang có nghĩa là giữ hệ công cụ, phiên đăng nhập và các giới hạn riêng của CLI đó; xây agent trong framework nghĩa là ứng dụng phải tự thiết kế nhiều phần hơn. Bảng này là phân loại kiến trúc từ các nguồn ở phần sau, không phải xếp hạng năng lực model.

## 2. Đối chiếu các công cụ liên quan trực tiếp

### 2.1 Bảng tổng quan

| Công cụ | Điều tài liệu gốc xác nhận | Bài học cho X-Orchestra | Giấy phép và giới hạn khi lựa chọn |
|---|---|---|---|
| [AWS CLI Agent Orchestrator — CAO](https://github.com/awslabs/cli-agent-orchestrator) | Supervisor giao việc tuần tự/song song; server cục bộ; worker là CLI thật trong terminal riêng, giữ native authentication | Adapter tách biệt, profile vai trò, kết quả có giao thức | Apache-2.0; Python 3.11+ và tmux 3.3+; cần hiểu giới hạn từng provider |
| [Orchestrator.inc](https://github.com/OrchestratorInc/agent-orchestrator) | Main agent chia việc; mỗi worker có branch/worktree; feedback từ CI và review quay về worker sở hữu | Sở hữu nhiệm vụ rõ ràng, workspace riêng, theo dõi đến bước tích hợp | Apache-2.0; phạm vi desktop/mobile lớn hơn lõi CLI nhỏ |
| [Gas Town](https://github.com/gastownhall/gastown) | Mayor điều phối; Beads/hooks lưu trạng thái; Witness giám sát; Refinery xử lý merge queue | Trạng thái ở ngoài context model; tách thực thi, giám sát và tích hợp | MIT; nhiều vai trò và dịch vụ, cần thời gian làm quen |
| [Agent Deck](https://github.com/asheshgoplani/agent-deck) | Quản lý nhiều CLI; conductor bền vững giám sát các phiên; có worktree và tùy chọn sandbox | Hiển thị ai đang chạy/chờ/lỗi; giữ lịch sử cho người vận hành | MIT; dựa vào tmux; Windows qua WSL theo tài liệu |
| [Claude Squad](https://github.com/smtg-ai/claude-squad) | TUI quản lý nhiều agent, tmux và worktree; xem thay đổi trước áp dụng | Cách quản lý phiên và kiểm tra diff đơn giản | AGPL-3.0; phần tài liệu đã đọc không chứng minh một manager tự phân rã mục tiêu |
| [Vibe Kanban](https://github.com/BloopAI/vibe-kanban) | Board công việc, workspace agent, diff comment, preview và PR | Trải nghiệm review quan trọng ngang trải nghiệm tạo code | Apache-2.0; công ty đứng sau đã thông báo đóng cửa, dự án tiếp tục theo cộng đồng |
| [Microsoft Conductor](https://github.com/microsoft/conductor) | Workflow YAML; nhiều provider/SDK; parallel/for-each; routing xác định và validation | Scheduler quyết định bằng dữ liệu; không cần LLM cho mỗi lần chọn node tiếp theo | MIT; không phải bộ bọc tổng quát mọi native CLI |
| [OpenCode](https://github.com/anomalyco/opencode) | Agent profile có model, prompt và permissions; primary agent gọi child session | Vai trò có hợp đồng riêng, context con rõ ràng | MIT; một runtime đa model, không đồng nghĩa chạy các executable Claude Code/Codex độc lập |
| [OmO / Oh My OpenAgent](https://github.com/code-yeongyu/oh-my-openagent) | Bản hiện tại mô tả graph nhiều agent/model, lưu memory và tiến trình; chạy trên senpi/Pi fork | Routing theo loại việc; ghi lại điều đã kiểm chứng | Sustainable Use License có giới hạn sử dụng/phân phối thương mại; không coi là MIT hoặc Apache |
| [Ruflo](https://github.com/ruvnet/ruflo) | Framework phối hợp swarm, workflow, memory và nhiều provider; tích hợp Claude/Codex | Tách orchestration, memory và plugin | MIT; phạm vi rộng, phải đánh giá từng khả năng thay vì dựa vào số lượng agent công bố |

Nguồn trong từng hàng là repository chính thức. Thông tin phiên bản CLI và cách gọi cụ thể được quản lý riêng trong [PROVIDERS.md](PROVIDERS.md); không suy ra command hiện tại từ một ví dụ cũ của dự án thứ ba.

### 2.2 Những thay đổi trạng thái cần biết

Các URL cũ vẫn xuất hiện trong nhiều bài viết: `ComposioHQ/agent-orchestrator` hiện chuyển hướng tới `OrchestratorInc/agent-orchestrator`; `steveyegge/gastown` tới `gastownhall/gastown`; `code-yeongyu/oh-my-opencode` tới `code-yeongyu/oh-my-openagent`. Nên lấy owner và tài liệu từ đích hiện tại khi đánh giá hoặc cài đặt. Xem [Orchestrator.inc](https://github.com/OrchestratorInc/agent-orchestrator), [Gas Town](https://github.com/gastownhall/gastown) và [OmO](https://github.com/code-yeongyu/oh-my-openagent).

Vibe Kanban là ví dụ cho việc tính năng không đủ quyết định lựa chọn dài hạn. [Thông báo chính thức ngày 10/04/2026](https://www.vibekanban.com/blog/shutdown) cho biết công ty bloop đóng cửa; dự án tiếp tục mã nguồn mở do cộng đồng duy trì và local workspace tiếp tục hoạt động. Không nên suy ra dịch vụ cloud, hỗ trợ thương mại hoặc tốc độ bảo trì trước đó sẽ được giữ nguyên.

[Giấy phép OmO](https://github.com/code-yeongyu/oh-my-openagent/blob/dev/LICENSE.md) giới hạn phần mềm theo Sustainable Use License; [Claude Squad](https://github.com/smtg-ai/claude-squad) dùng AGPL-3.0. X-Orchestra học các ý tưởng kiến trúc và viết mã độc lập; không lấy mã nguồn các dự án này rồi đổi giấy phép.

### 2.3 Vì sao AWS CAO là đối chiếu gần nhất

CAO công bố chính xác mô hình supervisor vận hành nhiều CLI giữ native authentication. Điểm cần đọc kỹ là [tài liệu workflow](https://github.com/awslabs/cli-agent-orchestrator/blob/main/docs/workflows.md): workflow Python hỗ trợ fanout và resume từ journal; các mode YAML `parallel`, `pipeline`, `loop` được mô tả là reserved ở bản tài liệu đã kiểm tra. Schema chấp nhận một cấu trúc chưa chứng minh runtime đã thực thi cấu trúc đó.

[Tài liệu tool restrictions](https://github.com/awslabs/cli-agent-orchestrator/blob/main/docs/tool-restrictions.md) còn phân biệt quyền được runtime thực thi với giới hạn chỉ được nhắc trong prompt. Một profile có shell tự do không trở thành sandbox chỉ nhờ lời dặn “read-only”. Đây là cơ sở để X-Orchestra công bố rõ ranh giới của worktree, path scope và từng adapter.

## 3. LangGraph và CrewAI: lựa chọn kiến trúc khác

Hai framework này có liên quan đến bài toán điều phối, nhưng không phải giải pháp thay thế tương đương “mở các CLI đã đăng nhập của tôi”.

| Framework | Năng lực tài liệu gốc mô tả | Khi phù hợp | Việc vẫn phải tự làm nếu dùng cho nhiều CLI |
|---|---|---|---|
| [LangGraph](https://docs.langchain.com/oss/python/langgraph/overview) | State graph, kết hợp bước xác định và bước LLM, persistence, streaming, human-in-the-loop | Ứng dụng agent cần kiểm soát state/control flow sâu, có kế hoạch mở rộng runtime | Adapter tiến trình, lifecycle, auth delegation, worktree, xử lý output và Git integration |
| [CrewAI](https://docs.crewai.com/en/concepts/processes) | Process tuần tự và phân cấp; mô hình phân cấp cần `manager_llm` hoặc `manager_agent` | Hệ agent/role do ứng dụng sở hữu, workflow nghiệp vụ | Hợp đồng các CLI ngoài, workspace, process recovery và kiểm chứng thay đổi code |

Cả [LangGraph](https://github.com/langchain-ai/langgraph) và [CrewAI](https://github.com/crewAIInc/crewAI) công bố giấy phép MIT cho repository đã kiểm tra. LangGraph không bắt buộc dùng LangChain; cũng không bị giới hạn chỉ gọi API. Có thể viết node chạy subprocess, nhưng phần tích hợp đó vẫn là công việc của ứng dụng. Với lõi 0.1 hiện tại, thêm framework chưa giải quyết thay cho X-Orchestra các vấn đề khó nhất: CLI lệch giao thức, thay đổi file, timeout và phục hồi.

## 4. Dùng sẵn, mở rộng hay tự xây?

Thứ tự sau dựa trên độ khớp với yêu cầu và phạm vi tài liệu đã kiểm tra, **không phải kết quả benchmark**.

### Trường hợp A: muốn dùng được nhanh và có giao diện đầy đủ

1. **Thử Orchestrator.inc** nếu trọng tâm là quản lý nhiều coding agent đến PR/CI/review trong một sản phẩm desktop.
2. **Thử AWS CAO** nếu muốn supervisor gọi nhiều CLI, dễ đưa vào workflow terminal và chấp nhận tmux/server cục bộ.
3. **Thử Agent Deck** nếu đã có nhiều phiên CLI và cần quan sát/điều khiển chúng, sau đó mới thêm conductor.

Đây là lựa chọn ít phải tự bảo trì adapter hơn so với bắt đầu một runtime mới. Mức phù hợp thực tế cần kiểm chứng bằng cùng một repo và cùng nhiệm vụ mẫu.

### Trường hợp B: vận hành nhiều dự án và nhiều worker thường xuyên

**Đánh giá Gas Town** khi cần identity, state, giám sát và integration queue có cấu trúc. Đổi lại là chi phí học mô hình vận hành và duy trì nhiều thành phần. Không nên kéo toàn bộ mô hình này vào một chương trình chỉ chạy ba task độc lập.

### Trường hợp C: muốn sở hữu lõi để ghép vào hệ X

**Xây X-Orchestra**, nhưng giữ phạm vi nhỏ: subprocess adapter, plan JSON, scheduler DAG, SQLite, git worktree và báo cáo. Đặc điểm này giúp việc kiểm tra và sửa đổi dễ hơn; nó không tự mang lại độ tin cậy bằng một dự án đã có nhiều người dùng.

Giá trị riêng dự kiến là tính dễ tích hợp: AI-Launch có thể mở đúng thư mục và lệnh; Agent Desktop hoặc X-Working có thể gửi mục tiêu và đọc trạng thái; X-Templates có thể cung cấp quy ước/checks. Đây là **hướng tích hợp**, chưa phải connector đã hoàn thành trong 0.1.

## 5. Những ý tưởng được chọn cho X-Orchestra

### 5.1 AI quyết định nội dung công việc; chương trình thực thi hợp đồng

Manager trả về danh sách task có ID, agent, prompt, dependency, phạm vi file và tên check. Runtime kiểm tra kế hoạch rồi quyết định task nào đủ điều kiện chạy. Manager không được nhét một executable hay shell command mới vào kế hoạch. Các command thực thi phải đến từ cấu hình người vận hành đã chuẩn bị.

Sự phân tách này giúp một kế hoạch lỗi bị từ chối trước khi worker chạy, và giúp trạng thái thực thi có thể giải thích: task chờ vì dependency, vì giới hạn concurrency hay vì thất bại trước đó. Ý tưởng routing xác định có đối chiếu rõ trong [Microsoft Conductor](https://github.com/microsoft/conductor).

### 5.2 Một task có một người chịu trách nhiệm

Task phải xác định agent, đầu ra mong muốn, tiêu chí kiểm tra và quyền ghi. Không chia việc bằng những vai trò chung chung như “hãy giúp dự án tốt hơn”. Hai worker sửa cùng một module không độc lập chỉ vì chúng có prompt khác nhau.

X-Orchestra chọn worktree riêng cho mỗi attempt, giữ patch và kết quả của worker. Mẫu ownership/worktree có thể đối chiếu trong [Orchestrator.inc](https://github.com/OrchestratorInc/agent-orchestrator) và [Claude Squad](https://github.com/smtg-ai/claude-squad).

### 5.3 Dependency phải truyền cả code lẫn kết quả

Giả sử A tạo interface, B và C triển khai theo interface đó, D review. Nếu cả bốn worktree đều xuất phát từ HEAD gốc, B/C không thấy file A dù prompt có nói “A đã xong”.

X-Orchestra materialize patch riêng của mọi dependency tổ tiên theo thứ tự topo trước khi chạy task. Baseline của task bao gồm các dependency đó. Patch xuất ra chỉ chứa thay đổi riêng của task. Nhờ vậy một dependency chung không bị áp dụng lặp trong graph hình thoi. Nếu patch xung đột, runtime dừng nhánh công việc tương ứng và giữ bằng chứng.

### 5.4 Trạng thái bền vững có ích hơn một cuộc trò chuyện rất dài

Một run cần lưu kế hoạch, trạng thái task, attempt, stdout/stderr, kết quả kiểm tra và patch. Resume giữ task thành công; task đã thất bại cần `--retry-failed` để được cấp thêm số attempt hữu hạn. Process journal `running` hoặc `unknown` còn group/process sống sẽ chặn attempt mới, kể cả retry tự động. Không nên chạy lại toàn bộ chỉ để model tự nhớ mình đã làm gì.

Thiết kế này học nguyên tắc state nằm ngoài context từ [Gas Town](https://github.com/gastownhall/gastown) và quan sát trạng thái từ [Agent Deck](https://github.com/asheshgoplani/agent-deck/blob/main/docs/guide/conductor.md). Cơ chế lưu và scheduler của X-Orchestra được viết độc lập theo phạm vi nhỏ hơn.

### 5.5 Hoàn tất tiến trình, qua check và được chấp nhận là ba việc khác nhau

Exit code thành công không chứng minh yêu cầu người dùng đã đạt. Một reviewer trả lời “tốt” cũng không thay thế kiểm tra build/test thực tế. Báo cáo phải chỉ rõ worker đã trả kết quả gì, check cấu hình nào đã chạy, và phần nào vẫn cần người dùng đánh giá.

Trong 0.1, review được thể hiện bằng **task trong DAG**. Muốn kiểm tra code kết hợp từ nhiều worker, task review/check phải phụ thuộc vào tất cả task ghi liên quan, trực tiếp hoặc bắc cầu. Runtime không tự chạy một bộ test cuối sau integration. Thất bại của tiến trình được retry trong số attempt hữu hạn. Chưa có vòng tự động “review chê → lập task sửa mới → review lại” vô hạn hoặc tự bổ sung task trong lúc chạy.

## 6. Năng lực 0.1 và phần còn lại

Bảng này mô tả phạm vi hiện thực của bản 0.1 theo [BUILD_CONTRACT.md](../BUILD_CONTRACT.md). Bằng chứng chạy test và khả năng tương thích CLI thực tế được báo riêng trong README và tài liệu provider; bảng không khẳng định đã chạy live tất cả nhà cung cấp.

| Khả năng | Phạm vi 0.1 | Giới hạn cần giữ rõ |
|---|---|---|
| Manager lập kế hoạch bằng AI | Gọi một CLI đã cấu hình, nhận plan có cấu trúc | Chất lượng phân rã công việc phụ thuộc model và context |
| Thực thi nhiều CLI | Adapter subprocess và `command` adapter | Mỗi CLI cần được cài và đăng nhập hợp lệ riêng |
| DAG và concurrency | Dependency validation, trần toàn cục và theo agent | Không tự suy ra CPU/RAM phù hợp cho mọi máy |
| Workspace | Detached worktree mỗi attempt, patch dependency và scope file | Worktree không phải sandbox hệ điều hành |
| Kiểm tra kết quả | Tên check trỏ tới argv tin cậy trong config; chạy trong worktree của task | Check tổ hợp cần task phụ thuộc mọi thay đổi liên quan; không có final check tự động phổ quát |
| Lưu và tiếp tục run | SQLite, events, logs, attempts, run lock; giữ task thành công, kiểm tra process journal trước retry | Task `failed` cần `--retry-failed`; không bảo đảm exactly-once cho tác động bên ngoài Git |
| Tích hợp code | Nhánh/worktree tích hợp riêng, áp patch theo topo | Không tự merge vào nhánh hiện tại; conflict cần xử lý |
| AI review | Task read hoặc check được khai báo rõ | Không có vòng reviewer tự tạo task sửa động |
| Báo cáo | Trạng thái, kết quả, check và artifact theo task | Thành công kỹ thuật không đồng nghĩa human acceptance |
| Demo không dùng dịch vụ AI | Worker script xác định, chạy qua cùng `command` adapter | Demo là kiểm chứng orchestration, không phải demo chất lượng model |
| Dashboard, MCP, HTTP API, mobile | Roadmap | Chưa cung cấp giao diện điều khiển từ xa |
| Docker/VM sandbox, distributed worker | Roadmap | Chưa có ranh giới cô lập máy hay mạng |
| Cost routing tự động | Roadmap | Không có phép đo thống nhất chi phí subscription giữa các CLI |
| Agent Desktop/X-Working/X-Templates | Hướng tích hợp | Chưa đọc hay sửa các repo đó để nối trực tiếp |

## 7. Chi phí, tốc độ và số worker

Song song có thể giảm thời gian chờ khi các nhiệm vụ độc lập. Nó không mặc nhiên giảm token hoặc chi phí: manager cần context, nhiều worker có thể đọc lại cùng phần repo, và review/tích hợp phát sinh thêm công việc.

Một cách ước lượng hữu ích cho thử nghiệm là:

`Tổng chi phí = lập kế hoạch + tổng các worker + kiểm tra/review + thử lại + tích hợp`.

Đây là phân rã để đo, không phải công thức báo giá của một nhà cung cấp. Với subscription, “không trả thêm từng request” cũng không có nghĩa quota hoặc concurrency không giới hạn. Thông số CPU của máy không quyết định một mình số agent hợp lý: build/test cục bộ, RAM, đĩa, giới hạn provider và độ độc lập của task đều ảnh hưởng.

X-Orchestra mặc định giới hạn thay vì mở số worker theo số CPU. Khi đánh giá trên máy thật, tăng từ mức nhỏ, ghi thời gian đến kết quả chấp nhận được, số lần sửa và tài nguyên đỉnh. Không đánh giá bằng số terminal cùng chạy hoặc tổng số token sinh ra.

## 8. Cách đánh giá bản tiếp theo

Một bộ thử hữu ích nên gồm ba loại công việc: các bài review độc lập để đo fanout; thay đổi code có dependency hình thoi để kiểm tra patch truyền đúng; và thay đổi gây conflict để kiểm tra runtime dừng, lưu evidence và báo lỗi đúng.

Đánh giá bằng các câu hỏi cụ thể:

- Task con có nhìn thấy code của dependency trước khi bắt đầu không?
- Resume có giữ task đã thành công và không che lỗi task thất bại không?
- Khi CLI bị treo hoặc vượt giới hạn output, cả process tree có kết thúc không?
- Worker sửa ngoài scope hoặc tạo file nhạy cảm có bị chặn ở bước xuất kết quả không?
- Tích hợp có giữ nguyên nhánh làm việc của người dùng không?
- Báo cáo có nói rõ check nào chưa chạy và phần nào chưa được xác nhận không?

Những tiêu chí này dành cho chức năng của X-Orchestra. Kiểm thử live model còn cần thực hiện trên máy có CLI, tài khoản và quyền phù hợp; test bằng fake process chỉ chứng minh phần runtime tương ứng.

## Nguồn chính thức bổ sung

Tất cả các liên kết sau được đối chiếu ngày **01/12/2026**:

- [CAO: workflow, journal và giới hạn YAML](https://github.com/awslabs/cli-agent-orchestrator/blob/main/docs/workflows.md).
- [CAO: enforcement theo provider](https://github.com/awslabs/cli-agent-orchestrator/blob/main/docs/tool-restrictions.md).
- [Agent Deck: conductor và watchers](https://github.com/asheshgoplani/agent-deck/blob/main/docs/guide/conductor.md).
- [OpenCode: agent profile và child session](https://opencode.ai/docs/agents/).
- [OmO: giấy phép hiện tại](https://github.com/code-yeongyu/oh-my-openagent/blob/dev/LICENSE.md).
- [Vibe Kanban: thông báo đóng cửa công ty và tiếp tục cộng đồng](https://www.vibekanban.com/blog/shutdown).
- [Google: chuyển Gemini CLI sang Antigravity CLI](https://developers.googleblog.com/an-important-update-transitioning-gemini-cli-to-antigravity-cli/).
- [Google Gemini CLI: thông báo chuyển đổi trong repository chính thức](https://github.com/google-gemini/gemini-cli/discussions/28017).

Nguồn mô tả sản phẩm bên ngoài có thể thay đổi. Trước khi nâng adapter, kiểm tra lại `--help`, phiên bản đã cài và tài liệu nhà cung cấp. Danh sách này không thay thế việc kiểm chứng chính command mà runtime sẽ chạy.
