# scripts 说明

| 文件 | 用途 |
|---|---|
| `data_quality_check.py` | 统一 CLI：读取一个或多个 CSV，执行启发式质量初检，输出 JSON/Markdown 报告与退出码 |

## 约定

- 仅依赖 Python 3 标准库，不联网、不写回输入文件。
- 脚本路径参数（`--out-md` / `--out-json`）由调用方传入，脚本自身不依赖当前工作目录。
- 退出码：0 = 完成且未达 `--fail-on`；1 = 存在 ≥ `--fail-on` 的发现；2 = 参数/读取错误。

## 自测

在 Skill 根目录执行：

```bash
python -m unittest discover -s tests -p "test_*.py" -v
```
