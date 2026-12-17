# STATUS — experiment-data-quality（实验数据质量初检 Skill）

## 目标

开发并发布「实验数据质量初检」Skill（规范名 `experiment-data-quality`）：输入一个或多个实验数据 CSV（多通道/时间序列），用纯 Python 标准库按启发式规则排查常见数据质量问题，输出中文问题清单、结构化 JSON 与整体结论；完成测试、Skill 体检、本机玻尔客户端安装、GitHub 公开仓库与玻尔云端发布。

## 当前状态

**已完成并发布。** 公开仓库：<https://github.com/shen1950/experiment-data-quality>（`main` 分支）；本机已安装到 `C:\Users\LENOVO\.bohrium\skills\experiment-data-quality` 并逐文件 sha256 校验一致；玻尔云端已发布 v1.0.0（Skill ID 2583），可见性 private → public 均成功。

## 已完成内容

- `SKILL.md`：frontmatter 仅 `name: experiment-data-quality` 与单行 `description`（含触发场景与非触发边界）；正文含何时用/不用、工作流（确认输入 → 运行脚本 → 读结果汇报 → 调参）、参数表、规则速览、输出格式、退出码、限制与边界、参考文件。
- `scripts/data_quality_check.py`（v1.0.0，纯标准库）：统一 CLI
  - 输入：一个或多个 CSV；`--time-col` 可选（自动识别 `time/timestamp/t/ts/date/datetime`）；`--fs` 或自动推断采样间隔。
  - 规则维度：CSV 结构（空文件/编码/解析/无表头/重复表头/行宽不一致/仅表头/截断）；缺失与空列（`COL_EMPTY`、`MISSING_VALUE` 按占比升级 error）；类型混杂；离群点（`OUTLIER_IQR`/`OUTLIER_MAD`/`OUTLIER_Z`，可配方法与阈值，有效样本 <8 跳过且 z-score 小样本阈值抬高）；单位/量级（`UNIT_NEGATIVE` 列名启发式或 `--nonnegative-cols`、`UNIT_SCALE_SHIFT` 分块中位比值、`COL_CONSTANT`）；传感器（`SATURATION` 边界值重复、`ZERO_RUN` 连续零段）；时间戳（`TIME_INVALID`/`TIME_OUT_OF_ORDER`/`TIME_DUPLICATE`/`TIME_COL_NOT_FOUND` 为 error；`TIME_GAP`/`TIME_INTERVAL_ANOMALY`/`FS_MISMATCH` 为 warn）；行与多通道（`DUPLICATE_ROW`、`CHANNEL_LENGTH_MISMATCH` 文件内/跨文件、`CHANNEL_DESYNC`、可选 `CHANNEL_CORRELATION`）。
  - 输出：JSON（`schema`/`schema_version`/`tool`/`generated_at`/`parameters`/`summary`/`files`/`findings`/`by_column`/`by_rule`/`disclaimer`）；Markdown 报告；总体结论 `verdict`（`fail`/`attention`/`pass`）与中文 `verdict_cn`；每条 finding 含规则 ID、严重度、类别、文件、列名、行号范围、行数、描述、建议、`heuristic: true`。
  - CLI 控制：`--json`、`--out-json`、`--out-md`、`--quiet`、`--fail-on error|warn|info|never`（默认 `error`）；退出码 0（完成且未达阈值）/1（存在 ≥ 阈值发现）/2（参数或读取错误）。
  - 大文件：默认每文件分析前 `--max-rows 100000` 行，超出追加 `CSV_TRUNCATED`（info）；实现为载入内存后按列分析（非严格流式），文档已写明。
- `references/rules.md`：32 条规则表（ID/含义/默认严重度/依据/调参建议/误报风险）+ 阈值与误报控制速查。
- `references/csv-conventions-and-exit-codes.md`：CSV 输入约定（表头、编码 utf-8-sig→gb18030、缺失标记、时间格式、行号定义、多文件口径）、大文件说明、JSON 字段、退出码。
- `tests/test_data_quality_check.py`：61 项标准库 unittest（全部用临时目录合成 CSV，离线）。
- `README.md`（中文）、`LICENSE`（MIT）、`.gitignore`、`.wsproject`（`keep_in_root: ["SKILL.md"]`）、`scripts/README.md`。
- `output/`：`lint-summary.md`、`smoke_report.md/.json`、`cloud/publish-receipt.md` 与 9 份云端回执 JSON、`github-repo-receipt.json`。

## 验证结果

- 单元测试：`python -m unittest discover -s tests -p "test_*.py" -v` → **61 tests OK**（约 0.45s）。
- Skill 体检（scix-skill-lint）：
  - 工作副本 `--run-tests`：**error=0 / warn=2 / info=1**，两条 warn 均为 `CLOUD003`（目录含 `_scratch` 与 `output`，不进入云端包），info 为 `TEST001`；脚本编译 ok、`--help` ok。
  - 干净暂存包 `_scratch/cloud-stage/experiment-data-quality`：**error=0 / warn=0 / info=1（仅 TEST001）**；ZIP 约 43 KB。
- 本机安装：`C:\Users\LENOVO\.bohrium\skills\experiment-data-quality\`（8 个文件：SKILL.md、README.md、LICENSE、scripts/README.md、scripts/data_quality_check.py、references/rules.md、references/csv-conventions-and-exit-codes.md、tests/test_data_quality_check.py）；与工作副本逐文件 SHA-256 比对 **0 处不一致**；用安装副本从项目外工作目录跑 `_scratch/smoke.csv` 退出码 0，报告写入 `output/smoke_report.*`（4 条 warn：1 条 `COL_CONSTANT` + 3 种离群方法各 1 条）。
- GitHub：API 创建公开仓库 `shen1950/experiment-data-quality`（201），`git push -u origin main` 成功；本地仓库使用 noreply 邮箱提交。
- 玻尔云：查重 `bohr skills list` 769 项无同名；ZIP 链路 preflight → commit --yes（首次未带 `--yes` 返回 409 CONFIRMATION_REQUIRED，补 `--yes` 成功）→ draft get（revision 1）→ publish-check（publishable=true，7 文件，totalSizeBytes=120868）→ draft publish → visibility private → visibility public 均 ok。版本 ID `skillver_X1gbaJ2BQOTyN_i--MijkGX-`（1.0.0）；`versions list` 中 `skill.visibility="public"`；`detail` 中 `scixVisible=false`。

## 已知坑 / 限制

- 所有规则是启发式初筛，可能误报/漏报；每条 finding 标注 `heuristic: true`，需人工确认。`--check-correlation` 默认关闭。
- 时间解析支持数值与 ISO 日期时间；列名含常见物理量词会自动做非负启发式，可用 `--nonnegative-cols` 增删，但温度、差分等可负量不应套用。
- 非严格流式：超大数据集的 `--max-rows` 只能截断而非流式计算；`--max-rows 0` 全量载入需自行评估内存。
- `.bohrium` 为 C 盘真实目录（非 Junction）；本次只按授权在 `skills/` 下新建 `experiment-data-quality`，未改动 `.bohrium` 其他目录或其他点目录。
- `scixVisible`（科学空间展示）为平台侧独立开关，CLI 未提供设置入口，需用户在网页端确认是否开启。

## 待用户事项

- 可在玻尔网页端（agent.bohrium.com/skills）确认 `experiment-data-quality` 是否需要在科学空间展示（当前 `scixVisible=false`）；如需在客户端发现，新安装 Skill 可能需下一轮对话重新扫描。
- 若希望 README 或描述调整措辞、增加示例数据，可在工作副本修改后重打包并更新云端版本。
