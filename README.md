# ZhivAI 智维 Agent · 后端

企业级智能运维 Agent 平台（Enterprise Intelligent Maintenance Agent Platform）。

> 这是**真正要建的系统**，学习计划在隔壁 [`../ai-agent-academy`](../ai-agent-academy)。
> 当前进度：**阶段 1 / p1-05 装饰器与函数式技巧**，已加入计时、重试与工具注册装饰器。

---

## 快速开始

```powershell
git clone https://github.com/Lucifer25880/Zhiv.git
cd Zhiv

uv sync                        # 1. 装依赖（含 dev 组）
Copy-Item .env.example .env    # 2. 生成本地配置
.\scripts\dev.ps1 dev          # 3. 起服务 → http://127.0.0.1:8000/docs
```

装了 `make` 的话等价于 `make install && make dev`。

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
│   ├── services/               # 业务逻辑（不依赖 HTTP）
│   └── repositories/           # 数据访问（只依赖 Session）
├── tests/                      # pytest：接口、配置、快速失败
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
| GET | `/docs` | Swagger UI |
| GET | `/openapi.json` | OpenAPI 文档 |

```bash
curl http://127.0.0.1:8000/api/v1/health/live
# {"status":"ok","app":"zhivai","version":"0.1.0","env":"dev","time":"..."}
```

---

## 配置

所有配置走环境变量，代码里没有任何硬编码密钥。

| 变量 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `DATABASE_URL` | ✅ | — | MySQL 连接串，缺失则**启动失败** |
| `REDIS_URL` | | `redis://127.0.0.1:6379/0` | 缓存 |
| `ENV` | | `dev` | `dev` / `test` / `prod` |
| `LLM_API_KEY` | | 空 | 阶段 2 起使用 |
| `LOG_LEVEL` | | `INFO` | |

`.env` 在 `.gitignore` 里，`.env.example` 才提交。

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

## 下一节

**p1-06 异常体系与错误分层** —— 让错误可定位、可分类、可安全表达。
之后的路线见 [`../ai-agent-academy/CURRICULUM.md`](../ai-agent-academy/CURRICULUM.md)，
阶段 1 共 22 节，终点是 p1-22「ZhivAI 后端骨架」：设备 CRUD + MySQL + Redis + Docker Compose。
