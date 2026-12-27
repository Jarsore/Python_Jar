# Watch Health（小米 Watch 6 健康数据记录与分析）

面向 **Xiaomi Watch 6 + Xiaomi / Android Phone（HyperOS / 小米运动健康）** 的家庭健康数据本地化记录、分析与可视化看板项目，覆盖：
- **睡眠**：总时长、深睡/浅睡/REM/清醒分期与睡眠评分
- **心率**：连续心率与每日静息心率趋势
- **血氧（SpO₂）**：全天/夜间血氧变化与低血氧（`< 95%`）提醒
- **压力（Stress）**：压力波动趋势与高压力占比统计
- **运动记录**：运动类型、时长、距离、热量、平均/最大心率与配速
- **家庭成员**：按人独立 SQLite 数据库文件保存手表数据、同步记录与病例
- **环境隔离**：真实数据（`data/real/`）与测试演示数据（`data/demo/`）分目录物理隔离，互不污染
- **病例记录**：就诊、病程、体检、用药及康复状态

## 项目结构

```text
├── docs/ROADMAP.md                  # 待开发功能与迭代计划（想做还没做的都记这里）
├── pyproject.toml                   # 项目依赖、可选 dashboard 依赖与 CLI 入口
├── .env.example                     # 本地环境配置模板（复制为 .env 使用）
├── data/                            # 本地 SQLite 数据库与原始数据（已忽略不提交 Git）
│   ├── real/                        # 真实数据环境（family.db + persons/person_<id>.db）
│   └── demo/                        # 测试演示环境（family.db + persons/person_<id>.db）
├── src/watch_health/
│   ├── config.py                    # 环境变量与 .env 配置加载
│   ├── models.py                    # 统一健康数据模型（时序采样、睡眠、运动、同步日志）
│   ├── storage/
│   │   ├── schema.py                # SQLite 表结构与唯一约束索引
│   │   └── repository.py            # 幂等 Upsert 写入与时间窗口查询
│   ├── ingest/
│   │   ├── base.py                  # 数据采集器抽象接口 BaseConnector
│   │   ├── demo.py                  # 14 天演示数据生成器
│   │   ├── ble_hr.py                # 蓝牙 BLE 心率广播（0x180D/0x2A37）扫描与实时接收
│   │   ├── xiaomi_export.py         # 小米隐私中心导出包（ZIP/CSV）解析器
│   │   ├── mi_crypto.py             # 纯 Python 小米通行证鉴权与 RC4-Drop1024 加密客户端
│   │   ├── mi_fitness_cloud.py      # 小米运动健康云端分页同步适配器（路线 B 自研）
│   │   ├── apple_health.py          # Apple Watch / Apple Health 扩展采集器预留占位
│   │   └── sync_service.py          # 增量游标同步与定时调度服务
│   ├── analytics/
│   │   └── summary.py               # 多维健康统计与异常阈值提醒
│   ├── dashboard/
│   │   ├── app.py                   # Streamlit + Plotly 本地网页看板
│   │   └── family_ui.py             # 家庭成员与病例记录界面
│   └── cli.py                       # 命令行入口（watch-health）
└── tests/                           # 单元测试
```

## 快速开始（支持 Windows 与 macOS）

需要 **Python 3.12+**。推荐使用 [`uv`](https://docs.astral.sh/uv/) 管理环境（Windows 与 macOS 命令完全一致，自动匹配 Python 3.12 并通过 `uv.lock` 保持双端依赖版本一致）：

```bash
# 安装全部依赖（核心 + 网页看板 + 蓝牙 + 测试）
uv sync --all-extras

# 如仅需部分功能，可按需安装：
# uv sync                    # 仅核心包（零第三方依赖）
# uv sync --extra dashboard  # + 本地网页看板（Streamlit + Plotly + Pandas）
# uv sync --extra ble        # + 蓝牙心率广播（bleak）
```

<details>
<summary>也可使用标准 <code>venv + pip</code> 安装（不依赖 uv）</summary>

**macOS / Linux：**
```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -e ".[dashboard,ble,dev]"
```

**Windows (PowerShell)：**
```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dashboard,ble,dev]"
```

</details>

### 常用命令

以下使用 `uv run`（Windows 和 macOS 通用；如使用传统 `venv`，分别替换为 `.venv/bin/watch-health` 或 `.\.venv\Scripts\watch-health.exe`）：

```bash
# 初始化本地 SQLite 数据库（默认 real 环境，存在旧版 data/health.db 时会自动无损拆分迁移）
uv run watch-health init-db

# 写入 14 天演示数据（默认写入独立测试环境 data/demo/，不污染真实数据）
uv run watch-health seed-demo --days 14
uv run watch-health --env demo summary --days 7

# 查看/管理真实环境的家庭成员与病例（可用 --person 指定成员，--env demo 切到测试环境）
uv run watch-health summary --days 7
uv run watch-health person-list
uv run watch-health person-add --name 妈妈 --relation parent --sex female
uv run watch-health --person 妈妈 record-add --title 感冒就诊 --date 2026-12-20 --diagnosis 上呼吸道感染
uv run watch-health --person 妈妈 record-list

# 导入小米账号隐私中心导出的 ZIP/CSV 或目录
uv run watch-health import-export data/raw/xiaomi_export.zip

# 启动本地网页看板（默认 http://localhost:8501）
uv run watch-health dashboard

# 扫描附近开启心率广播（0x180D）的蓝牙设备（加 --all 查看全部 BLE 设备）
uv run watch-health ble-scan

# 实时订阅手表心率广播并写入本地数据库（支持 --address / --name / --duration / --no-save）
uv run watch-health ble-hr
```

> **macOS 蓝牙提示**：首次运行 `ble-scan` / `ble-hr` 需在「系统设置 → 隐私与安全性 → 蓝牙」中授权所用终端；macOS 下设备地址显示为 CoreBluetooth UUID（而非 MAC 地址），可直接传入 `--address`。

### 定期自动同步（路线 B：纯 Python 自研小米云端拉取）

采用纯 Python 标准库实现小米通行证 `passToken → serviceToken / ssecurity` 鉴权与 `RC4-Drop1024` 加密签名，零外部桥接器依赖：

1. 在电脑浏览器登录 https://account.xiaomi.com/ → 按 `F12` → **Application → Cookies → `https://account.xiaomi.com`**，复制 `userId` 和 `passToken`（**切勿提交到 Git**）。
2. 在本机终端交互式登录（输入 `passToken` 时自动隐藏，仅缓存到已忽略的 `data/.mi_token.json`）：

```bash
uv run watch-health mi-login
```

3. 诊断连通性、清理演示数据并执行同步：

```bash
# 检查小米云端鉴权与 RC4 接口是否连通
uv run watch-health mi-doctor

# 清理演示数据（保留真实数据）
uv run watch-health clear-demo

# 单次增量同步（首次默认回溯 14 天，可用 --days 30 指定回溯天数）
uv run watch-health sync --source mi_fitness_cloud --days 14

# 按固定周期持续同步（也可交给 Windows 任务计划程序或 macOS launchd / cron 定时调用 sync）
uv run watch-health schedule --source mi_fitness_cloud --interval-minutes 120
```

## 运行测试

```bash
uv run pytest -v
# 或使用标准库 unittest：
uv run python -m unittest discover -s tests -v
```
