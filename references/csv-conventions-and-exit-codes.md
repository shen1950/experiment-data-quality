# CSV 约定与退出码（experiment-data-quality v1.0）

## 1. CSV 输入约定

- **表头**：首行必须是表头（列名会去除首尾空白；空列名自动命名为 `列N`；重名列会被报告并改写为 `name#2` 以便引用）。
- **编码**：优先按 UTF-8（含 BOM，`utf-8-sig`）读取，失败后尝试 GB18030；都失败报 `CSV_ENCODING`。
- **空行**：完全空的行、或只有一个全空白字段的行会被忽略；行号以**数据行**计数（1 开始，不含表头与忽略的空行）。
- **字段宽度**：字段数少于表头时补空字符串、多于表头时截断多余字段，并报 `CSV_ROW_WIDTH`（error）。
- **缺失标记**（不区分大小写，去除首尾空白后完全匹配）：空字符串、`NA`、`N/A`、`NaN`、`null`、`none`、`-`、`--`、`?`。
- **数值列**：所有非缺失值都能解析为有限浮点数（`inf`/`nan` 文本不算数值）时视为数值列；全部缺失视为空列；既有数值又有文本视为混合类型（info，跳过数值检查）；全为文本视为文本列（不做数值检查）。布尔/分类文本列不参与数值统计。
- **时间列**：
  - `--time-col <列名>` 指定（区分大小写），列不存在报 `TIME_COL_NOT_FOUND`（error）；
  - 未指定时自动识别列名 `time`、`timestamp`、`t`、`ts`、`date`、`datetime`（不区分大小写）；也可通过 `--time-col` 覆盖自动识别；
  - 时间值支持浮点数/整数（单位任意，只要间隔可比，如秒、毫秒）与 ISO 日期时间（`YYYY-MM-DDTHH:MM:SS`、`YYYY-MM-DD HH:MM:SS`、带小数秒或 `Z`/时区偏移）；
  - 时间列不参与离群/饱和/零段/量级/负值检查。
- **采样间隔**：传 `--fs` 时期望间隔 = `1/fs`，同时检查 `FS_MISMATCH`；不传时用所有正时间差的中位数作为期望间隔（JSON 中 `time_info.inferred = true`）。
- **多通道 / 多文件**：
  - 同一 CSV 的多个数值通道共用同一时间列；各通道非缺失数量不同时报 `CHANNEL_LENGTH_MISMATCH`；
  - 传入多个 CSV 时按独立文件分析，再跨文件比较行数（`CHANNEL_LENGTH_MISMATCH`）与时间轴起点/采样间隔（`CHANNEL_DESYNC`）；跨文件类 finding 的 `file` 为 `<multiple>`，并在 `files` 字段列出相关文件名。
- **行号与范围**：finding 的 `rows` 为数据行号压缩串（如 `1-3,7,10-12`），`row_count` 为涉及行数；`detail` 中可能附带数值/区间信息。

## 2. 大文件与内存

- 默认每个文件最多分析前 `--max-rows 100000` 行数据；超出时截断并追加 `CSV_TRUNCATED`（info），忽略剩余行数写入描述。
- 当前实现为**整体载入内存后按列分析**（非严格流式）；内存占用约为 行数 × 列数 × 单值对象开销，超大文件请先抽样、切分或调小 `--max-rows`。
- `--max-rows 0` 表示不限制（谨慎使用）。

## 3. 输出 JSON 结构（schema `experiment-data-quality.report` v1.0）

| 字段 | 说明 |
|---|---|
| `schema` / `schema_version` | 固定为 `experiment-data-quality.report` / `1.0` |
| `tool` | `{name, version}` |
| `generated_at` | UTC 时间，ISO 8601（`YYYY-MM-DDTHH:MM:SSZ`） |
| `parameters` | 本次运行的全部阈值与开关 |
| `summary` | `files`、`rows`、`columns`、`findings{error,warn,info,total}`、`verdict`（`fail`/`attention`/`pass`）、`verdict_cn`、`conclusion` |
| `files[]` | 每文件 `path`、`row_count`、`raw_row_count`、`truncated`、`column_count`、`columns[]`（列名/缺失数/类型/最小最大均值等）、`numeric_channels`、`time_column`、`time_info` |
| `findings[]` | 每条含 `rule_id`、`severity`（`error`/`warn`/`info`）、`category`、`file`、`column`（文件级为 `null`）、`rows`、`row_count`、`message`、`suggestion`、`heuristic`（恒为 `true`，可选 `detail`、`files`） |
| `by_column` | `{文件名: {列名或"(文件级)": {error, warn, info}}}` |
| `by_rule` | `{规则ID: {count, error, warn, info, title}}` |
| `disclaimer` | 启发式免责声明 |

总体结论 `verdict` 判定：存在 `error` → `fail`；无 error 但有 `warn` → `attention`；仅 `info` 或无发现 → `pass`。

## 4. 退出码

| 退出码 | 含义 |
|---|---|
| `0` | 分析完成，且没有任何发现达到 `--fail-on` 阈值（默认 `error`） |
| `1` | 分析完成，存在严重度 ≥ `--fail-on` 的发现 |
| `2` | 参数/读取错误：CSV 文件不存在、`--fs <= 0`、`--max-rows < 0`、`--min-outlier-samples < 2`、文件读取失败 |

- `--fail-on` 取值：`error`（默认）、`warn`、`info`、`never`（恒返回 0）。
- 退出码与 `summary.verdict` 相互独立：例如 `--fail-on never` 时有 error 仍返回 0，但 `verdict` 仍为 `fail`。
- 空文件/编码错误等文件级 error 属于“分析完成并发现问题”，返回 1（不是 2）；只有无法启动分析或参数非法才返回 2。
