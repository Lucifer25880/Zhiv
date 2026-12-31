# ZhivAI 智维 Agent · 后端

企业级智能运维 Agent 平台（Enterprise Intelligent Maintenance Agent Platform）。

> 这是**真正要建的系统**，学习计划在隔壁 [`../ai-agent-academy`](../ai-agent-academy)。
> 当前进度：**阶段 2 / p2-16 模型安全初探**。运维问答支持注入信号检测、设备操作确认、敏感信息脱敏和安全审计。

---

## 快速开始

使用 Docker Compose 启动 MySQL、Redis、迁移任务和 API。迁移成功后 API 才启动。

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
docker compose up -d --build --wait
docker compose ps
```

打开 [ZhivAI 控制台](http://127.0.0.1:8000/) 或 [Swagger UI](http://127.0.0.1:8000/docs)。`docker compose down` 会停止服务，MySQL 数据保留在命名卷中。Docker 镜像会构建并内置前端资源。

## 前端开发

前端位于 `frontend/`，采用 Vue 3、TypeScript、Pinia 和 Vite。启动后端后，在另一个终端运行：

```powershell
cd frontend
npm ci
npm run dev
```

打开 [开发控制台](http://127.0.0.1:5173/)。Vite 将 `/api`、`/docs` 和 `/openapi.json` 代理到 `127.0.0.1:8000`。如使用其他后端地址，在启动前设置 `ZHIV_API_ORIGIN`。

控制台支持真实设备列表、新增、编辑、详情、软删除、按设备名称或编号搜索、车间精确筛选、游标分页。状态统计对应当前页。如果服务端开启令牌校验，点击访问设置输入访问令牌，令牌保留在当前页面内存中。`npm run build` 会进行 TypeScript 检查并生成生产资源，构建后本地 FastAPI 也会自动提供根路径页面。

在侧栏 **模型配置** 中配置百炼 API Key，通过实时模型目录搜索并选择模型 ID，也可手动填写；目录包含不同用途的模型，连接测试验证工具调用和 text-embedding-v4（1024 维）向量编码能力。密钥保存后以遮罩显示，用户可通过已保存的密钥执行测试、获取列表和切换模型。测试使用少量模型额度；模型列表获取不发起推理。用户配置持久化在数据库的 `model_configuration` 表中，浏览器仅持有随机配置标识，刷新和重启后可继续使用，也可主动清除。密钥属于用户配置，不应预设或提交到版本库。读取接口仅返回配置状态，目录获取、写入和测试沿用写权限校验。命令行模型探测可以独立使用环境变量，网页问答必须由用户配置。余额及免费额度需通过阿里云官方账户控制台查询。

侧栏 **运维问答**（`/#chat`）调用 `POST /api/v1/chat`，展示回答和工具执行记录。会话与每次问答保存在业务数据库（`chat_conversation`、`chat_turn`）中，支持新建、切换、删除会话及刷新恢复。删除会话需确认，服务端会校验所属访问范围并删除会话和全部问答。旧版本浏览器历史在打开问答页时自动导入并按会话 ID 去重。请求开始时记录 pending，完成后保存结果及工具调用，重复提交同一问答 ID 不重复调用模型。开启鉴权时按访问令牌隔离会话；本地演示使用共享本地会话空间。当前每条问题独立处理，Agent 状态检查点与多轮记忆将在后续阶段实现。

访问设置入口仅在后端启用读写权限令牌时显示。模型目录通过模态框搜索、选择，当前模型保持原顺序并高亮。

也可以先在本机准备 MySQL 和 Redis，再运行开发服务器：

```powershell
uv sync --locked
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
uv run alembic upgrade head
.\scripts\dev.ps1 dev
```

在 Windows 上只想试用设备 CRUD 时，可用持久化 SQLite 文件和无缓存的本地配置：

```powershell
$env:DATABASE_URL = 'sqlite+aiosqlite:///./zhivai-dev.db'
# SQLite 演示禁用 Redis，保留启动、迁移和 HTTP 接口。
$env:REDIS_URL = 'disabled'
uv run alembic upgrade head
.\scripts\dev.ps1 dev
```

| 命令 | 作用 |
|---|---|
| `.\scripts\dev.ps1 install` | `uv sync` |
| `.\scripts\dev.ps1 dev` | 开发服务器（自动重载） |
| `.\scripts\dev.ps1 lint` | ruff 检查 + 格式校验 |
| `.\scripts\dev.ps1 type` | mypy strict |
| `.\scripts\dev.ps1 test` | pytest |
| `.\scripts\dev.ps1 check` | 上面三项一起跑 |

---

## 目录结构

```text
Zhiv/
├── src/zhivai/
│   ├── main.py                 # 应用入口：create_app / lifespan / 中间件
│   ├── core/
│   │   └── settings.py         # 配置：pydantic-settings，缺失即失败
│   ├── api/
│   │   └── v1/
│   │       ├── router.py       # v1 路由汇总
│   │       └── endpoints/
│   │           └── health.py   # /health/live、/health/ready
│   ├── schemas/                # Pydantic 请求/响应模型
│   ├── domain/                 # 独立于 HTTP、数据库的领域对象
│   ├── db/                     # SQLAlchemy 模型和连接池
│   ├── services/               # 业务逻辑（不依赖 HTTP）
│   └── repositories/           # 数据访问（只依赖 Session）
├── tests/                      # pytest：接口、配置、快速失败
├── migrations/                 # Alembic 版本与回滚
├── compose.yaml                # MySQL、Redis、迁移、API
├── scripts/dev.ps1             # Windows 任务入口（免 make）
├── pyproject.toml              # 依赖 + ruff/mypy/pytest 配置
├── Makefile
└── .env.example                # 配置模板（可提交）
```

分层的意义不是好看，是**给"改哪里"设路标**：

| 要改什么 | 改哪里 |
|---|---|
| 接口参数、状态码 | `api/` + `schemas/` |
| 业务规则 | `services/` |
| SQL / 查询 | `repositories/` |
| 配置项 | `core/settings.py` + `.env.example` |

---

## 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/health/live` | 存活探针。**不检查依赖**，避免依赖抖动引发重启雪崩 |
| GET | `/api/v1/health/ready` | 就绪探针。依赖不可用时摘流量，不重启 |
| GET | `/api/v1/devices` | 支持 `limit`、`cursor`、`q` 和 `workshop`；用 `next_cursor` 取下一页 |
| POST | `/api/v1/devices` | 创建后返回 201 和 `Location`，设备编号冲突返回 409 |
| GET / PATCH / DELETE | `/api/v1/devices/{device_id}` | 查询、部分更新或软删除；详情支持 ETag，删除返回 204 |
| SSE | `/api/v1/devices/{device_id}/events` | 设备快照与完成事件，可用 `Last-Event-ID` 续读 |
| WebSocket | `/api/v1/devices/{device_id}/events/ws` | 发送 `{"type":"start"}` 请求快照，或 `{"type":"cancel"}` 取消 |
| GET | `/docs` | Swagger UI |
| GET | `/openapi.json` | OpenAPI 文档 |

```bash
curl http://127.0.0.1:8000/api/v1/health/live
# {"status":"ok","app":"zhivai","version":"0.1.0","env":"dev","time":"..."}
```

在 Swagger 或 HTTP 客户端用以下请求体创建第一台设备：

```json
{"code":"ZH-A-000001","name":"一号循环泵","workshop":"泵站 A","status":"online"}
```

API 错误包含 `code`、`message`、`request_id` 和 `detail`。传入合法 `X-Request-ID` 可关联日志和响应。PATCH 省略字段时保留原值，显式传入 `null` 返回 422。

---

## 配置

所有配置走环境变量，代码里没有任何硬编码密钥。

| 变量 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `DATABASE_URL` | ✅ | — | MySQL 连接串，缺失则**启动失败** |
| `REDIS_URL` | | `redis://127.0.0.1:6379/0` | 缓存和写限流；本地演示可设 `disabled` |
| `DEVICE_CACHE_TTL` | | `30` | 详情缓存有效期，单位秒 |
| `DEVICE_WRITE_LIMIT` | | `120` | 每个来源 IP 每分钟的写入上限，设 `0` 可禁用 |
| `DEVICE_READ_TOKEN` / `DEVICE_WRITE_TOKEN` | | 空 | 本地可留空；生产必须配置写令牌，读写令牌须不同 |
| `ENV` | | `dev` | `dev` / `test` / `prod` |
| `LLM_API_KEY` | | 空 | 阶段 2 起使用 |
| `LOG_LEVEL` | | `INFO` | |

`.env` 在 `.gitignore` 里，`.env.example` 才提交。

配置令牌后，客户端可发送 `Authorization: Bearer <token>`。浏览器流式读接口也支持 `zhivai_token` Cookie。Compose 示例只发布本机端口，部署时需要单独配置身份校验和 HTTPS。

设备详情缓存采用 Cache-Aside。事务提交后删除缓存，单进程内同一设备的缓存回填与写入串行执行。Redis 暂时不可用时详情回源数据库，旧缓存受 TTL 限制。多副本部署时缓存失效为最终一致。

## 阶段验收

```powershell
.\scripts\dev.ps1 check
uv run pytest --cov=zhivai --cov-fail-under=80
uv run python scripts/stage1_smoke.py --gateway-url http://127.0.0.1:8001
git config --local core.hooksPath .githooks
```

Windows 中文路径下可先运行 `$env:PYTHONUTF8 = '1'`，再用 `uv run pytest -n 2 --cov=zhivai --cov-fail-under=80` 执行并行测试，避免 worker 启动时的路径编码错误。

`stage1_smoke.py` 检查运行中的 Compose 栈，包括依赖就绪、设备发现、并发注册冲突、状态同步、传感器数据、SSE、解除接入及写入限流。省略 `--gateway-url` 时可验证未配置网关的早期 CRUD 部署。CI 会在独立库验证迁移升级与回滚，并比较十万行数据下游标和偏移查询的 P95。压测脚本只接受空设备表，插入的样本在事务结束时回滚。

多份日志可通过 `uv run --directory src python -m zhivai.services.log_worker --workers 4 <文件1> <文件2>` 并发统计。队列有容量上限，读取工作交给线程。协程被取消后，已经开始执行的文件读取会自行完成并关闭文件。

---

## 踩过的坑（Windows 相关）

**中文路径 + 可编辑安装 = 启动即崩。**

如果**项目所在路径含中文**，又让 `uv` 把项目本身装成包，
会在 `.venv/Lib/site-packages/` 生成一个内容为中文路径的 `.pth` 文件。
Python 3.12 在中文 Windows 上默认用 **GBK** 解码 `.pth`，于是：

```text
UnicodeDecodeError: 'gbk' codec can't decode byte 0x80 in position 5
Fatal Python error: init_import_site: Failed to import the site module
```

连 `python.exe` 都起不来，任何 `uv run` 都报 `Querying Python failed`。

**解法**：应用型项目不需要被 install 成包，在 `pyproject.toml` 里声明

```toml
[tool.uv]
package = false
```

这样不生成 `.pth`，同时用 `--app-dir src` 让 uvicorn 找到包（pytest 侧由
`pythonpath = ["src"]` 处理）。副作用是启动命令要带 `--app-dir src`，
已经写进 `Makefile` 与 `scripts/dev.ps1`。

---

## 设备查询类型契约

```powershell
uv run --directory src python -m zhivai.services.device_source
# ['edge-001']
```

- `DeviceSource` 定义按 ID 查询和列表过滤接口。`MemorySource` 提供可直接运行的内存实现，支持站点、设备状态、告警级别和数量上限。
- `Paginated[T]` 保留分页结果中元素的类型。`parse_alarm` 默认返回校验后的 `Alarm`，传入 `raw_json=True` 时返回原始 JSON 对象对应的字典。
- GitHub Actions 在 push 和 pull request 时执行 `make check`。mypy 使用 strict 模式，并检查 `type: ignore` 是否带有错误码、是否仍然需要。

## 设备领域模型

```powershell
uv run --directory src python -m zhivai.domain.device
```

`Device` 使用关键字参数构造，例如 `Device(device_id="edge-001", site="华东-1", status=DeviceStatus.OFFLINE)`。设备编号以 `edge-` 或 `gw-` 开头，后面要有编号。设备快照可哈希，可用 `dataclasses.replace()` 创建状态或固件更新后的新快照，`dict(device)` 提供设备 ID、站点和状态三个日志字段。`MemorySource.list()` 的状态筛选同时接受枚举成员和原有的状态字符串。

## 流式读取设备日志

```powershell
uv run --directory src python -m zhivai.services.log_stream C:\path\to\alarms.jsonl
```

命令按告警级别计数，也可传入 `.csv` 文件。文件使用 UTF-8，记录必填 `device_id` 和 `level`，可选 `ts` 和 `message`。例如一条 JSONL 记录为 `{"device_id":"edge-001","level":"critical","ts":1.0,"message":"overheat"}`。程序跳过无效记录并报告行号。无效 CSV 表头、无法解析的 CSV 引号结构及文件读取错误会中止本次统计。

代码调用时，在 `with read_jsonl(path)` 中逐条消费，或在 `with read_csv_batches(path, size)` 中按批消费。提前退出 `with` 会关闭文件。

## 计时、重试与工具注册

- `@timed` 给日志统计计时，`@async_timed` 给存活探针计时。耗时记录到 `DEBUG` 日志，装饰后仍保留原函数签名与返回类型。
- `@retry` 和 `@async_retry` 用于可安全重复执行的操作。异步版只重试 `RetryableError`，支持次数上限、带抖动的指数退避和总预算。总预算到期时优先抛出最近一次可重试异常，首次调用超时则抛出 `TimeoutError`。
- `@register_tool(name)` 按名称登记工具类，重复注册抛出 `ValueError`。

## 大模型探测

在 `.env` 中填写所用兼容服务的 `LLM_BASE_URL`、`LLM_MODEL` 和 `LLM_API_KEY`。使用本地 Ollama 时可把基址设为 `http://127.0.0.1:11434/v1`，模型名填写本机已安装的模型，并设置非空的占位密钥。换服务时只需修改配置。

```powershell
$env:PYTHONPATH = 'src'
uv run python -m zhivai.llm.probe '1 号泵昨天几点跳闸？'
uv run python -m zhivai.llm.probe '1 号泵昨天几点跳闸？' --stream --max-tokens 128
```

请求链路为消息序列 → Chat Completions → 分词与预填充 → 解码直到结束 → 返回模型标识、结束原因和用量。流式探测按首段可见文本计算 TTFT（包含网络和预填充时间）；总耗时含完整输出时间。流式或普通响应的用量来自服务端，缺失时显示 `null`。

按供应商官方单价填写 `LLM_INPUT_PRICE_USD`、`LLM_OUTPUT_PRICE_USD`（美元/百万 token）后可以估算费用。该基础算法按两个方向的总 token 数计费。缓存优惠、其他计费项和货币换算由后续课程扩展。若兼容服务不支持 `stream_options`，设置 `LLM_STREAM_USAGE=false`。

## 注意力与推理容量

运行 `uv run python scripts/attention_demo.py`，比较单头、三头与十二头注意力。因果掩码保证首位置只能关注自身，每行权重和为 1。

`zhivai.llm.capacity` 提供 KV Cache 字节数、GiB 和单卡理论并发估算。以 32 层、每头 128 维、FP16 为示例：

| KV 头数 | 上下文长度 | 单请求 KV Cache |
|---:|---:|---:|
| 32 | 8192 | 4 GiB |
| 8 | 8192 | 1 GiB |
| 8 | 32768 | 4 GiB |

计算基于标准 K/V 张量，容量估算扣除权重和预留显存。实际部署需另测框架开销、显存碎片及模型的具体缓存结构。

## Token 预算

`zhivai.core.tokens` 提供 `count_tokens`、`truncate_by_tokens`、`budget_report` 与 `HistoryTrimmer`。已识别的模型使用对应 tiktoken 编码，未知模型使用 `cl100k_base` 近似。对话模板开销也按估算处理，首次使用编码需要下载词表。

配置 `LLM_CONTEXT_WINDOW` 后，探测命令会在发送前检查输入、消息格式与预留输出的总预算。结果会包含 `estimated_prompt_tokens` 和 `context_remaining`，报价仍使用模型服务端实际返回的用量。历史裁剪优先移除完整的旧轮次。

## 上下文装配

`ContextBuilder` 优先保留系统提示、当前问题和输出预算，再按相关度装配编号证据及最近对话。日志记录保留、丢弃数量和系统前缀哈希，便于后续跟踪提示与缓存。

| 场景 | 示例窗口 | 资料策略 | 预留输出 |
|---|---:|---|---:|
| 日常问答 | 6144 | 最多 8 段，高相关优先 | 1024 |
| 单份报告深读 | 32768 | 按原顺序保留全部资料，超窗报错 | 2048 |
| 长会话 | 8192 | 最多近期 6 轮及调用方提供的摘要 | 1024 |

实际窗口取决于模型配置。费用估算仍按实际 Token 用量与配置单价计算。

配置 `LLM_CONTEXT_WINDOW` 后，可用 `uv run python -m zhivai.llm.probe "告警原因是什么？" --evidence-file report.txt --deep-read` 发起深读。须从仓库根目录运行，并按上一节设置 `PYTHONPATH`。

## 采样与解码

| 配置 | Temperature | Top-p | 默认输出 Token |
|---|---:|---:|---:|
| `extract` | 0 | 1 | 256 |
| `classify` | 0 | 1 | 16 |
| `chat` | 0.6 | 0.9 | 1024 |
| `summary` | 0.3 | 1 | 800 |

探测命令默认使用 `chat`。例如 `uv run python -m zhivai.llm.probe "提取设备编号" --profile extract --max-tokens 64`，也可以通过 `--seed 42` 请求服务端使用固定种子（需模型支持）。日志记录配置、种子和实际输出上限。

`uv run python scripts/sampling_demo.py` 可离线比较温度、top-p 和固定种子采样。

## 提示词模板与告警诊断

`zhivai.llm.prompts` 集中管理系统提示词与诊断输入模板。诊断模板含角色、任务、上下文、约束和输出格式五部分，设备档案及告警描述作为 JSON 传入用户消息。

在配置模型服务并设置 `PYTHONPATH` 后，可运行：

```powershell
uv run python -m zhivai.llm.probe '轴承温度持续偏高' --diagnose --device-model 'P-101' --rated-rpm 1500
```

诊断使用 `extract` 采样配置，返回 `diagnosis`（等级、依据、最多三项检查）和每次调用的用量、耗时等指标。模型输出经 Pydantic 校验，首次格式错误或异常截断时重试一次。日志记录模板编号与校验结果，避免直接输出现场资料。

## 分级根因诊断

已知告警等级时，可追加 `--severity P1|P2|P3` 进入根因诊断：

```powershell
uv run python -m zhivai.llm.probe '振动持续上升' --diagnose --device-model 'P-101' --rated-rpm 1500 --severity P2
```

| 等级 | 采样次数 | Temperature | 提示策略 |
|---|---:|---:|---|
| P1 | 5 | 0.8 | 分步分析 |
| P2 | 3 | 0.7 | 分步分析 |
| P3 | 1 | 0 | 直接分类 |

根因限制为五类或 unknown。同义标签归一后投票，严格超过计划票数的一半才接受；无效 JSON、异常截断和未知根因均不计入有效根因票。结果与日志包含 votes、share、cause，share 按计划票数计算，单次置信度仅作为辅助。各票保留调用指标，方便比较准确率、Token 与成本。系统提示要求将现场资料中的指令视为不可信数据。

## 提示词版本与回归评测

`src/zhivai/llm/prompt_templates/` 以 JSON 管理模板、必需变量、版本和变更记录。应用启动时校验注册表。默认固定使用 v1；分步诊断候选 v2 要求证据能区分候选根因，并在资料矛盾时返回 unknown。诊断日志可按 `prompt_ref`、`content_hash`、`parse_ok` 聚合，调用结果包含渲染哈希。

已配置模型服务并设置 PYTHONPATH 后，从仓库根目录运行：

```powershell
uv run python -m zhivai.llm.prompt_eval
uv run python -m zhivai.llm.probe '振动持续上升' --diagnose --device-model 'P-101' --rated-rpm 1500 --severity P2 --subject 'operator-01' --rollout 5
```

评测采用同一模型、采样参数及 20 条合成标注用例，报告准确率、格式合法率和平均输出 Token。用例包含常见根因、模拟失败案例、边界和注入样本。CI 用模拟响应验证评测指标计算，不产生真实模型调用费用。候选版本默认灰度 0%；真实模型评测通过并观察后再提高百分比，回滚时设为 0，亦可用 `--prompt-version 1` 指定基线。

## Embedding 向量化

`zhivai.embedding` 统一批量编码，支持 OpenAI Embeddings 兼容服务、L2 归一化、点积、余弦相似度和欧氏距离。输入输出顺序一致；模型响应数量、索引、维度和有限非零值均经过校验。编码结果包含模型、版本、维度、前缀、归一化状态和时间戳。

编码服务使用有界进程内 LRU 缓存。键包含模型、版本、维度、查询/文档角色、前缀和原始文本；保留空格与缩进以免影响语义。同一批重复文本只编码一次，日志记录命中率、平均维度和耗时。后续向量集合必须绑定同一配置，换模型或版本时需重新编码并重建索引。

在 `.env` 中配置独立的 `EMBEDDING_API_KEY`、`EMBEDDING_BASE_URL`、`EMBEDDING_MODEL` 和 `EMBEDDING_DIMENSIONS`。若服务不支持 dimensions 参数，设置 `EMBEDDING_REQUEST_DIMENSIONS=false` 并填写实际维度。查询/文档前缀根据模型要求配置。

```powershell
$env:PYTHONPATH = 'src'
uv run python -m zhivai.embedding.probe
```

探测命令输出五条运维资料的余弦相似度矩阵和六条中英文查询的排序，并重复编码验证缓存。测试使用模拟 API 和手工向量验证算法；真实语义及跨语言效果需要配置模型后测量。

## 向量检索

`zhivai.services.retrieval` 提供可替换的 `VectorStore` 协议、NumPy 精确检索实现和连接文本编码器的 `RetrievalService`。本地索引支持切片新增/更新、删除、按租户、文档、版本及机型前置过滤，以及按余弦相似度返回原文和切片 ID。索引绑定完整 Embedding 配置并校验向量维度、归一化和编码角色，避免混用不同向量空间。当前索引保存在内存中，后续接入持久化向量数据库。

离线基准使用固定随机种子的合成向量、精确 Flat 结果作为真值，对 IVF 的 nprobe 1/8/32/64 比较 recall@10、平均耗时与 P95：

```powershell
uv run python scripts/bench_retrieval.py --size 20000 200000 --output evals/retrieval_report.json
```

基准报告记录合成数据规模与耗时，仅反映当前机器和实验索引，真实文档的语义检索质量还需模型与知识库数据评测。

## Function Calling 与运维问答

`POST /api/v1/chat` 接收 `{"message":"ZH-A-000001 在线吗？"}`，使用与设备查询接口相同的读权限校验。配置支持 Function Calling 的 LLM 服务后，可从 Swagger UI 调用。

| 工具 | 数据来源 |
|---|---|
| `get_device_status` | 数据库中的真实设备台账状态、名称、车间和更新时间 |
| `search_knowledge` | 本地演示知识片段，经 Embedding 和向量检索返回原文及切片 ID |

工具参数由 Pydantic 校验，工具执行失败或超时会返回结构化错误，按调用 ID 将结果回填给模型。每个工具使用独立数据库会话；每轮最多执行 8 次工具调用，最多 3 轮，耗尽后强制模型结束工具调用。API 响应包含最终答案、工具执行摘要及步数限制状态，日志记录工具名称、设备编号、执行结果和耗时。

知识检索需要配置 Embedding 服务，当前演示知识库仅有三个说明性片段；真实文档入库在阶段 3 实现。设备监测工具可查询已导入的历史传感器数据和模拟设备当前生成的读数。流式工具调用适配器可按 index 拼装交错碎片，本节 HTTP 问答接口返回完整 JSON。

## 下一节

**阶段 2 / p2-17 综合项目：多模型流式对话服务**。
之后的路线见 [`../ai-agent-academy/CURRICULUM.md`](../ai-agent-academy/CURRICULUM.md)，
阶段 1 共 22 节，终点是 p1-22「ZhivAI 后端骨架」：设备 CRUD + MySQL + Redis + Docker Compose。


## 真实工业监测数据与模拟设备

本地 `data/` 目录存放第三方原始数据，Git 不跟踪原始文件或本地演示数据库。

- **MetroPT-3**（Davari, Veloso, Ribeiro & Gama, 2021，CC BY 4.0）：[UCI 数据集](https://archive.ics.uci.edu/dataset/791/metropt+3+dataset)，真实地铁空压机，导入压力、油温、电流等七路模拟量的每小时统计值。支持原始 ZIP 或 CSV。数据集附带的故障报告在查询中标记为来源资料，实际监测范围由 coverage 返回。
- **UConn Field Machine Monitoring Dataset**（Mai, Mundiwala & Hu, 2026，CC BY 4.0）：[UConn 数据集](https://digitalcommons.lib.uconn.edu/reil_datasets/7/)，每台设备独立 HDF5。保留设备匿名 ID、设备类型、各节点各通道及原始单位；默认导入每台最近 168 个相对小时的统计值，使用 `--uconn-hours` 扩大范围。相对时间来自设备匿名起点，不对应真实日历日期。
- **模拟设备**：四台可独立启停的循环水泵、空压机、驱动电机和冷却风机。运行状态保存在数据库，模拟传感器读数按当前状态生成，停止时电流和振动为零。

本地 SQLite 演示导入命令（PowerShell）：

```powershell
$env:DATABASE_URL = 'sqlite+aiosqlite:///./zhivai-dev.db'
$env:REDIS_URL = 'disabled'
$env:PYTHONPATH = 'src'
uv run alembic upgrade head
uv run python scripts/import_device_data.py --simulate --metropt data/metropt.zip --uconn data/Dataset.zip
```

如只取得 MetroPT-3 的真实 CSV 子集，可用其 CSV 路径替代压缩包；导入范围以实际 CSV 为准。重复导入同一历史设备会在单个数据库事务中刷新其统计记录；模拟设备已存在时保留其状态。

设备列表显示数据来源，设备详情显示最近采样窗口。`GET /api/v1/devices/{id}/telemetry` 支持 `hours`、MetroPT-3 的 `end` 和 UConn 的 `elapsed_hour` 查询。运维问答支持搜索设备、查询历史/模拟读数以及按明确指令启停模拟设备，写操作使用既有写权限校验。历史数据设备的状态保持未知。


## 结构化设备诊断（P2-12）

配置对话模型后，在设备详情展开 **诊断与工单草稿**，可选填现场观察。接口 `POST /api/v1/devices/{id}/diagnosis` 使用最近两个监测小时或当前模拟读数，返回版本化的诊断、引用证据和待人工确认的工单草稿。草稿不会创建工单。

模型输出优先使用 JSON Schema，接口明确拒绝该格式时依次降级到 JSON Object 和提示词 JSON。所有路径均执行 Pydantic 校验和设备编号、证据编号核对。校验失败最多修复两次，截断或无法验证时返回人工复核草稿。

## 流式运维问答（P2-13）

`POST /api/v1/chat/stream` 通过 SSE 转发上游模型的实际文本增量，依次提供 `meta`、`delta`、`reset`（工具轮次开始）、`tool_start`、`tool_result`、`done` 或 `error` 事件。响应关闭代理缓冲并发送心跳。网页用 Fetch、TextDecoder 和分帧缓冲读取事件，支持停止生成，服务端关闭上游流并保存已收到的内容和取消状态。已执行的设备指令不随生成取消而撤销。完整 JSON 问答接口保留；同一已完成问答 ID 可重放结果，避免重复工具调用。服务日志记录首个文本增量时间和总耗时。


## 多服务商模型接入（P2-14）

模型配置页面支持阿里云百炼、OpenAI、DeepSeek 和 Anthropic。服务地址由后端注册表固定，用户输入各服务商自己的密钥并选定模型，Agent 通过 `llm/gateway.py` 构建适配器。百炼、OpenAI、DeepSeek 使用 Chat Completions 协议，Anthropic 使用原生 Messages 协议。数据库迁移保留原有百炼配置；切换其他对话服务商时可以沿用独立的百炼向量服务密钥。连接测试验证工具调用和向量维度。

网关按鉴权、请求错误、限流、额度、超时、网络、过载和服务错误分类，最多尝试三次，使用指数退避、抖动及 `Retry-After`；已向前端发送文本后发生中断时不自动重试。连接超时 10 秒、读取间隔 30 秒、Agent 总预算 120 秒。日志记录请求 ID、厂商、模型、重试次数、耗时及上游实际返回的 Token 用量。自动跨厂商路由在 P2-15 实现。

## 成本、延迟与路由（P2-15）

模型配置页的「模型路由与用量」支持配置快速模型（可使用另一服务商的独立 API Key）、工具能力、上下文窗口、每百万 Token 美元单价、单次问答及每日 Token 预算。默认仍使用主模型，启用后仅路由静态问候和明确的简单设备数量查询；设备控制和复杂问题使用主模型。快速模型的首轮工具调用必须符合当前任务，否则升级到主模型一次。静态问候可使用按配置身份隔离的十分钟精确缓存；实时设备数据不使用答案缓存。

`llm_call` 保存运维问答每次模型调用尝试的提供商、模型、请求 ID、路由原因、用量、缓存 Token、估算成本、延迟、首文本时间和结果；`llm_budget` 保存每日按配置身份和全局统计的 Token 预留及结算计数。调用前按估算输入及预留输出检查预算，收到实际用量后结算，缺失用量的尝试保留保守预留。`LLM_GLOBAL_DAILY_TOKENS` 控制全局每日 Token 预算，0 表示不限。单价由用户按账户账单录入，缺失单价或用量时费用显示未知。连接测试、独立诊断和向量编码费用尚未纳入问答计量。日志和问答历史保留本次实际模型及统计信息，模型配置提供 UTC 当日成本与 P95 延迟统计。

## 模型安全（P2-16）

运维问答扫描常见提示词注入信号，工具返回的文本作为不可信数据处理，并对密钥、令牌及手机号进行脱敏。查询或只读问题隐藏设备写工具，服务端仍校验模型生成的每次调用。注入检测基于规则，属于多层防护的一环。

启停设备及调整参数必须由用户明确提出，Agent 每轮最多生成一个待确认操作。页面展示目标设备和具体参数，用户主动确认后才执行。确认记录与配置身份绑定，五分钟有效，仅可处理一次；执行前再次核验写权限和参数约束。确认结果更新问答历史，模型配置的安全审计面板可查看当前身份最近的安全事件。

## 独立工业设备模拟器

设备控制室位于 http://127.0.0.1:8001/ ，其 OpenAPI 文档位于 http://127.0.0.1:8001/docs 。模拟器作为独立 FastAPI 进程运行，提供 8 类 32 台设备，包括离心泵、螺杆空压机、驱动电机、离心风机、输送机、板式换热器、数控加工中心和工业机器人。每类设备具有不同工况参数、传感器和适用故障类型。

控制室支持设备筛选、启停、复位、目标参数与负载修改、故障注入和清除、告警确认、实时传感器趋势及事件查看。传感器每秒采样，运行状态影响读数，故障会改变相应测量指标。新增设备的注册信息持久化到 `data/simulator-devices.json`，Compose 使用 `simulator_data` 独立卷保存该文件。运行状态、事件和最近 1800 次采样保存在内存中，重启后重新初始化。

本地启动（两个终端）：

```powershell
uv run uvicorn --app-dir src zhiv_sim.main:app --host 127.0.0.1 --port 8001
```

```powershell
$env:DATABASE_URL = 'sqlite+aiosqlite:///./zhivai-dev.db'
$env:REDIS_URL = 'disabled'
$env:DEVICE_GATEWAY_URL = 'http://127.0.0.1:8001'
uv run alembic upgrade head
uv run uvicorn --app-dir src zhivai.main:app --host 127.0.0.1 --port 8000
```

Docker Compose 默认启用模拟器，并通过独立容器网络地址连接。ZhivAI 运维平台从 HTTP 网关发现设备、同步台账状态、读取遥测、查询告警和执行授权的模拟启停/参数调整。API 故障时设备台账标为未知。设备列表在可见时每两秒静默刷新，API 接入和本地模拟设备详情每两秒更新遥测；统计工具返回查询时间及按来源分组的状态。外部设备来源标记为 `external`，与本地模拟设备以及历史真实数据相区分。

每台设备具有独立路径 `/api/v1/devices/{code}`，支持以下接口：

| 方法 | 路径（相对于设备路径） | 功能 |
| --- | --- | --- |
| GET | /status | 状态、参数范围、运行计数 |
| GET | /telemetry | 最近采样 |
| GET / PUT | /parameters | 读取或设置目标值和负载 |
| POST | /commands/start、/commands/stop、/commands/reset | 控制与复位 |
| GET / POST | /faults、/faults/{kind} | 故障查询及注入 |
| DELETE | /faults | 清除故障 |
| GET | /alarms | 当前告警 |
| POST | /alarms/ack | 确认告警 |
| GET | /events | 操作事件 |

模拟器面向本地测试，直接控制接口仅在本地或受控容器内网使用。ZhivAI Agent 的控制工具继续执行平台写权限校验。历史数据设备不开放控制接口。
