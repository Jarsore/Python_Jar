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
│   │   ├── mi_fitness_cloud.py      # 小米运动健康云端定期同步适配器（第二阶段接入）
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

### 定期同步（第二阶段）

复制配置模板并填写本地配置（`.env` 与 `data/*.db` 均已加入 `.gitignore`，不会被提交到 Git）：

```powershell
Copy-Item .env.example .env
```

接入小米运动健康云端认证后，可通过以下方式实现定期同步：

```powershell
# 单次增量同步
.\.venv\Scripts\watch-health.exe sync --source mi_fitness_cloud

# 按 .env 中配置的间隔持续定期同步（也可交给 Windows 任务计划程序定时调用 sync）
.\.venv\Scripts\watch-health.exe schedule --source mi_fitness_cloud --interval-minutes 60
```

## 运行测试

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```
