---
name: experiment-data-quality
description: "对实验数据 CSV（多通道/时间序列）做质量初检：用启发式规则排查缺失值与空列、离群点（IQR/MAD/z-score）、量级与单位异常、传感器饱和削顶、时间戳乱序/重复/间隔异常、多通道长度与同步性、重复行与全零段，输出中文问题清单与 JSON/Markdown 报告；当用户要求检查实验数据、传感器 CSV 的数据质量、完整性、预处理前体检时使用。不触发于替代领域专家对异常数据的最终判定、数据清洗与修复本身、统计建模或机器学习调参、非 CSV 格式（Excel/图片/数据库）的直接检查。"
---

# 实验数据质量初检（experiment-data-quality）

对实验数据 CSV（单通道或多通道时间序列）做**预处理前的质量初检**：自动扫描常见数据质量问题，输出中文问题清单、结构化 JSON 与整体结论。

> 所有脚本仅用 Python 3 标准库（无 pandas/numpy 依赖），只读输入，不修改原始 CSV。
> 脚本与参考文件路径均相对本 Skill 目录（下文记作 `<skill_dir>`，即本 `SKILL.md` 所在目录）解析。
> **全部规则都是启发式初筛，不是判决。** 每条命中都要结合实验记录/仪器日志人工确认；未命中也不代表数据没有问题。

## 何时用 / 何时不用

| 场景 | 是否使用 |
|---|---|
| “帮我检查这份实验数据 CSV 有没有缺失、离群、时间戳问题” | 使用 |
| “传感器多通道数据采样是否均匀、通道是否对齐、有没有削顶” | 使用 |
| “建模/画图前先给数据做个质量体检” | 使用 |
| 判断某个异常值在物理上是否合理、是否该剔除 | 不使用（需领域专家判定，本 Skill 只提示） |
| 直接清洗/插值/修复数据、重写 CSV | 不使用（本 Skill 只读，不替代清洗流程） |
| 统计建模、机器学习调参、绘图 | 不使用 |
| Excel（.xlsx）、图片、数据库等非 CSV 数据 | 不使用（请先导出为 CSV） |

## 工作流

### 1. 确认输入与关键参数

先确认（用户已说明就直接继续，不要反问）：

- CSV 路径：一个或多个；首行必须是表头；
- 时间列：`--time-col <列名>` 指定；省略时自动识别 `time/timestamp/t/ts/date/datetime`（不区分大小写）；
- 采样频率：已知则传 `--fs <Hz>`，否则用时间戳中位间隔自动推断；
- 是否存在已知应非负的物理量列（电压/电流/功率/浓度等）；列名含常见物理量词会自动启发式识别，也可 `--nonnegative-cols col1,col2` 显式声明；
- 是否需要通道间相关异常检查（默认关闭，加 `--check-correlation`）。

### 2. 运行初检脚本

```bash
python "<skill_dir>/scripts/data_quality_check.py" data.csv \
  --out-md report.md --out-json report.json
```

多通道 / 多文件、带明确采样率：

```bash
python "<skill_dir>/scripts/data_quality_check.py" ch1.csv ch2.csv \
  --time-col time --fs 100 \
  --outlier-method all --check-correlation \
  --out-md report.md --out-json report.json
```

常用参数（完整参数见 `--help`）：

| 参数 | 默认 | 说明 |
|---|---|---|
| `--time-col NAME` | 自动识别 | 时间列名；指定后必须存在，否则报 error |
| `--fs FLOAT` | 自动推断 | 采样频率 Hz，用于期望采样间隔与 `FS_MISMATCH` |
| `--outlier-method iqr\|mad\|z\|all` | `iqr` | 离群点方法；`all` 三种都跑 |
| `--iqr-k` / `--mad-z` / `--z-thresh` | `1.5` / `3.5` / `3.0` | 离群阈值 |
| `--min-outlier-samples` | `8` | 有效样本少于此值跳过离群检查（防小样本误报） |
| `--missing-error-ratio` | `0.5` | 缺失占比达到该值时 `MISSING_VALUE` 升级为 error |
| `--zero-run` | `5` | 连续全零段长度阈值 |
| `--clip-min-repeat` / `--clip-min-ratio` | `5` / `0.05` | 削顶/饱和：边界值重复次数与占比下限 |
| `--gap-factor` / `--interval-tol` | `3.0` / `0.2` | 时间缺口倍数阈值 / 采样间隔允许相对偏差 |
| `--decade-jump-factor` / `--shift-block` | `10.0` / `10` | 量级突变倍数阈值 / 分块大小 |
| `--nonnegative-cols A,B` | 空 | 显式声明应非负的列 |
| `--check-correlation` | 关闭 | 启用通道间近乎完全相关检查（`--corr-thresh 0.999`） |
| `--max-rows` | `100000` | 每文件最多分析行数；`0` 不限制（注意内存） |
| `--json` | 关 | 标准输出打印 JSON 而不是 Markdown |
| `--out-json PATH` / `--out-md PATH` | 不写文件 | 写出 JSON / Markdown 报告 |
| `--quiet` | 关 | 不向标准输出打印正文（仍写文件与返回退出码） |
| `--fail-on error\|warn\|info\|never` | `error` | 退出码阈值：存在 ≥ 该严重度的问题返回 1；`never` 恒为 0 |

### 3. 读取结果与汇报

1. 先看**总体结论**（`summary.verdict` / `verdict_cn`）：`fail`（有 error）/ `attention`（仅有 warn/info）/ `pass`（未命中）。
2. 按严重度从高到低汇报问题：`error` → `warn` → `info`，每条给：规则 ID、列名、行号范围、描述、建议。
3. 必须说明这是**启发式初筛**，逐条需人工确认；不要替用户直接修改、删除或重写数据，除非用户明确要求。
4. 用户追问规则含义/阈值怎么调时，引用 `<skill_dir>/references/rules.md` 的对应条目。
5. 退出码与 JSON 字段含义见 `<skill_dir>/references/csv-conventions-and-exit-codes.md`。

### 4. 常见调参方向

- 数据本来就有真实阶跃/开关事件：调大 `--decade-jump-factor` 或 `--shift-block`，或忽略对应 `UNIT_SCALE_SHIFT`。
- 仪器量程只有少数几个离散档位：放宽 `--clip-min-repeat` / `--clip-min-ratio`，或忽略 `SATURATION`。
- 采样本身是事件驱动、间隔不规则：不要传 `--fs`，并适当放大 `--interval-tol` 或 `--gap-factor`。
- 需要更严格/更宽松的离群点：调整 `--iqr-k`、`--mad-z`、`--z-thresh`；小样本下 z-score 会自动抬高阈值。
- 缺失较严重但尚未到一半：调小 `--missing-error-ratio` 让占比更高的缺失直接升级为 error。

## 规则速览

| 维度 | 规则 ID | 默认严重度 |
|---|---|---|
| 文件/CSV | `CSV_EMPTY_FILE` `CSV_ENCODING` `CSV_PARSE_ERROR` `CSV_NO_HEADER` `CSV_ROW_WIDTH` / `CSV_DUP_HEADER` `CSV_NO_DATA` / `CSV_TRUNCATED` | error / warn / info |
| 缺失与空列 | `COL_EMPTY`(error)、`MISSING_VALUE`(warn，占比 ≥ 阈值升 error) | 见左 |
| 类型 | `COL_MIXED_TYPE` | info |
| 离群点 | `OUTLIER_IQR` `OUTLIER_MAD` `OUTLIER_Z` | warn |
| 单位/量级 | `UNIT_NEGATIVE` `UNIT_SCALE_SHIFT`、`COL_CONSTANT`、`SATURATION`、`ZERO_RUN` | warn |
| 时间戳 | `TIME_INVALID` `TIME_OUT_OF_ORDER` `TIME_DUPLICATE` `TIME_COL_NOT_FOUND` (error)；`TIME_GAP` `TIME_INTERVAL_ANOMALY` `FS_MISMATCH` (warn) | 见左 |
| 行/多通道 | `DUPLICATE_ROW` `CHANNEL_LENGTH_MISMATCH` `CHANNEL_DESYNC` `CHANNEL_CORRELATION` | warn |

每条规则的完整含义、依据、调参建议与误报风险见 `<skill_dir>/references/rules.md`。

## 输出格式

- **JSON**（`--json` / `--out-json`）：顶层包含 `schema`（`experiment-data-quality.report`）、`schema_version`、`tool`、`generated_at`、`parameters`、`summary`（文件数/行数/列数/各严重度计数/结论 `verdict` 与中文 `verdict_cn`）、`files`（每个文件的列概览与时间信息）、`findings`、`by_column`、`by_rule`、`disclaimer`。每条 finding 含 `rule_id`、`severity`、`category`、`file`、`column`、`rows`（压缩行号范围，如 `5-7,12`）、`row_count`、`message`、`suggestion`、`heuristic: true`，部分规则带 `detail`。
- **Markdown**（默认标准输出 / `--out-md`）：总体结论、文件概览、问题清单表、按列计数、检查参数、后续步骤与免责声明。
- 行号均为**数据行号（从 1 开始，不含表头）**。

## 退出码

| 退出码 | 含义 |
|---|---|
| `0` | 分析完成，且没有达到 `--fail-on` 阈值的发现（默认 `error`） |
| `1` | 分析完成，存在严重度 ≥ `--fail-on` 的发现 |
| `2` | 参数错误（如文件不存在、`--fs <= 0`、`--max-rows < 0`） |

## 限制与边界

- **纯标准库**实现，适合 CSV/TSV 文本表格；不做 Excel、数据库、二进制仪器格式解析。
- **大文件**：默认每个文件最多分析前 100000 行，超出时追加 `CSV_TRUNCATED`（info）并说明忽略行数；需要全量分析可调大 `--max-rows` 或设 0（内存占用随行数×列数增长）。当前实现是**整体载入后在内存中分析**，不是严格流式；超大文件建议先抽样或拆分。
- **启发式局限**：离群点/单位/饱和/量级规则都可能因真实物理过程误报，也可能漏报；小样本离群检查有样本数门槛；`--check-correlation` 默认关闭。
- **不判断业务对错**：不替代领域专家对异常数据的最终判定，也不判断实验设计是否合理。
- **只读**：脚本不写回输入 CSV；报告文件仅写入 `--out-md` / `--out-json` 指定路径。

## 参考文件

| 文件 | 用途 |
|---|---|
| `references/rules.md` | 全部规则 ID、含义、严重度、依据、调参建议、误报风险 |
| `references/csv-conventions-and-exit-codes.md` | CSV 输入约定、时间/缺失解析规则、JSON 字段、退出码 |
| `scripts/data_quality_check.py` | 统一 CLI：质量初检与报告生成 |
| `tests/` | 合成 CSV 标准库单元测试（`python -m unittest discover -s tests -v`） |
