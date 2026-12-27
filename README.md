# Watch Health（小米 Watch 6 健康数据记录与分析）

面向 **Xiaomi Watch 6 + Xiaomi / Android Phone（HyperOS / 小米运动健康）** 的个人健康数据本地化记录、分析与可视化看板项目，覆盖：
- **睡眠**：总时长、深睡/浅睡/REM/清醒分期与睡眠评分
- **心率**：连续心率与每日静息心率趋势
- **血氧（SpO₂）**：全天/夜间血氧变化与低血氧（`< 95%`）提醒
- **压力（Stress）**：压力波动趋势与高压力占比统计
- **运动记录**：运动类型、时长、距离、热量、平均/最大心率与配速

## 项目结构

```text
├── pyproject.toml                   # 项目依赖、可选 dashboard 依赖与 CLI 入口
├── .env.example                     # 本地环境配置模板（复制为 .env 使用）
├── data/                            # 本地 SQLite 数据库与原始数据（已忽略不提交 Git）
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
│   │   └── app.py                   # Streamlit + Plotly 本地网页看板
│   └── cli.py                       # 命令行入口（watch-health）
└── tests/                           # 单元测试
```

## 快速开始

需要 **Python 3.12+**。在项目根目录执行：

```powershell
# 1. 创建虚拟环境（如已有 .venv 可跳过）
python -m venv .venv

# 2. 安装核心包（零第三方依赖，可跑通入库、导入、分析、测试）
.\.venv\Scripts\python.exe -m pip install -e .

# 3. 安装本地网页看板依赖（Streamlit + Plotly + Pandas）
.\.venv\Scripts\python.exe -m pip install -e ".[dashboard]"

# 4. 安装蓝牙心率广播依赖（可选，用于实时读取手表心率广播）
.\.venv\Scripts\python.exe -m pip install -e ".[ble]"
```

### 常用命令

```powershell
# 初始化本地 SQLite 数据库（默认 data/health.db）
.\.venv\Scripts\watch-health.exe init-db

# 写入 14 天演示数据，快速体验分析与看板
.\.venv\Scripts\watch-health.exe seed-demo --days 14

# 查看最近 7 天终端健康摘要
.\.venv\Scripts\watch-health.exe summary --days 7

# 导入小米账号隐私中心导出的 ZIP/CSV 或目录
.\.venv\Scripts\watch-health.exe import-export .\data\raw\xiaomi_export.zip

# 启动本地网页看板（默认 http://localhost:8501）
.\.venv\Scripts\watch-health.exe dashboard

# 扫描附近开启心率广播（0x180D）的蓝牙设备（加 --all 查看全部 BLE 设备）
.\.venv\Scripts\watch-health.exe ble-scan

# 实时订阅手表心率广播并写入本地数据库（支持 --address / --name / --duration / --no-save）
.\.venv\Scripts\watch-health.exe ble-hr
```

### 定期自动同步（路线 B：纯 Python 自研小米云端拉取）

采用纯 Python 标准库实现小米通行证 `passToken → serviceToken / ssecurity` 鉴权与 `RC4-Drop1024` 加密签名，零外部桥接器依赖：

1. 在电脑浏览器登录 https://account.xiaomi.com/ → 按 `F12` → **Application → Cookies → `https://account.xiaomi.com`**，复制 `userId` 和 `passToken`（**切勿提交到 Git**）。
2. 在本机终端交互式登录（输入 `passToken` 时自动隐藏，仅缓存到已忽略的 `data/.mi_token.json`）：

```powershell
.\.venv\Scripts\watch-health.exe mi-login
```

3. 诊断连通性、清理演示数据并执行同步：

```powershell
# 检查小米云端鉴权与 RC4 接口是否连通
.\.venv\Scripts\watch-health.exe mi-doctor

# 清理演示数据（保留真实数据）
.\.venv\Scripts\watch-health.exe clear-demo

# 单次增量同步（首次默认回溯 14 天，可用 --days 30 指定回溯天数）
.\.venv\Scripts\watch-health.exe sync --source mi_fitness_cloud --days 14

# 按固定周期持续同步（也可交给 Windows 任务计划程序每 2 小时调用一次 sync）
.\.venv\Scripts\watch-health.exe schedule --source mi_fitness_cloud --interval-minutes 120
```

## 运行测试

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```
