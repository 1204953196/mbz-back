# sales_assistant

组员 2 负责游客售前咨询、课程推荐、FAQ、确认留资和营销会话记录。本期 VIP 报到走 LocalVipReport 桩。

## 模块与契约

| 层 | 入口与职责 |
| --- | --- |
| domain | 课程端口、意图枚举、两级方向状态机、推荐话术与留资约束 |
| application | SalesChat 编排意图、查课、FAQ、留资、会话保存与记忆 |
| infrastructure | 课程适配器、FAQ 检索、模型适配、线索及消息仓储 |
| interface | 冻结请求转换、响应序列化与依赖装配 |

本分支已合入团队主干 `4fcf8f0`。`api/contracts/sales.py` 和 [课程端口](domain/ports.py) 与本分支对应的 02 §6.4 和 §5.3 签名一致。应用共用团队前缀和异常处理，营销路由由 `api/routes/sales.py` 挂载。领域层依赖标准库和 Pydantic，四层依赖由 `import-linter` 校验。

课程端口保留以下签名。默认请求走本地种子适配器，设置 `COURSE_API_MODE=http` 和 `COURSE_API_BASE_URL` 为课程服务基础地址后重启，即通过 HTTP 适配器读取课程，分类树缓存 300 秒，课程列表逐轮按两级 ID 查询。

```python
def get_all_subject(self) -> list[dict]: ...
def get_front_course_list(self, subject_id: str, sub_subject_id: str) -> list[dict]: ...
```

POST /api/v1/sales/chat 使用 conversationId、可空或省略的 userId、message 以及 context 中的 subjectId、subSubjectId。成功响应原样回传 data.sessionId，成功与错误体的 traceId 均对应响应头 X-Trace-Id。走统一响应包裹 {code, message, data, traceId}。手机号或微信号仅在访客明确同意后通过 message 送入现有聊天接口，页面显示脱敏手机号。

## 当前版本验收

在仓库根目录运行 `.\.venv\Scripts\python.exe -m scripts.sales_assistant`，打开 `http://127.0.0.1:8012/assistant/`。目录下拉读取当前课程源。使用默认种子时，先问“有哪些课程？”，再依次回复“后端开发”“Go 后端”，第三轮应显示两张课程卡。连续表示拿不定方向时，助手会建议咨询老师。

独立网页与团队接口均支持离线 FAQ 和确认留资。“能开发票吗？”应返回完整条目和来源。重复提交同一会话同一联系方式应返回原线索 ID。新写入的咨询记录会遮蔽可识别的电话和微信号，确认后的完整联系方式保存在 `leads`。

### 拒绝回电验收

独立营销助手和团队 API 都必须通过此用例。分别向两个入口的 `POST /api/v1/sales/chat` 发送带虚构联系方式的拒绝消息，覆盖直接拒绝回电、同一条消息中先同意联系再拒绝回电，以及拒绝回拨。每次使用新会话，确认响应为 HTTP 200、`leadCaptured=false`、`leadId=null`，并通过独立 MySQL 测试库和 VIP 桩分别核对线索数为 0、调用次数为 0。

```powershell
.\.venv\Scripts\python.exe -m pytest contexts/sales_assistant/tests/test_customer_assistant.py -k refused_callback
```

## 新版数据库契约

D-17 将两类消息分表。营销仓储只读写 `sales_messages`，一轮两条消息在同一事务内提交。命中 FAQ 的助手消息在 `sources` 保存已核验的条目标题，游客消息与无命中的回答可空。课程和学生的外部 ID 原样作为字符串传递。第七步的浏览器记录是升级前的历史证据。

团队分表迁移按旧 `source` 搬运记录，升级前由库负责人备份并核对来源取值与行数。营销分支追加的 `f6a7b8c9d0e1` 将营销时间列提高到微秒，供组长评审。它保留旧时间值，无法补出旧数据没有记录的微秒。

### 新版回归记录

在独立 MySQL 8 实例中，从旧版迁移至最新版本，验证两类历史消息分别进入对应表，营销时间列精度为 6。经营销 HTTP 接口连续测试课程推荐、FAQ 和两次相同留资，四轮产生八条营销消息、一条线索，VIP 桩成功。后端全量 297 项通过、6 项跳过，覆盖率 94.77%；营销业务代码覆盖 680/711 行（95.64%），联调页 5 项测试通过。公网部署与真实模型另行联调。

## 05 §9 逐项验收（升级前记录）

以下为本地结果。意图、抽取和推荐的模型输出由 FakeLLMAdapter 控制，真实模型分类准确度留在 D9 验收。

| # | 清单项 | 命令、测试名或实测结果 |
| --- | --- | --- |
| 1 | 五大意图，各两条 | 10 条 `test_d1_intents_route_and_save_one_exchange` 通过。用固定 LLM JSON 核对五类路由、上下文和保存行为。 |
| 2 | 一级到二级，允许改选 | `test_sequence_switch_and_expiry` 通过。改选清除旧二级；浏览器先问方向、选后端，再选 Go。 |
| 3 | 犹豫时引导老师 | `test_uncertainty_first_clarifies_then_invites_advisor` 通过。先澄清，继续犹豫时邀请老师，全程不查询课程。 |
| 4 | 分类实时获取并缓存 | `test_local_tree_and_courses_use_both_ids`、`test_http_paths_mapping_cache_expiry_and_no_course_cache` 通过。缓存期内复用分类，到期后重查，课程列表每次按分类查询。 |
| 5 | 二级未定不返回课程 | `test_asks_for_secondary_then_allows_course_lookup` 通过。浏览器仅选后端时返回 Go 方向和空课程数组。 |
| 6 | 名称、时长、封面、简介与话术红线 | 浏览器实际收到种子两门 Go 课，显示 96 / 72 分钟和简介，示例封面加载失败时显示课程名。`test_recommendation_uses_course_name_and_content_and_omits_red_lines` 校验价格、课时、学习路径和就业承诺。 |
| 7 | 无匹配课程时如实引导 | `test_valid_direction_without_matching_courses_returns_empty_list`、`test_empty_list_and_service_failure_are_distinct` 通过。空结果返回空数组并邀请留资，查询异常提示重试。 |
| 8 | 报名／就业、学习咨询 | `test_faq_addresses_enrollment_employment_and_study` 通过。浏览器显示开票、零基础、报名流程条目，分别核对登记、练习考试、入学报到与合同对接。 |
| 9 | 留资落库、号码脱敏 | 浏览器两次明确确认后返回同一 leadId，页面回显 123****8901，SQLite 仅一条线索。未勾选时没有 POST。 |
| 10 | VIP 报到桩 | SQLite 的 vip_reported 为 1。`test_retry_reuses_persisted_lead_and_receipt` 在成功、失败和异常时均断言重试复用回执，VIP 桩只调用一次。 |
| 11 | 每轮两条营销记录 | `test_two_turns_then_reopen` 核对原会话两轮四条及助教记录隔离。演示数据库中旧窗 8 轮合计 16 条，逐轮为 user、assistant，source=sales。 |
| 12 | 前端会话生命周期 | Chrome 中切出切回保留方向、消息和 ID。重开生成新的 conv_ 加 12 位十六进制；旧响应延迟到新响应之后放行，新窗仅显示新会话。 |
| 13 | 游客不传 userId | `test_guest_without_user_id_persists_turn_but_not_lead_when_extraction_fails` 省略该字段并返回 HTTP 200，两条消息的 user_id 均为空；真实页面以 userId: null 调用。 |
| 14 | FAQ 来源、低置信度 | `test_faq_filters_grounding_before_llm_and_appends_real_title`、`test_faq_without_evidence_declines_without_a_source_or_model_call` 通过。浏览器命中显示真实标题，语料外问法返回无法确认与留资邀请，未附来源。 |
| 15 | 记忆 TTL | `test_expired_memory_restarts_direction_in_same_http_session` 通过。追问续期，推进 1800 秒后清空上下文重新引导，同时保留 sessionId。 |
| 16 | 02 JSON 契约 | `test_success_fixture`、`test_missing_message_uses_shared_handler_without_writing` 及 Chrome 请求记录通过。成功响应字段与 02 一致；缺 message 返回 HTTP 400 / 40000，loc 为 body.message。 |
| 17 | 统一前端 Axios 封装 | 待统一 Vue 分支确认。当前 [独立联调页](../../tools/sales-smoke/README.md) 核对了冻结契约、单一 POST 和单次错误提示。 |
| 18 | 领域 README 与覆盖率 | 本文已完成。营销测试 125 项；营销覆盖率 97.16%，排除测试文件后业务代码 669/710 行，覆盖率 94.23%。 |

## D7 / D8 本地验收

数据库测试使用独立的 MySQL 8 `mbz_test`，测试夹具会重建表。确认 TEST_DATABASE_URL 仅指向可清理的测试库后，在仓库根目录运行。Windows 共享临时目录 ACL 有冲突时，可将 `pytest` 的 `--basetemp` 指向自己可写的新目录。

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\lint-imports.exe
.\.venv\Scripts\python.exe -m pytest -q contexts/sales_assistant/tests --cov=contexts.sales_assistant --cov-fail-under=80
.\.venv\Scripts\python.exe -m coverage report --omit '*/tests/*' --fail-under=80
.\.venv\Scripts\python.exe -m pytest --cov=contexts --cov=shared
node --test tools/sales-smoke/chat.test.mjs
```

- 全量回归 229 项通过，团队 `contexts` 与 `shared` 合计覆盖率 93.93%。`test_placeholder_endpoint_reports_unimplemented` 已改验仍处于占位阶段的答疑接口，保留 HTTP 500 与业务错误码 50000 断言。
- 依赖检查为 4 kept / 0 broken，前端测试 4 项通过。Chrome 的样例 loading、empty、error 以及模拟断网均通过，发送失败只显示一次提示。
- D8 接口新增缺省游客加两次无效抽取、有效方向无匹配、同会话记忆到期三条回归。两次无效抽取后提示重新填写，未写线索，也未调用 VIP 桩。桩调用次数由 `test_two_invalid_extractions_do_not_persist_or_report` 断言。

## 演示与数据库回查

**窗口 1，启动营销 API。** 在课程资料目录或 `mbz-back` 中打开 PowerShell，复制整个代码块。先启动本机 MySQL 8 服务，准备一个能访问专用演示库 `mbz_sales_demo` 的 MySQL 账号。按提示输入端口（本机默认 3306）、用户名和密码。首次运行会尝试创建这个库，之后在其中执行迁移、导入演示课程。若账号无建库权限，请让管理员先建库并授权。已有 `SALES_DEMO_DATABASE_URL` 的终端会直接使用该连接。

```powershell
if (Test-Path -LiteralPath '.\mbz-back\scripts\demo_sales.py') { Set-Location -LiteralPath '.\mbz-back' }
if (-not (Test-Path -LiteralPath '.\scripts\demo_sales.py')) { throw '请从课程资料目录或 mbz-back 中打开 PowerShell。' }
.\.venv\Scripts\python.exe -m scripts.demo_sales serve
```

看到 `Uvicorn running on http://127.0.0.1:8000` 后保留窗口 1。**窗口 2，启动测试页。** 从同一目录打开第二个 PowerShell，执行下列命令，再打开[简易测试页](http://127.0.0.1:5173/)。

```powershell
if (Test-Path -LiteralPath '.\mbz-back\tools\sales-smoke\index.html') { Set-Location -LiteralPath '.\mbz-back' }
.\.venv\Scripts\python.exe -m http.server 5173 --bind 127.0.0.1 --directory tools/sales-smoke
```

1. 发送“想学编程”。选一级“后端开发”，发送“后端开发”，再选二级“Go 后端”，发送“我想了解 Go 后端”。核对消息区和课程卡。
2. 发送“可以开发票吗？”、“课程适合零基础吗？”及“报名流程是怎样的？缴费后怎么安排？”，分别核对回复末尾的条目标题。
3. 在同一窗口用演示微信 demo_contact_01 勾选本人同意，确认提交两次。记录两次相同的 leadId、当前 conversationId、成功发送的总轮数以及 Network 中的 traceId。
4. 临时切出再切回，确认当前消息与方向仍在。关闭并重开，记录新会话 ID。
5. 从相同目录打开第三个 PowerShell，用实测的旧窗 ID、线索 ID 和成功轮数替换下列参数。按窗口 1 相同的连接信息登录。回查只读，会校验每轮角色顺序、游客归属、单条线索及 VIP 桩状态。

```powershell
if (Test-Path -LiteralPath '.\mbz-back\scripts\demo_sales.py') { Set-Location -LiteralPath '.\mbz-back' }
.\.venv\Scripts\python.exe -m scripts.demo_sales verify '<会话 ID>' '<线索 ID>' --turns 8
```

## 旧版浏览器回归记录

2026-12-10 使用同一个 FastAPI 进程和 Chrome 159，运行代码对应营销后端提交 `ad06225`、测试页 `2417052` 和本步演示脚本。`GET /api/v1/health` 与 `GET /api/v1/health/db` 均为 HTTP 200，分别返回 `status=ok`、`llmProvider=fake` 与 `database=up`，`traceId` 为 `4da4295d4da6`、`0f9b52661d64`。

| 浏览器执行 | 原窗 → 重开 | 线索 | Network 与数据库 |
| --- | --- | --- | --- |
| D7 | `conv_43f9f19480c7` → `conv_8a17038919f2` | `lead_088e294b912e` | 10 个 HTTP 200、1 个缺 message 的 HTTP 400。推荐 traceId d006d0c1bd4f，留资 205b6fe00465 / 613e29f199de。旧窗 16 条消息、1 条线索。 |
| D10 本地回归 | `conv_00e5d990d72b` → `conv_2d9ecd7849bc` | `lead_01fa3b251063` | 11 个 HTTP 200、1 个缺 message 的 HTTP 400。推荐 traceId 460e129e45b0，报到 FAQ 2ccd586bbb30，留资 bdc4d479b9d5 / 35782241f264。旧窗 16 条消息、1 条线索。 |

两轮演练中，每个真实响应的头体 traceId 一致，每个成功响应的 sessionId 与该轮 conversationId 一致。两次只读回查均确认 userId=null、channel=web、status=new 和 vipReported=true。留资对话及导出的证据均已脱敏。

## D9 与统一前端待联调

| 项目 | 当前状态和验收证据 |
| --- | --- |
| 联调 SHA 与健康接口 | 主干使用本机 MySQL 8。确认联调版本的提交 SHA 和实际 API 地址，记录两条健康接口的 HTTP 状态、`traceId` 和数据库状态。 |
| MySQL 回查 | D-17 将会话消息拆成 `sales_messages` 与 `teaching_messages`。本分支已适配新表。联调时按同一提交 SHA，用虚构联系方式回查线索、营销消息及 VIP 桩状态。 |
| 真实模型与 FAQ | 待在组长提供的模型环境重跑 10 条意图，逐项写明期望、实际和是否匹配，并核对 FAQ 来源及留资确认。本地 data/faq.md 有 13 条，指南要求的 30 条及组员 3 索引联调待补齐。 |
| 统一 Vue | 确认统一 Vue 仓库、分支和 SHA 后，回归正式双标签、共享 Axios、组件测试与构建，记录命令和版本。 |
| 同一联调版本回归 | 本地同进程回归已通过上表场景。确认 D9 联调版本后复跑，并记录同一 SHA 的结果。 |
