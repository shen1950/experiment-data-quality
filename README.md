# experiment-data-quality — 实验数据质量初检 Skill

纯 Python 标准库实现的实验数据 CSV 质量初检工具：输入一个或多个 CSV（多通道/时间序列），自动扫描常见数据质量问题，输出中文问题清单、结构化 JSON 与整体结论。可独立作为 CLI 使用，也可作为玻尔/Agent Skill 加载。

> 所有规则均为**启发式初筛**，不是对数据对错的判决；每条命中都需要结合实验记录人工确认。脚本只读，不修改原始 CSV。

## 功能概览

| 维度 | 检查内容 | 规则 ID |
|---|---|---|
| 文件/CSV | 空文件、编码、解析错误、表头缺失/重复、行字段数不一致、仅表头、超行数截断 | `CSV_*` |
| 缺失 | 空列、缺失值（占比 ≥ 阈值升级 error） | `COL_EMPTY`、`MISSING_VALUE` |
| 类型 | 数值与文本混杂 | `COL_MIXED_TYPE` |
| 离群点 | IQR / MAD / z-score（可配，小样本自动保护） | `OUTLIER_IQR`、`OUTLIER_MAD`、`OUTLIER_Z` |
| 单位/量级 | 非负物理量列负值、十的幂/量级突变、恒定列 | `UNIT_NEGATIVE`、`UNIT_SCALE_SHIFT`、`COL_CONSTANT` |
| 传感器 | 饱和/削顶边界重复、连续全零段 | `SATURATION`、`ZERO_RUN` |
| 时间戳 | 无效、乱序、重复、缺时/缺口、间隔异常、采样率不符 | `TIME_*`、`FS_MISMATCH` |
| 行/多通道 | 重复行、通道长度不一致（文件内/跨文件）、时间轴不同步、近乎完全相关 | `DUPLICATE_ROW`、`CHANNEL_*` |

完整规则表见 `references/rules.md`。

## 安装

无需安装第三方依赖，Python 3.8+ 即可（开发实测 Python 3 最新版，纯标准库）。

- 作为 Skill：把整个 `experiment-data-quality/` 目录放到 Agent 的 skills 目录（例如 `~/.bohrium/skills/`，或按所用 Agent 的 skill 目录约定）。
- 作为命令行工具：直接运行 `scripts/data_quality_check.py`。

## 用法

```bash
# 基础：输出 Markdown 到标准输出
python scripts/data_quality_check.py data.csv

# 写出 Markdown + JSON 报告
python scripts/data_quality_check.py data.csv --out-md report.md --out-json report.json

# 多文件多通道 + 指定采样率 + 三种离群方法 + 相关检查
python scripts/data_quality_check.py ch1.csv ch2.csv \
  --time-col time --fs 100 --outlier-method all --check-correlation \
  --out-md report.md --out-json report.json

# 标准输出 JSON（供程序消费）
python scripts/data_quality_check.py data.csv --json --quiet --fail-on never
```

### 常用参数

| 参数 | 默认 | 说明 |
|---|---|---|
| `--time-col NAME` | 自动识别 | 时间列名（自动识别 `time/timestamp/t/ts/date/datetime`） |
| `--fs FLOAT` | 自动推断 | 采样频率 Hz |
| `--outlier-method iqr\|mad\|z\|all` | `iqr` | 离群点方法 |
| `--iqr-k` / `--mad-z` / `--z-thresh` | `1.5` / `3.5` / `3.0` | 离群阈值（z-score 在样本 <20 时自动抬高到至少 4.0） |
| `--min-outlier-samples` | `8` | 离群检查最少有效样本数 |
| `--missing-error-ratio` | `0.5` | 缺失占比达到该值升级为 error |
| `--zero-run` | `5` | 连续全零段长度阈值 |
| `--clip-min-repeat` / `--clip-min-ratio` | `5` / `0.05` | 削顶/饱和重复次数与占比下限 |
| `--gap-factor` / `--interval-tol` | `3.0` / `0.2` | 时间缺口倍数 / 间隔允许相对偏差 |
| `--decade-jump-factor` / `--shift-block` | `10.0` / `10` | 量级突变倍数 / 分块大小 |
| `--nonnegative-cols A,B` | 空 | 显式声明应非负的列 |
| `--check-correlation` / `--corr-thresh` / `--corr-min-samples` | 关 / `0.999` / `20` | 通道近乎完全相关检查 |
| `--max-rows` | `100000` | 每文件最多分析行数（`0` 不限制） |
| `--json` / `--out-json` / `--out-md` / `--quiet` | — | 输出控制 |
| `--fail-on error\|warn\|info\|never` | `error` | 退出码阈值 |

完整参数见 `python scripts/data_quality_check.py --help`。

### 退出码

| 退出码 | 含义 |
|---|---|
| `0` | 完成，且没有达到 `--fail-on` 阈值的发现 |
| `1` | 完成，存在严重度 ≥ `--fail-on` 的发现 |
| `2` | 参数或读取错误（文件不存在、非法参数） |

CSV 约定（缺失标记、时间格式、编码、行号定义）、JSON 字段与退出码细则见 `references/csv-conventions-and-exit-codes.md`。

## 输出示例（节选）

JSON 顶层：

```json
{
  "schema": "experiment-data-quality.report",
  "schema_version": "1.0",
  "summary": {
    "files": 1,
    "rows": 60,
    "columns": 3,
    "findings": {"error": 0, "warn": 4, "info": 0, "total": 4},
    "verdict": "attention",
    "verdict_cn": "需关注（仅 warn/info 级启发式提示，需人工确认）"
  },
  "findings": [
    {
      "rule_id": "OUTLIER_IQR",
      "severity": "warn",
      "column": "voltage_v",
      "rows": "31",
      "row_count": 1,
      "message": "IQR 法（k=1.5）标出 1 个疑似离群值：…",
      "suggestion": "先核对原始记录与实验事件；…",
      "heuristic": true
    }
  ]
}
```

Markdown 报告包含：总体结论、输入文件概览、问题清单表（严重度/规则/文件/列/行号/描述/建议）、按列计数、检查参数、后续步骤与免责声明。

## 测试

```bash
python -m unittest discover -s tests -p "test_*.py" -v
```

全部为离线单元测试，使用 `tempfile` 合成 CSV，覆盖：干净数据与 schema、缺失值/空列与阈值升级、三类离群点与小样本保护、离群阈值调参、时间戳乱序/重复/缺口/间隔异常/采样率不符/无效时间/ISO 时间、多通道长度不一致（文件内与跨文件）/同步性/相关性、恒定列、全零段、饱和削顶与二元列保护、负值启发式与显式声明、量级突变、重复行、畸形 CSV（行宽不一致/空文件/仅表头/无表头/重复表头/编码错误/GBK 读取）、`--fail-on` 与退出码、JSON/Markdown/quiet 输出、大文件截断等。

## 限制与边界

- **启发式非判决**：离群点、量级、饱和、相关等规则存在误报可能；小样本离群检查有样本数门槛；未命中不代表数据无问题。
- **纯标准库、CSV 限定**：不支持 Excel/数据库/二进制仪器格式；时间解析支持数值与 ISO 日期时间。
- **大文件**：默认每文件分析前 100000 行并报 `CSV_TRUNCATED`；实现为载入内存后按列分析（非严格流式），超大文件请先抽样或拆文件。
- **不替代领域专家**：不判断异常值在物理上是否合理，也不自动清洗/修复/删除数据。

## 许可

MIT，见 `LICENSE`。
