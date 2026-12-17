# 实验数据质量初检报告

- 工具：experiment-data-quality 1.0.0（schema experiment-data-quality.report v1.0）
- 生成时间（UTC）：2026-12-17T18:44:10Z
- **总体结论**：需关注（仅 warn/info 级启发式提示，需人工确认）
- 概览：1 个文件 / 60 行数据 / 3 列；问题计数 error 0 / warn 4 / info 0

> 说明：本报告全部条目为**启发式初筛提示**，不是对数据对错的判决；未命中不代表数据无问题，命中也不代表数据一定错误。

## 输入文件概览

| 文件 | 行数 | 列数 | 数值通道 | 时间列 | 期望采样间隔 | 采样率(Hz) | 时间推断 |
|---|---:|---:|---|---|---:|---:|---|
| `_scratch/smoke.csv` | 60 | 3 | voltage_v, bad_const | time | 0.1 | 10 | --fs 指定 |

## 问题清单

| 严重度 | 规则 | 文件 | 列 | 行号 | 描述 | 建议 |
|---|---|---|---|---|---|---|
| warn | COL_CONSTANT | `_scratch/smoke.csv` | bad_const | 1-60 | 整列恒定为 5（60 个有效值全部相同）。 | 确认传感器/通道是否工作、变量是否真的不变；若为占位符或单位换算错误请修正或删除该列。 |
| warn | OUTLIER_IQR | `_scratch/smoke.csv` | voltage_v | 31 | IQR 法（k=1.5）标出 1 个疑似离群值：Q1=0.99285，Q3=1.00745，正常范围 [0.97095, 1.02935]；示例：第31行=99。 | 先核对原始记录与实验事件；若为真实极端响应请保留，若为录入/测量错误再修正或标注剔除。 |
| warn | OUTLIER_MAD | `_scratch/smoke.csv` | voltage_v | 31 | MAD 法（阈值 3.5）标出 1 个疑似离群值：中位数=1.0013，MAD=0.0073；示例：第31行=99。 | MAD 对极端值更稳健；请结合实验记录确认这些点是真实变化还是异常。 |
| warn | OUTLIER_Z | `_scratch/smoke.csv` | voltage_v | 31 | z-score 法（阈值 3）标出 1 个疑似离群值：均值=2.63355，标准差=12.6517；示例：第31行=99。 | z-score 受样本量影响大，小样本已自动提高阈值；请人工确认是否为真实极端值。 |

## 按列问题计数

### `_scratch/smoke.csv`

| 列 | error | warn | info |
|---|---:|---:|---:|
| bad_const | 0 | 1 | 0 |
| voltage_v | 0 | 3 | 0 |

## 检查参数

| 参数 | 取值 |
|---|---|
| time_col | （自动） |
| fs | 10.0 |
| outlier_method | all |
| iqr_k | 1.5 |
| mad_z | 3.5 |
| z_thresh | 3.0 |
| min_outlier_samples | 8 |
| missing_error_ratio | 0.5 |
| zero_run | 5 |
| clip_min_repeat | 5 |
| clip_min_ratio | 0.05 |
| gap_factor | 3.0 |
| interval_tol | 0.2 |
| decade_jump_factor | 10.0 |
| shift_block | 10 |
| nonnegative_cols | [] |
| check_correlation | False |
| corr_thresh | 0.999 |
| corr_min_samples | 20 |
| max_rows | 100000 |
| fail_on | error |

## 后续步骤与免责声明

1. 先处理 error 级问题（空列、时间乱序/重复、CSV 损坏等），它们会直接影响后续分析。
2. 逐条核对 warn 级提示与实验记录、仪器日志，再决定保留、修正或剔除，不要仅凭规则直接删数据。
3. 规则依据、调参建议与误报风险见 `references/rules.md`；CSV 约定与退出码见 `references/csv-conventions-and-exit-codes.md`。
