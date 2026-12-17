# 体检与测试记录（experiment-data-quality v1.0.0）

## 1. 单元测试

命令：`python -m unittest discover -s tests -p "test_*.py" -v`

- 结果：**61 项全部通过（OK）**，运行时间约 0.45 秒。
- 覆盖范围：干净数据与 JSON schema、缺失值/空列与阈值升级、IQR/MAD/z-score 离群点与小样本保护、各阈值调参、时间戳乱序/重复/缺口/间隔异常/采样率不符/无效时间/ISO 时间、显式与自动时间列、多通道长度不一致（文件内与跨文件）、多文件时间轴不同步、相关检查开关、恒定列、全零段、饱和削顶与二元列保护、负值启发式与显式声明、量级突变、重复行、畸形 CSV（行宽不一致/空文件/仅表头/空表头/重复表头/编码错误/GBK 读取）、`--fail-on` 与退出码、JSON/Markdown/quiet 输出、大文件截断、子进程入口退出码。

## 2. Skill 体检（scix-skill-lint）

### 2.1 工作副本（含 `_scratch/`、`output/`，`--run-tests`）

- 结论：**PASS**（error=0，warn=2，info=1）。
- warn 2 条均为 `CLOUD003`：目录含 `_scratch` 与 `output`（不应随包上传的本地目录；不进入云端 ZIP）。
- info 1 条为 `TEST001`（发现测试文件，默认不执行；本次显式 `--run-tests` 运行通过）。
- 脚本检查：`scripts/data_quality_check.py` 编译 ok、`--help` ok。

### 2.2 干净上云暂存包（`_scratch/cloud-stage/experiment-data-quality`，无 `_scratch`/`output`）

- 结论：**PASS**（error=0，warn=0，info=1，仅 `TEST001`）。
- 暂存包 ZIP：`experiment-data-quality.zip`，约 43 KB（远小于 20 MiB 上限），含 SKILL.md、README.md、LICENSE、scripts/、references/、tests/。
- frontmatter 仅 `name: experiment-data-quality` 与单行 `description`，含触发场景与非触发边界线索。
