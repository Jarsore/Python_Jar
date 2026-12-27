# Watch Health 开发路线图（待开发清单）

本文件记录**想做但还没开始做**的功能与改进，是后续开发的唯一待办来源。
已完成的功能请移到「已完成」或直接从待办中删除，具体用法见 [README](../README.md)。

## 使用约定

- 状态：`待规划` / `待开发` / `进行中` / `已完成`
- 优先级：`P0`（必须做）/ `P1`（应该做）/ `P2`（有空再做）
- 每条尽量写清：**做什么、为什么、涉及哪些模块**，方便以后直接开工
- 功能实现后：在「已完成」里保留一行记录，或直接删除

## 待开发

### 功能

| 编号 | 功能 | 说明 / 验收标准 | 涉及模块 | 优先级 | 状态 |
| --- | --- | --- | --- | --- | --- |
| F-001 | Apple Health 数据采集 | 实现 `AppleHealthConnector`，从 HealthKit 导入数据（当前为占位实现，会抛 `NotImplementedError`） | `ingest/apple_health.py` | P2 | 待规划 |
| F-002 | 血压 / 血管健康 | 确认小米云端接口或导出数据来源后启用预留模型字段与看板卡片 | `models.py`、`ingest/mi_fitness_cloud.py`、`dashboard/app.py` | P2 | 待规划 |
| F-003 | ECG 心电图 | 同上：确认数据来源后接入 | `models.py`、`ingest/`、`dashboard/` | P2 | 待规划 |
| F-004 | 睡眠 HRV / 体温 | 同上：确认数据来源后接入 | `models.py`、`ingest/`、`dashboard/` | P2 | 待规划 |
| F-005 | 病例图片上传 | 病例记录支持上传图片附件（如化验单、处方、病历照片），本地归档并在数据库记录附件元信息（无外键），支持在病例详情页预览、下载与删除 | `models.py`、`storage/schema.py`、`storage/repository.py`、`dashboard/family_ui.py`、`cli.py` | P1 | 待规划 |
| F-006 | 病例 PDF 上传 | 病例记录支持上传 PDF 附件（如体检报告、电子病历、检查报告），本地归档存储并在病例详情页支持预览、下载与删除，删除病例/成员时同步清理附件 | `models.py`、`storage/schema.py`、`storage/repository.py`、`dashboard/family_ui.py`、`cli.py` | P1 | 待规划 |
| F-007 | 病例图片文字识别（OCR） | 对上传的病例图片进行文字识别，保存识别结果并支持回填到病例的症状/诊断/用药/备注字段（支持按需安装可选 OCR 依赖） | `storage/`、`dashboard/family_ui.py`、`pyproject.toml` | P1 | 待规划 |

### 改进 / 技术债

| 编号 | 内容 | 说明 | 涉及模块 | 优先级 | 状态 |
| --- | --- | --- | --- | --- | --- |
| I-001 | （示例）补充看板性能优化 | 数据量变大后看板加载变慢 | `dashboard/app.py` | P1 | 待规划 |

### 想法 / 待定

> 还没想清楚需求的想法先记在这里，想清楚后再挪到上面的表格。

- （在此记录）

## 已完成

| 功能 | 完成说明 | 日期 |
| --- | --- | --- |
| （待补充） | | |
