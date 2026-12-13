# 自主练习和章节考试运行手册

适用 2026-12-13 工作区版本。[验收报告](README.md)说明本次验证范围和上线风险。

## 服务与配置

API 和 Worker 需要相同的业务库、模型配置及代码版本。后端从进程环境及工作目录的 `.env` 读取模型配置。手工联调脚本独立读取的领域配置文件不等同于 API 的运行配置。密钥、课程令牌和带密码的数据库地址不得进入版本库、前端构建或运行日志。

| 配置项 | 用途 |
|---|---|
| `DATABASE_URL` | MySQL 8，连接串使用 utf8mb4，先核对库名和环境 |
| `LLM_PROVIDER`、`LLM_MODEL` | 离线用 fake，真实环境用 deepseek 并指定已开通的模型 |
| `DEEPSEEK_API_KEY`、`DEEPSEEK_BASE_URL` | 由密钥管理或本地环境注入，验收使用官方服务 |
| `LLM_TIMEOUT`、`LLM_MAX_RETRIES` | 单请求超时及供应商失败重试。单题响应校验重试和整卷补题分别计数 |
| `MBZ_GENERATION_CONCURRENCY`、`MBZ_GRADING_CONCURRENCY` | 默认出题 4、批改 3，允许范围分别为 1～6、1～3 |
| `MBZ_PRACTICE_GENERATE_LIMIT`、`MBZ_PRACTICE_GRADE_LIMIT` | 同 MySQL 实例的生成与批改并发池，默认 0 表示不启用。启用时取 1～64，按服务配额和连接容量设置 |
| `MBZ_GENERATION_CONTEXT_TOKENS`、`MBZ_GENERATION_OUTPUT_TOKENS`、`MBZ_GENERATION_RESERVE_TOKENS` | 默认 65536、5120、4096。上下文使用序列化字节数保守估算 |
| `MBZ_LOCAL_PRACTICE_STUDENT` | 仅限受控本地开发。生产环境不设置 |

`MBZ_*` 参数由代码通过进程环境读取，应在启动进程前设置。生产入口需启用 HTTPS，浏览器依赖 Web Crypto。课程登录、学员身份校验和购买权限需要可用的上游课程服务。

## 启动顺序

1. 在 `mbz-back` 的 Python 3.11+ 虚拟环境安装 `python -m pip install -r requirements.txt`。确认目标环境，备份业务库，核对 `python -m alembic current` 和 `python -m alembic heads`。主干练习任务表迁移为 `c4d5e6f7a8b9`，位于 `b8c9d0e1f2a3` 之后。若库版本为 `a7b8c9d0e1f2` 且已有练习任务表，请先核对六张后台表及时间列，补齐遗漏并比对任务表结构后再对齐版本，避免重复建表。正常主干库按授权执行 `python -m alembic upgrade head`。
2. 在后端目录分别启动以下两个进程。仅启动 API 不会消费异步任务。

```powershell
python -m uvicorn api.main:app --host 127.0.0.1 --port 8001
```

```powershell
python -m api.practice_worker
```

3. 在 `mbz-front` 安装锁定依赖并运行 `npm run dev`。当前 Vite 开发端口为 5173，`/api` 对应本地 8001，`/practice-upstream` 对应课程平台。生产构建用 `npm run build`，发布 `dist` 时网关需要等效代理，不能依赖开发服务器代理。
4. 检查 `/api/v1/health`、Worker 启动日志及队列消费。使用隔离的测试学员核对课程列表、选章、生成、恢复、交卷、回顾。生产数据不得用于自动化试错。

## 验证与排障

- 默认配置为出题 4 路、批改 3 路、每批输出上限 5120，复测记录见[交付报告](README.md)。对照配置为 6 路、输出上限 3800、请求超时 20 秒。页面两卷均通过，合计模型调用比默认配置多 14 次。保持原默认值。任务开始时保存出题计划，变更配置前先排空旧任务。
- 重点监控从发起到展示的等待时间、队列积压、各阶段的失败率和质量预警。初次真实验收的两类试卷均有偏易题，能力考查仍需按课程复核。选择题可在隔离验收库中汇总单项正确位置分布，禁止向学生页面传递正确项或将完整试题写进日志。
- 如遇 `practice_provider_blocked`，先区分 401、402 或本机累计上限 `local_limit`。检查对应服务凭证、可用余额或本机配置。不要重置计量文件。单任务会阻止后续请求，已发出的并发调用可能仍返回。恢复服务后用新任务提交原卷，已交卷记录无需重交。
- 可在已配置官方 DeepSeek 的后端环境显式执行 `python -m contexts.exam_grading.evaluate --live --repeats 3`，会产生付费请求。检查 24 次是否全部有效、每份作答是否稳定、是否符合样本参考分。测试脚本中的参考分来自合成样本。独立复核仍需教师参与。

- 后端离线测试使用专门的临时 MySQL 测试库 `mbz_test`。测试夹具会清理任务及检查点，严禁指向共享或正式数据。将 `TEST_DATABASE_URL` 和 `DATABASE_URL` 指向同一测试库，设置 `LLM_PROVIDER=fake`，迁移后运行 `python -m pytest contexts/self_practice contexts/exam_paper_generation contexts/exam_grading -q`。前端执行 `npm run test` 和 `npm run build`。
- 任务排队时先核对 API 与 Worker 是否使用同一数据库，检查 Worker、租约和容量。浏览器等待约 180 秒后可继续查询。不要通过删除试卷、改状态或清空检查点解除排队。
- `paper_stage` 记录各阶段等待时间。`practice_model_usage` 的累计调用耗时可能因并行超过整卷等待时间。`paper_quality_warning` 记录仅偏易、综合题偏少或练习短卷等质量信号。
- 出卷失败先查最后一轮 `paper_round` 的缺口与 `fallback_levels`。对照题位识别真正无候选的题，不能把偏易候选直接算作缺题。考试缺题不得发布，确认生成失败的占位被释放。
- 批改返回 50003 时按 `task_id` 和 `question_ref` 查找 `grading_validation_rejected` 和 `grading_degraded`。`mode` 区分批量、等权、非等权、旧卷和快照校验，`attempt` 表示尝试次数。`issues[].field` 和 `issues[].code` 标明字段路径和错误类型，例如 `dimension_scores[1].score` 超出该项上限时记为 `above_dimension_limit`。日志不保留学生答案、原始响应或模型自由输入的字段名。核实原卷仍未交、没有部分成绩写入。学生可从原卷恢复答案并再次提交，服务端需继续执行完整评分校验。不要把异常直接换算成零分。
- 回退前暂停新任务并排空在途任务，保存运行配置和版本标识，协调回退前端、API 和 Worker。保留已交卷成绩和快照。不要自动降级业务库。若检查点版本不兼容，按任务恢复与占位释放流程处理。
