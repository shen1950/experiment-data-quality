#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""experiment-data-quality: 实验数据 CSV 质量初检（纯标准库、启发式、只读）。

用法示例：
    python scripts/data_quality_check.py data.csv --out-md report.md --out-json report.json
    python scripts/data_quality_check.py ch1.csv ch2.csv --time-col time --fs 100 --json
    python scripts/data_quality_check.py data.csv --outlier-method all --fail-on warn

退出码：0 = 完成且未达 --fail-on 阈值；1 = 存在达到阈值的问题；2 = 参数或读取错误。
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import math
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

TOOL_NAME = "experiment-data-quality"
TOOL_VERSION = "1.0.0"
SCHEMA_NAME = "experiment-data-quality.report"
SCHEMA_VERSION = "1.0"

SEVERITY_RANK = {"info": 1, "warn": 2, "error": 3}
FAIL_ON_CHOICES = ("error", "warn", "info", "never")

MISSING_TOKENS = {"", "na", "n/a", "nan", "null", "none", "-", "--", "?"}
TIME_COL_NAMES = {"time", "timestamp", "t", "ts", "date", "datetime"}

# 规则表：ID -> (默认严重度, 分类, 标题, 依据)
RULES: Dict[str, Tuple[str, str, str, str]] = {
    "CSV_EMPTY_FILE": ("error", "file", "空文件", "文件无任何有效内容，无法组织成 CSV 表。"),
    "CSV_ENCODING": ("error", "file", "编码无法识别", "文件既不是 UTF-8 也不是 GB18030，无法读取文本。"),
    "CSV_PARSE_ERROR": ("error", "file", "CSV 解析失败", "`csv.reader(strict=True)` 报错（引号未闭合等）。"),
    "CSV_NO_HEADER": ("error", "file", "缺少表头", "首行为空或不存在列名，CSV 约定要求首行为表头。"),
    "CSV_DUP_HEADER": ("warn", "file", "重复列名", "表头存在重名列，后续按列分析会产生歧义。"),
    "CSV_ROW_WIDTH": ("error", "file", "行字段数与表头不一致", "某行字段数 != 表头列数，通常是逗号/引号/换行损坏。"),
    "CSV_NO_DATA": ("warn", "file", "只有表头无数据行", "没有可分析的数据记录。"),
    "CSV_TRUNCATED": ("info", "file", "行数超过分析上限已截断", "为避免内存耗尽，只分析前 --max-rows 行。"),
    "COL_EMPTY": ("error", "missing", "空列", "该列没有任何非缺失值（全空/全缺失标记）。"),
    "MISSING_VALUE": ("warn", "missing", "存在缺失值", "缺失标记或空单元格比例超过 0（占比 ≥ --missing-error-ratio 时升级为 error）。"),
    "COL_MIXED_TYPE": ("info", "type", "数值与文本混杂", "该列既有可解析数值又有非数值文本，未做数值统计。"),
    "COL_CONSTANT": ("warn", "magnitude", "整列恒定", "所有非缺失值相同，可能是常量占位、信号未变化或接线/配置问题。"),
    "OUTLIER_IQR": ("warn", "outlier", "IQR 离群点", "落在 Q1-k·IQR ~ Q3+k·IQR 之外（默认 k=1.5）。"),
    "OUTLIER_MAD": ("warn", "outlier", "MAD 离群点", "修正 z 分数 |0.6745·(x-中位数)/MAD| > 阈值（默认 3.5）。"),
    "OUTLIER_Z": ("warn", "outlier", "z-score 离群点", "|x-均值|/样本标准差 > 阈值（默认 3.0，样本 <20 时抬高到 4.0）。"),
    "UNIT_NEGATIVE": ("warn", "unit", "非负物理量列出现负值", "列名启发式判定为应非负，或由 --nonnegative-cols 显式声明。"),
    "UNIT_SCALE_SHIFT": ("warn", "unit", "量级/量纲突变", "相邻分块的中位绝对值之比 ≥ 阈值（默认 10 倍），疑似单位切换或量级异常。"),
    "SATURATION": ("warn", "sensor", "疑似传感器饱和/削顶", "列的最小值或最大值重复出现次数过多，疑似削顶、卡死或分辨率不足。"),
    "TIME_INVALID": ("error", "time", "时间戳为空或无法解析", "时间列为缺失标记或既非数值也非 ISO 日期时间。"),
    "TIME_OUT_OF_ORDER": ("error", "time", "时间戳乱序", "当前时间小于上一有效时间。"),
    "TIME_DUPLICATE": ("error", "time", "时间戳重复", "同一时间戳出现多次。"),
    "TIME_GAP": ("warn", "time", "时间缺口/缺时", "相邻时间差 ≥ --gap-factor × 期望采样间隔，疑似丢点或少采。"),
    "TIME_INTERVAL_ANOMALY": ("warn", "time", "采样间隔异常", "相邻时间差相对期望间隔偏差超过 --interval-tol。"),
    "FS_MISMATCH": ("warn", "time", "采样频率与 --fs 不符", "由时间戳中位间隔换算的频率与声明的 --fs 偏差超过 --interval-tol。"),
    "TIME_COL_NOT_FOUND": ("error", "time", "--time-col 指定的列不存在", "使用 --time-col 时该列必须在表头中出现。"),
    "DUPLICATE_ROW": ("warn", "row", "重复行", "整行（所有列）内容完全相同，疑似重复采集或复制粘贴。"),
    "ZERO_RUN": ("warn", "sensor", "连续全零段", "非恒定列出现连续 >= --zero-run 个 0，疑似掉线、断流或占位补零。"),
    "CHANNEL_LENGTH_MISMATCH": ("warn", "channel", "通道长度不一致", "同一文件内各通道有效值数量不同，或多文件行数不同。"),
    "CHANNEL_DESYNC": ("warn", "channel", "多文件时间轴不同步", "多文件起始时间或采样间隔不一致。"),
    "CHANNEL_CORRELATION": ("warn", "channel", "通道间近乎完全相关", "仅在 --check-correlation 时启用：|Pearson r| ≥ --corr-thresh，疑似通道复制或串扰。"),
}

NONNEG_HINTS = re.compile(
    r"(?i)(?:volt|current|amper|watt|power|energ|capacit|charge|resist|ohm|lux|"
    r"illumin|brightness|intensit|concentrat|count|duration|speed|velocit|flow|"
    r"freq|frequen|mass|weight|volume|length|height|width|area|dose|absorb|"
    r"turbid|conductiv|压力|电压|电流|功率|能量|容量|电阻|浓度|强度|计数|时长|速度|流量|频率)"
)


def enable_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def make_finding(
    rule_id: str,
    severity: Optional,
    file: str,
    column: Optional[str],
    rows: Sequence[int],
    message: str,
    suggestion: Optional[str] = None,
    row_text: Optional[str] = None,
    extra: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    meta = RULES.get(rule_id, ("warn", "other", rule_id, ""))
    sev = severity or meta[0]
    row_list = sorted(set(int(r) for r in rows))
    finding: Dict[str, Any] = {
        "rule_id": rule_id,
        "severity": sev,
        "category": meta[1],
        "file": file,
        "column": column,
        "rows": row_text if row_text is not None else format_rows(row_list),
        "row_count": len(row_list),
        "message": message,
        "suggestion": suggestion or "请结合实验记录与原始数据人工确认，勿仅凭本提示直接删改数据。",
        "heuristic": True,
    }
    if extra:
        finding.update(extra)
    return finding


def format_rows(rows: Sequence[int]) -> str:
    if not rows:
        return ""
    vals = sorted(set(int(r) for r in rows))
    parts: List[str] = []
    start = prev = vals[0]
    for v in vals[1:]:
        if v == prev + 1:
            prev = v
            continue
        parts.append(str(start) if start == prev else f"{start}-{prev}")
        start = prev = v
    parts.append(str(start) if start == prev else f"{start}-{prev}")
    return ",".join(parts)


def fmt_num(v: float) -> str:
    if v is None:
        return "NA"
    if math.isfinite(v) and abs(v - round(v)) < 1e-12 and abs(v) < 1e15:
        return str(int(round(v)))
    return f"{v:.6g}"


def parse_number_token(text: str) -> Optional[float]:
    s = text.strip()
    if s.lower() in MISSING_TOKENS:
        return None
    try:
        v = float(s)
    except ValueError:
        return None
    if not math.isfinite(v):
        return None
    return v


def parse_time_token(text: str) -> Optional[float]:
    s = text.strip()
    if s.lower() in MISSING_TOKENS:
        return None
    v = parse_number_token(s)
    if v is not None:
        return v
    iso = s
    if iso.endswith(("Z", "z")):
        iso = iso[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(iso)
    except ValueError:
        return None
    try:
        return dt.timestamp()
    except (OverflowError, OSError, ValueError):
        return None


def quantile(sorted_vals: Sequence[float], q: float) -> float:
    n = len(sorted_vals)
    if n == 0:
        raise ValueError("empty")
    if n == 1:
        return float(sorted_vals[0])
    h = (n - 1) * q
    lo = int(math.floor(h))
    hi = int(math.ceil(h))
    if lo == hi:
        return float(sorted_vals[lo])
    return sorted_vals[lo] + (h - lo) * (sorted_vals[hi] - sorted_vals[lo])


def median(vals: Sequence[float]) -> float:
    s = sorted(vals)
    n = len(s)
    if n == 0:
        raise ValueError("empty")
    if n % 2 == 1:
        return float(s[n // 2])
    return (s[n // 2 - 1] + s[n // 2]) / 2.0


# ---------------------------------------------------------------------------
# CSV 读取
# ---------------------------------------------------------------------------
def load_csv(path: Path, display_name: str, max_rows: int, findings: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise RuntimeError(f"无法读取文件 {display_name}：{exc.__class__.__name__}") from exc
    if not raw.strip():
        findings.append(make_finding(
            "CSV_EMPTY_FILE", None, display_name, None, [],
            "文件为空或只包含空白，没有可解析的 CSV 内容。",
            row_text="",
        ))
        return None
    text: Optional[str] = None
    for enc in ("utf-8-sig", "gb18030"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        findings.append(make_finding(
            "CSV_ENCODING", None, display_name, None, [],
            "文件无法按 UTF-8 或 GB18030 解码，疑似二进制或损坏文件。",
            row_text="",
        ))
        return None
    try:
        reader = csv.reader(io.StringIO(text), strict=True)
        raw_rows = [
            r for r in reader
            if len(r) > 0 and not (len(r) == 1 and r[0].strip() == "")
        ]
    except csv.Error as exc:
        findings.append(make_finding(
            "CSV_PARSE_ERROR", None, display_name, None, [],
            f"CSV 解析失败：{exc}",
            row_text="",
        ))
        return None
    if not raw_rows:
        findings.append(make_finding(
            "CSV_EMPTY_FILE", None, display_name, None, [],
            "文件没有非空行。",
            row_text="",
        ))
        return None
    header = [h.strip() for h in raw_rows[0]]
    if not any(header):
        findings.append(make_finding(
            "CSV_NO_HEADER", None, display_name, None, [],
            "首行没有可见列名，无法识别表头。",
            row_text="",
        ))
        return None
    labels: List[str] = []
    seen: Dict[str, int] = {}
    dup_cols: List[str] = []
    for idx, name in enumerate(header):
        base = name if name else f"列{idx + 1}"
        if base in seen:
            seen[base] += 1
            dup_cols.append(base)
            labels.append(f"{base}#{seen[base]}")
        else:
            seen[base] = 1
            labels.append(base)
    if dup_cols:
        uniq = sorted(set(dup_cols))
        findings.append(make_finding(
            "CSV_DUP_HEADER", None, display_name, None, [],
            "表头存在重复列名：" + "、".join(uniq) + "，后续按列引用已加 #序号 区分。",
            row_text="",
        ))
    data_raw = raw_rows[1:]
    width = len(labels)
    bad_rows: List[int] = []
    rows: List[List[str]] = []
    for i, r in enumerate(data_raw, 1):
        if len(r) != width:
            bad_rows.append(i)
            if len(r) < width:
                r = list(r) + [""] * (width - len(r))
            else:
                r = list(r[:width])
        rows.append([c.strip() for c in r])
    if bad_rows:
        counts: Dict[int, int] = {}
        for r in data_raw:
            counts[len(r)] = counts.get(len(r), 0) + 1
        detail = "，".join(f"{k} 列×{v} 行" for k, v in sorted(counts.items()))
        findings.append(make_finding(
            "CSV_ROW_WIDTH", None, display_name, None, bad_rows,
            f"{len(bad_rows)} 行字段数与表头（{width} 列）不一致（实际分布：{detail}），已按表头宽度补齐/截断后继续分析。",
        ))
    if not data_raw:
        findings.append(make_finding(
            "CSV_NO_DATA", None, display_name, None, [],
            "文件只有表头，没有数据行。",
            row_text="",
        ))
    truncated = False
    if max_rows > 0 and len(rows) > max_rows:
        truncated = True
        omitted = len(rows) - max_rows
        rows = rows[:max_rows]
        findings.append(make_finding(
            "CSV_TRUNCATED", None, display_name, None, [],
            f"数据行数超过 --max-rows={max_rows}，本次仅分析前 {max_rows} 行，忽略其余 {omitted} 行。",
            suggestion="如需全量分析请调大 --max-rows（0 表示不限制，注意内存）。",
            row_text="",
        ))
    return {
        "path": display_name,
        "labels": labels,
        "rows": rows,
        "truncated": truncated,
        "raw_row_count": len(data_raw),
    }


# ---------------------------------------------------------------------------
# 单文件检查
# ---------------------------------------------------------------------------
def detect_time_col(labels: Sequence[str], explicit: Optional[str]) -> Tuple[Optional[int], Optional[Dict[str, Any]]]:
    if explicit is not None:
        for i, name in enumerate(labels):
            if name == explicit:
                return i, None
        return None, make_finding(
            "TIME_COL_NOT_FOUND", None, "", None, [],
            f"--time-col 指定的列 `{explicit}` 不存在（现有列：{', '.join(labels)}），已跳过时间相关检查。",
            row_text="",
        )
    for i, name in enumerate(labels):
        if name.lower() in TIME_COL_NAMES:
            return i, None
    return None, None


def analyse_file(
    loaded: Dict[str, Any],
    args: argparse.Namespace,
    nonneg_explicit: set,
    findings: List[Dict[str, Any]],
) -> Dict[str, Any]:
    display = loaded["path"]
    labels: List[str] = loaded["labels"]
    rows: List[List[str]] = loaded["rows"]
    n_rows = len(rows)
    start_len = len(findings)

    time_idx, tc_finding = detect_time_col(labels, args.time_col)
    if tc_finding is not None:
        tc_finding["file"] = display
        findings.append(tc_finding)
    time_label = labels[time_idx] if time_idx is not None else None

    col_summaries: List[Dict[str, Any]] = []
    numeric_cols: List[Dict[str, Any]] = []
    for ci, label in enumerate(labels):
        raw_vals = [row[ci] for row in rows]
        missing_rows: List[int] = []
        numeric_pairs: List[Tuple[int, float]] = []
        nonnumeric_rows: List[int] = []
        for ri, raw_v in enumerate(raw_vals, 1):
            if raw_v.strip().lower() in MISSING_TOKENS:
                missing_rows.append(ri)
                continue
            v = parse_number_token(raw_v)
            if v is None:
                nonnumeric_rows.append(ri)
            else:
                numeric_pairs.append((ri, v))
        is_time = (ci == time_idx)
        is_numeric = (len(nonnumeric_rows) == 0 and len(numeric_pairs) > 0)
        csum: Dict[str, Any] = {
            "name": label,
            "non_missing": len(raw_vals) - len(missing_rows),
            "missing": len(missing_rows),
            "numeric": is_numeric,
            "is_time_column": is_time,
        }
        if n_rows > 0 and len(numeric_pairs) > 0:
            vals = [v for _r, v in numeric_pairs]
            csum["min"] = min(vals)
            csum["max"] = max(vals)
            csum["mean"] = sum(vals) / len(vals)
        if is_time:
            csum["column_kind"] = "time"
        elif is_numeric:
            csum["column_kind"] = "numeric"
            numeric_cols.append({"label": label, "pairs": numeric_pairs, "missing_rows": missing_rows})
        elif len(nonnumeric_rows) and len(numeric_pairs):
            csum["column_kind"] = "mixed"
        elif missing_rows and not numeric_pairs and not nonnumeric_rows:
            csum["column_kind"] = "empty"
        else:
            csum["column_kind"] = "text"
        col_summaries.append(csum)

        # 缺失 / 空列
        if n_rows > 0:
            miss_n = len(missing_rows)
            if miss_n == n_rows:
                findings.append(make_finding(
                    "COL_EMPTY", None, display, label, [],
                    "整列没有任何有效值（全部为缺失标记或空单元格），无法用于分析。",
                ))
            elif miss_n > 0:
                ratio = miss_n / n_rows
                sev = "error" if ratio >= args.missing_error_ratio else "warn"
                findings.append(make_finding(
                    "MISSING_VALUE", sev, display, label, missing_rows,
                    f"存在 {miss_n} 个缺失值，占 {ratio * 100:.1f}%（缺失标记：空值/NA/N/A/NaN/null/none/-/--/?）。",
                    suggestion=(
                        "确认缺失是仪器掉点还是记录遗漏；占比高时先补齐或说明，再决定是否插值/剔除，勿直接当 0 处理。"
                        if sev == "error" else
                        "确认这些缺失是未采集还是未记录；插值或删除前请说明依据。"
                    ),
                ))
        if len(nonnumeric_rows) and len(numeric_pairs) and not is_time:
            findings.append(make_finding(
                "COL_MIXED_TYPE", None, display, label, nonnumeric_rows[:50],
                f"该列有 {len(numeric_pairs)} 个数值和 {len(nonnumeric_rows)} 个非数值文本，"
                "疑似单位混写、真假或空值标记不规范，已跳过该列数值统计。",
                suggestion="检查非数值内容是否应为缺失标记或可解析数值；混合类型列通常说明编码或录入格式不一致。",
                row_text=format_rows(nonnumeric_rows[:50]),
            ))
        if is_time or not is_numeric or n_rows == 0:
            continue

        pairs = numeric_pairs
        vals = [v for _r, v in pairs]
        n_valid = len(vals)
        uniq_vals = set(vals)

        # 恒定列
        if n_valid >= 2 and len(uniq_vals) == 1:
            v0 = vals[0]
            findings.append(make_finding(
                "COL_CONSTANT", None, display, label, [p[0] for p in pairs],
                f"整列恒定为 {fmt_num(v0)}（{n_valid} 个有效值全部相同）。",
                suggestion="确认传感器/通道是否工作、变量是否真的不变；若为占位符或单位换算错误请修正或删除该列。",
                row_text=format_rows([p[0] for p in pairs]),
                extra={"detail": {"value": v0, "count": n_valid}},
            ))

        # 负值（非负物理量列）
        nonneg_hint = label.lower() in nonneg_explicit or bool(NONNEG_HINTS.search(label))
        if nonneg_hint:
            neg = [(r, v) for r, v in pairs if v < 0]
            if neg:
                findings.append(make_finding(
                    "UNIT_NEGATIVE", None, display, label, [r for r, _v in neg[:50]],
                    f"列名启发式判定为非负物理量，但有 {len(neg)} 个负值（最小 {fmt_num(min(v for _r, v in neg))}），"
                    "疑似符号/零点/单位写错或数据损坏。",
                    suggestion="确认该量是否允许负值（如偏移、差分、温度等）；若不允许，检查单位、符号与传感器零点。",
                    row_text=format_rows([r for r, _v in neg]),
                    extra={"detail": {"count": len(neg), "min": min(v for _r, v in neg), "hint": "column_name|explicit"}},
                ))

        if n_valid >= 2 and len(uniq_vals) > 1:
            # 离群点
            if n_valid >= args.min_outlier_samples:
                methods = ["iqr", "mad", "z"] if args.outlier_method == "all" else [args.outlier_method]
                if "iqr" in methods:
                    s = sorted(vals)
                    q1 = quantile(s, 0.25)
                    q3 = quantile(s, 0.75)
                    iqr = q3 - q1
                    if iqr > 0:
                        lo = q1 - args.iqr_k * iqr
                        hi = q3 + args.iqr_k * iqr
                        out = [(r, v) for r, v in pairs if v < lo or v > hi]
                        if out:
                            findings.append(make_finding(
                                "OUTLIER_IQR", None, display, label, [r for r, _v in out[:100]],
                                f"IQR 法（k={args.iqr_k:g}）标出 {len(out)} 个疑似离群值："
                                f"Q1={fmt_num(q1)}，Q3={fmt_num(q3)}，正常范围 [{fmt_num(lo)}, {fmt_num(hi)}]；"
                                f"示例：" + "、".join(f"第{r}行={fmt_num(v)}" for r, v in out[:5]) + "。",
                                suggestion="先核对原始记录与实验事件；若为真实极端响应请保留，若为录入/测量错误再修正或标注剔除。",
                                row_text=format_rows([r for r, _v in out]),
                                extra={"detail": {"q1": q1, "q3": q3, "lo": lo, "hi": hi, "k": args.iqr_k, "values": [v for _r, v in out[:5]]}},
                            ))
                if "mad" in methods:
                    med = median(vals)
                    devs = sorted(abs(v - med) for v in vals)
                    mad = median(devs)
                    if mad > 0:
                        out = [(r, v) for r, v in pairs if abs(0.6745 * (v - med) / mad) > args.mad_z]
                        if out:
                            findings.append(make_finding(
                                "OUTLIER_MAD", None, display, label, [r for r, _v in out[:100]],
                                f"MAD 法（阈值 {args.mad_z:g}）标出 {len(out)} 个疑似离群值："
                                f"中位数={fmt_num(med)}，MAD={fmt_num(mad)}；"
                                f"示例：" + "、".join(f"第{r}行={fmt_num(v)}" for r, v in out[:5]) + "。",
                                suggestion="MAD 对极端值更稳健；请结合实验记录确认这些点是真实变化还是异常。",
                                row_text=format_rows([r for r, _v in out]),
                                extra={"detail": {"median": med, "mad": mad, "threshold": args.mad_z, "values": [v for _r, v in out[:5]]}},
                            ))
                if "z" in methods:
                    mean = sum(vals) / n_valid
                    var = sum((v - mean) ** 2 for v in vals) / (n_valid - 1)
                    std = math.sqrt(var)
                    if std > 0:
                        z_eff = max(args.z_thresh, 4.0) if n_valid < 20 else args.z_thresh
                        out = [(r, v) for r, v in pairs if abs(v - mean) / std > z_eff]
                        if out:
                            findings.append(make_finding(
                                "OUTLIER_Z", None, display, label, [r for r, _v in out[:100]],
                                f"z-score 法（阈值 {z_eff:g}）标出 {len(out)} 个疑似离群值："
                                f"均值={fmt_num(mean)}，标准差={fmt_num(std)}；"
                                f"示例：" + "、".join(f"第{r}行={fmt_num(v)}" for r, v in out[:5]) + "。",
                                suggestion="z-score 受样本量影响大，小样本已自动提高阈值；请人工确认是否为真实极端值。",
                                row_text=format_rows([r for r, _v in out]),
                                extra={"detail": {"mean": mean, "std": std, "threshold": z_eff, "values": [v for _r, v in out[:5]]}},
                            ))

            # 传感器饱和 / 削顶
            if len(uniq_vals) >= 3:
                vmin = min(vals)
                vmax = max(vals)
                repeat_threshold = max(args.clip_min_repeat, int(math.ceil(args.clip_min_ratio * n_valid)))
                if vmin != vmax:
                    for boundary, edge, bname in ((vmax, "max", "最大值"), (vmin, "min", "最小值")):
                        hits = [r for r, v in pairs if v == boundary]
                        if len(hits) >= repeat_threshold:
                            findings.append(make_finding(
                                "SATURATION", None, display, label, hits[:100],
                                f"{bname} {fmt_num(boundary)} 重复出现 {len(hits)} 次（占有效值 {len(hits) / n_valid * 100:.1f}%，"
                                f"阈值 {repeat_threshold} 次），疑似传感器饱和/削顶、量程卡死或分辨率不足。",
                                suggestion="检查量程、增益、ADC 位数与探头是否触顶；若确为饱和，建议剔除或改用更高量程复测。",
                                row_text=format_rows(hits),
                                extra={"detail": {"edge": edge, "value": boundary, "count": len(hits), "ratio": len(hits) / n_valid}},
                            ))

            # 连续全零段
            runs: List[Tuple[int, int]] = []
            run_start: Optional[int] = None
            prev_row = -10
            for r, v in pairs:
                if v == 0.0 and r == prev_row + 1:
                    if run_start is None:
                        run_start = r
                else:
                    if run_start is not None and prev_row - run_start + 1 >= args.zero_run:
                        runs.append((run_start, prev_row))
                    run_start = r if v == 0.0 else None
                prev_row = r
            if run_start is not None and prev_row - run_start + 1 >= args.zero_run:
                runs.append((run_start, prev_row))
            if runs:
                run_rows: List[int] = []
                for a, b in runs:
                    run_rows.extend(range(a, b + 1))
                detail = "、".join(f"第{a}-{b}行（{b - a + 1} 个）" for a, b in runs[:5])
                findings.append(make_finding(
                    "ZERO_RUN", None, display, label, run_rows,
                    f"出现 {len(runs)} 段连续零值（每段 ≥ {args.zero_run} 个）：{detail}，疑似掉线/断流/占位补零。",
                    suggestion="确认该时段是否真的为零（如关机、断流），并与采样日志对照；占位补零应标记为缺失。",
                    extra={"detail": {"runs": [[a, b] for a, b in runs[:20]]}},
                ))

            # 量级/量纲突变
            block = max(2, args.shift_block)
            if n_valid >= block * 2:
                blocks: List[Tuple[List[int], float]] = []
                for b0 in range(0, n_valid - block + 1, block):
                    chunk = pairs[b0:b0 + block]
                    blocks.append(([r for r, _v in chunk], median([abs(v) for _r, v in chunk])))
                log_factor = math.log10(args.decade_jump_factor) if args.decade_jump_factor > 1 else 1.0
                for bi in range(len(blocks) - 1):
                    rows_a, med_a = blocks[bi]
                    rows_b, med_b = blocks[bi + 1]
                    if med_a <= 0 or med_b <= 0:
                        continue
                    ratio = med_b / med_a
                    log_ratio = math.log10(ratio)
                    if abs(log_ratio) >= log_factor:
                        k = int(round(log_ratio))
                        near_pow = abs(log_ratio - k) <= 0.15
                        pow_note = f"，约等于 10^{k} 倍（疑似单位/量纲切换）" if near_pow and k != 0 else ""
                        findings.append(make_finding(
                            "UNIT_SCALE_SHIFT", None, display, label, rows_a + rows_b,
                            f"第{rows_a[0]}-{rows_a[-1]}行中位绝对值 {fmt_num(med_a)} → "
                            f"第{rows_b[0]}-{rows_b[-1]}行中位绝对值 {fmt_num(med_b)}，变化 {ratio:.4g} 倍{pow_note}。",
                            suggestion="核对该处是否发生单位换算、量程切换或传感器更换；若非预期，视为量级异常分段处理。",
                            extra={"detail": {"ratio": ratio, "block_a": [rows_a[0], rows_a[-1]], "block_b": [rows_b[0], rows_b[-1]]}},
                        ))

    # 时间检查
    time_info: Optional[Dict[str, Any]] = None
    if time_idx is not None and n_rows > 0:
        t_rows: List[int] = []
        t_vals: List[float] = []
        invalid_rows: List[int] = []
        for ri, row in enumerate(rows, 1):
            tv = parse_time_token(row[time_idx])
            if tv is None:
                invalid_rows.append(ri)
            else:
                t_rows.append(ri)
                t_vals.append(tv)
        if invalid_rows:
            findings.append(make_finding(
                "TIME_INVALID", None, display, time_label, invalid_rows[:100],
                f"时间列有 {len(invalid_rows)} 个空值或无法解析的值（支持数值与 ISO 日期时间）。",
                suggestion="修正时间格式或缺失时间戳；确认时间列与数据行未错位。",
                row_text=format_rows(invalid_rows),
            ))
        seen_t: Dict[float, int] = {}
        dup_rows: List[int] = []
        dup_msgs: List[str] = []
        for r, t in zip(t_rows, t_vals):
            if t in seen_t:
                dup_rows.append(r)
                if len(dup_msgs) < 5:
                    dup_msgs.append(f"第{seen_t[t]}行与第{r}行={fmt_num(t)}")
            else:
                seen_t[t] = r
        if dup_rows:
            findings.append(make_finding(
                "TIME_DUPLICATE", None, display, time_label, dup_rows,
                f"发现 {len(dup_rows)} 个重复时间戳，例如：" + "、".join(dup_msgs) + "。",
                suggestion="确认是否重复采集或合并数据造成重复；重复时间点通常需要去重或说明保留规则。",
                extra={"detail": {"duplicate_count": len(dup_rows)}},
            ))
        ooo_rows: List[int] = []
        ooo_msgs: List[str] = []
        scale = max((abs(x) for x in t_vals), default=1.0) or 1.0
        eps = 1e-12 * scale
        for i in range(1, len(t_vals)):
            d = t_vals[i] - t_vals[i - 1]
            if d < -eps:
                ooo_rows.append(t_rows[i])
                if len(ooo_msgs) < 5:
                    ooo_msgs.append(f"第{t_rows[i]}行({fmt_num(t_vals[i])}) < 第{t_rows[i - 1]}行({fmt_num(t_vals[i - 1])})")
        if ooo_rows:
            findings.append(make_finding(
                "TIME_OUT_OF_ORDER", None, display, time_label, ooo_rows,
                f"时间戳出现 {len(ooo_rows)} 处倒序，例如：" + "、".join(ooo_msgs) + "。",
                suggestion="检查数据拼接顺序、时区/夏令时切换或多设备合并；按时间排序前请确认乱序原因。",
                extra={"detail": {"count": len(ooo_rows)}},
            ))
        pos_diffs: List[Tuple[int, int, float]] = []
        for i in range(1, len(t_vals)):
            d = t_vals[i] - t_vals[i - 1]
            if d > eps:
                pos_diffs.append((t_rows[i - 1], t_rows[i], d))
        if pos_diffs:
            median_dt = median([d for _a, _b, d in pos_diffs])
            expected = (1.0 / args.fs) if args.fs else median_dt
            gap_rows: List[int] = []
            gap_notes: List[str] = []
            anomaly_rows: List[int] = []
            anomaly_notes: List[str] = []
            for ra, rb, d in pos_diffs:
                if expected > 0 and d >= expected * args.gap_factor:
                    gap_rows.append(rb)
                    if len(gap_notes) < 5:
                        gap_notes.append(f"第{ra}→{rb}行 dt={fmt_num(d)}（约 {d / expected:.1f} 个间隔）")
                elif expected > 0 and abs(d - expected) / expected > args.interval_tol:
                    anomaly_rows.append(rb)
                    if len(anomaly_notes) < 5:
                        anomaly_notes.append(f"第{ra}→{rb}行 dt={fmt_num(d)}")
            if gap_rows:
                findings.append(make_finding(
                    "TIME_GAP", None, display, time_label, gap_rows,
                    f"发现 {len(gap_rows)} 处时间缺口（dt ≥ {args.gap_factor:g}×期望间隔 {fmt_num(expected)}）："
                    + "、".join(gap_notes) + "，疑似缺失时间点/丢帧。",
                    suggestion="确认是否丢包/暂停采集/漏记录；在重采样或建模前需明确缺时段的处理方式。",
                    extra={"detail": {"expected_interval": expected, "count": len(gap_rows)}},
                ))
            if anomaly_rows:
                findings.append(make_finding(
                    "TIME_INTERVAL_ANOMALY", None, display, time_label, anomaly_rows,
                    f"发现 {len(anomaly_rows)} 处采样间隔偏离期望 {fmt_num(expected)} 超过 {args.interval_tol * 100:.0f}%（"
                    + "、".join(anomaly_notes) + "）。",
                    suggestion="确认时钟抖动、事件触发采样还是丢点；均间隔假设不成立时请改用真实时间戳分析。",
                    extra={"detail": {"expected_interval": expected, "tolerance": args.interval_tol, "count": len(anomaly_rows)}},
                ))
            if args.fs:
                observed_fs = 1.0 / median_dt if median_dt > 0 else float("nan")
                if median_dt > 0 and abs(observed_fs - args.fs) / args.fs > args.interval_tol:
                    findings.append(make_finding(
                        "FS_MISMATCH", None, display, time_label, [],
                        f"声明 --fs={args.fs:g} Hz（期望 dt={fmt_num(1.0 / args.fs)}），但时间戳中位间隔为 {fmt_num(median_dt)}，"
                        f"折合 {fmt_num(observed_fs)} Hz，偏差 {abs(observed_fs - args.fs) / args.fs * 100:.1f}%。",
                        suggestion="核对采样频率设置与时间戳单位（秒/毫秒/微秒）；二者不符会让频率相关分析全部偏移。",
                        row_text="",
                        extra={"detail": {"declared_fs": args.fs, "observed_fs": observed_fs, "median_dt": median_dt}},
                    ))
            time_info = {
                "column": time_label,
                "expected_interval": expected,
                "inferred": args.fs is None,
                "sampling_rate_hz": (1.0 / expected) if expected > 0 else None,
                "start": t_vals[0],
                "end": t_vals[-1],
                "median_dt": median_dt,
                "valid_times": t_vals,
                "rows": t_rows,
            }

    # 重复行
    if n_rows >= 2:
        groups: Dict[Tuple[str, ...], List[int]] = {}
        for ri, row in enumerate(rows, 1):
            groups.setdefault(tuple(c.strip() for c in row), []).append(ri)
        dup_groups = [(rlist, key) for key, rlist in groups.items() if len(rlist) > 1]
        if dup_groups:
            all_rows = sorted(r for rlist, _k in dup_groups for r in rlist)
            examples = []
            for rlist, _key in dup_groups[:5]:
                examples.append("第" + "、".join(str(x) for x in rlist) + "行")
            findings.append(make_finding(
                "DUPLICATE_ROW", None, display, None, all_rows,
                f"发现 {len(dup_groups)} 组完全相同的行（涉及 {len(all_rows)} 行），例如：" + "；".join(examples) + "。",
                suggestion="确认是重复采集/复制粘贴还是合法重复记录；重复行会影响统计量与相关性。",
                extra={"detail": {"groups": [rlist[:20] for rlist, _k in dup_groups[:20]], "group_count": len(dup_groups)}},
            ))

    # 单文件内通道长度不一致
    if len(numeric_cols) >= 2:
        counts = {c["label"]: len(c["pairs"]) for c in numeric_cols}
        if len(set(counts.values())) > 1:
            detail = "、".join(f"{k}={v}" for k, v in counts.items())
            findings.append(make_finding(
                "CHANNEL_LENGTH_MISMATCH", None, display, None, [],
                f"各通道有效值数量不一致（{detail}），可能部分通道丢点/缺采或记录长度不同。",
                suggestion="核对各通道对齐关系；多通道分析前需决定按时间对齐、截断还是插值。",
                row_text="",
                extra={"detail": {"channel_valid_counts": counts}},
            ))

    # 通道间相关异常（可选）
    if args.check_correlation and len(numeric_cols) >= 2:
        for i in range(len(numeric_cols)):
            for j in range(i + 1, len(numeric_cols)):
                a = numeric_cols[i]
                b = numeric_cols[j]
                map_a = {r: v for r, v in a["pairs"]}
                pairs_ab = [(map_a[r], v) for r, v in b["pairs"] if r in map_a]
                if len(pairs_ab) < args.corr_min_samples:
                    continue
                xs = [p[0] for p in pairs_ab]
                ys = [p[1] for p in pairs_ab]
                mx = sum(xs) / len(xs)
                my = sum(ys) / len(ys)
                sxx = sum((x - mx) ** 2 for x in xs)
                syy = sum((y - my) ** 2 for y in ys)
                if sxx <= 0 or syy <= 0:
                    continue
                sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
                r_val = sxy / math.sqrt(sxx * syy)
                if abs(r_val) >= args.corr_thresh:
                    findings.append(make_finding(
                        "CHANNEL_CORRELATION", None, display, f"{a['label']} × {b['label']}", [],
                        f"通道 `{a['label']}` 与 `{b['label']}` 的 Pearson 相关系数 r={r_val:.5f}"
                        f"（|r| ≥ {args.corr_thresh:g}），近乎完全线性相关，疑似通道复制、串扰或冗余测量。",
                        suggestion="确认两个通道是否本应独立；重复通道会导致同一信息被重复计入，串扰需检查接线与屏蔽。",
                        row_text="",
                        extra={"detail": {"channel_a": a["label"], "channel_b": b["label"], "r": r_val, "n": len(pairs_ab)}},
                    ))

    file_findings = findings[start_len:]
    by_col_summary: Dict[str, Dict[str, int]] = {}
    for f in file_findings:
        key = f["column"] if f["column"] else "(文件级)"
        entry = by_col_summary.setdefault(key, {"error": 0, "warn": 0, "info": 0})
        entry[f["severity"]] += 1

    return {
        "path": display,
        "rows": n_rows,
        "raw_row_count": loaded["raw_row_count"],
        "truncated": loaded["truncated"],
        "columns": col_summaries,
        "numeric_column_names": [c["label"] for c in numeric_cols],
        "time": time_info,
        "by_column": by_col_summary,
    }


# ---------------------------------------------------------------------------
# 跨文件检查
# ---------------------------------------------------------------------------
def cross_file_checks(file_infos: List[Dict[str, Any]], findings: List[Dict[str, Any]]) -> None:
    if len(file_infos) < 2:
        return
    names = [fi["path"] for fi in file_infos]
    lengths = {fi["path"]: fi["rows"] for fi in file_infos}
    if len(set(lengths.values())) > 1:
        detail = "、".join(f"{k}={v}" for k, v in lengths.items())
        findings.append(make_finding(
            "CHANNEL_LENGTH_MISMATCH", None, "<multiple>", None, [],
            f"多个输入文件的数据行数不一致（{detail}），多通道文件长度不齐。",
            suggestion="确认各文件是否同一实验/同一时间段采集；多通道合并前需对齐长度或在分析中显式处理。",
            row_text="",
            extra={"files": names, "detail": {"row_counts": lengths}},
        ))
    with_time = [fi for fi in file_infos if fi.get("time")]
    if len(with_time) < 2:
        return
    desync_pairs: List[Dict[str, Any]] = []
    for i in range(len(with_time)):
        for j in range(i + 1, len(with_time)):
            ta = with_time[i]["time"]
            tb = with_time[j]["time"]
            exp_a = ta["expected_interval"] or 0.0
            exp_b = tb["expected_interval"] or 0.0
            base = max(exp_a, exp_b, 1e-12)
            reasons: List[str] = []
            start_diff = abs(ta["start"] - tb["start"])
            if start_diff > max(1e-9, base * 0.5):
                reasons.append(f"起始时间相差 {fmt_num(start_diff)}（约 {start_diff / base:.2f} 个间隔）")
            if exp_a > 0 and exp_b > 0:
                dt_rel = abs(exp_a - exp_b) / max(exp_a, exp_b)
                if dt_rel > 0.2:
                    reasons.append(f"采样间隔不同（{fmt_num(exp_a)} vs {fmt_num(exp_b)}）")
            if not reasons:
                continue
            desync_pairs.append({
                "files": [with_time[i]["path"], with_time[j]["path"]],
                "reasons": reasons,
            })
    if desync_pairs:
        desc = "；".join(f"{p['files'][0]} ↔ {p['files'][1]}：" + "，".join(p["reasons"]) for p in desync_pairs[:5])
        findings.append(make_finding(
            "CHANNEL_DESYNC", None, "<multiple>", None, [],
            f"多文件时间轴不同步：{desc}。",
            suggestion="确认多文件是否同一时钟起点、同一采样率；不同步时需先重采样/对齐再比较或融合。",
            row_text="",
            extra={"files": names, "detail": {"pairs": desync_pairs[:20]}},
        ))


# ---------------------------------------------------------------------------
# 汇总与输出
# ---------------------------------------------------------------------------
def severity_sort_key(f: Dict[str, Any]) -> Tuple[int, str, str, str, int]:
    first_row = 0
    rows_txt = f.get("rows") or ""
    if rows_txt:
        try:
            first_row = int(re.split(r"[-,]", rows_txt)[0])
        except ValueError:
            first_row = 0
    return (
        -SEVERITY_RANK.get(f["severity"], 0),
        str(f.get("file") or ""),
        str(f.get("column") or ""),
        str(f.get("rule_id") or ""),
        first_row,
    )


def build_report(
    file_infos: List[Dict[str, Any]],
    findings: List[Dict[str, Any]],
    args: argparse.Namespace,
    generated_at: str,
) -> Dict[str, Any]:
    ordered = sorted(findings, key=severity_sort_key)
    counts = {"error": 0, "warn": 0, "info": 0}
    for f in ordered:
        counts[f["severity"]] = counts.get(f["severity"], 0) + 1
    by_rule: Dict[str, Dict[str, Any]] = {}
    for f in ordered:
        entry = by_rule.setdefault(f["rule_id"], {"count": 0, "error": 0, "warn": 0, "info": 0, "title": RULES.get(f["rule_id"], ("", "", f["rule_id"], ""))[2]})
        entry["count"] += 1
        entry[f["severity"]] += 1
    if counts["error"] > 0:
        verdict, verdict_cn = "fail", "不通过初检（存在 error 级疑似问题，需人工确认）"
    elif counts["warn"] > 0:
        verdict, verdict_cn = "attention", "需关注（仅 warn/info 级启发式提示，需人工确认）"
    elif counts["info"] > 0:
        verdict, verdict_cn = "pass", "通过初检（仅有 info 级提示）"
    else:
        verdict, verdict_cn = "pass", "通过初检（未命中任何规则）"
    conclusion = (
        f"{verdict_cn}：共 {len(ordered)} 条启发式提示"
        f"（error {counts['error']} / warn {counts['warn']} / info {counts['info']}）。"
        "本结果为规则初筛，不构成数据有效性判决，请逐条人工确认。"
    )
    total_rows = sum(fi["rows"] for fi in file_infos)
    total_cols = sum(len(fi["columns"]) for fi in file_infos)
    files_payload: List[Dict[str, Any]] = []
    by_column: Dict[str, Dict[str, Dict[str, int]]] = {}
    for fi in file_infos:
        t = fi.get("time")
        files_payload.append({
            "path": fi["path"],
            "row_count": fi["rows"],
            "raw_row_count": fi["raw_row_count"],
            "truncated": fi["truncated"],
            "column_count": len(fi["columns"]),
            "columns": fi["columns"],
            "numeric_channels": fi["numeric_column_names"],
            "time_column": t["column"] if t else None,
            "time_info": (
                {
                    "expected_interval": t["expected_interval"],
                    "inferred": t["inferred"],
                    "sampling_rate_hz": t["sampling_rate_hz"],
                    "start": t["start"],
                    "end": t["end"],
                } if t else None
            ),
        })
        by_column[fi["path"]] = fi["by_column"]
    parameters = {
        "time_col": args.time_col,
        "fs": args.fs,
        "outlier_method": args.outlier_method,
        "iqr_k": args.iqr_k,
        "mad_z": args.mad_z,
        "z_thresh": args.z_thresh,
        "min_outlier_samples": args.min_outlier_samples,
        "missing_error_ratio": args.missing_error_ratio,
        "zero_run": args.zero_run,
        "clip_min_repeat": args.clip_min_repeat,
        "clip_min_ratio": args.clip_min_ratio,
        "gap_factor": args.gap_factor,
        "interval_tol": args.interval_tol,
        "decade_jump_factor": args.decade_jump_factor,
        "shift_block": args.shift_block,
        "nonnegative_cols": sorted(args.nonnegative_parsed),
        "check_correlation": args.check_correlation,
        "corr_thresh": args.corr_thresh,
        "corr_min_samples": args.corr_min_samples,
        "max_rows": args.max_rows,
        "fail_on": args.fail_on,
    }
    return {
        "schema": SCHEMA_NAME,
        "schema_version": SCHEMA_VERSION,
        "tool": {"name": TOOL_NAME, "version": TOOL_VERSION},
        "generated_at": generated_at,
        "parameters": parameters,
        "summary": {
            "files": len(file_infos),
            "rows": total_rows,
            "columns": total_cols,
            "findings": {"error": counts["error"], "warn": counts["warn"], "info": counts["info"], "total": len(ordered)},
            "verdict": verdict,
            "verdict_cn": verdict_cn,
            "conclusion": conclusion,
        },
        "files": files_payload,
        "findings": ordered,
        "by_column": by_column,
        "by_rule": by_rule,
        "disclaimer": "所有检查均为启发式初筛，可能漏报或误报；任何结论都需结合实验记录人工确认。",
    }


def md_escape(text: Any) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ").strip()


def render_markdown(report: Dict[str, Any]) -> str:
    s = report["summary"]
    lines: List[str] = []
    lines.append("# 实验数据质量初检报告")
    lines.append("")
    lines.append(f"- 工具：{report['tool']['name']} {report['tool']['version']}（schema {report['schema']} v{report['schema_version']}）")
    lines.append(f"- 生成时间（UTC）：{report['generated_at']}")
    lines.append(f"- **总体结论**：{s['verdict_cn']}")
    lines.append(
        f"- 概览：{s['files']} 个文件 / {s['rows']} 行数据 / {s['columns']} 列；"
        f"问题计数 error {s['findings']['error']} / warn {s['findings']['warn']} / info {s['findings']['info']}"
    )
    lines.append("")
    lines.append("> 说明：本报告全部条目为**启发式初筛提示**，不是对数据对错的判决；未命中不代表数据无问题，命中也不代表数据一定错误。")
    lines.append("")
    lines.append("## 输入文件概览")
    lines.append("")
    lines.append("| 文件 | 行数 | 列数 | 数值通道 | 时间列 | 期望采样间隔 | 采样率(Hz) | 时间推断 |")
    lines.append("|---|---:|---:|---|---|---:|---:|---|")
    for fi in report["files"]:
        ti = fi.get("time_info") or {}
        exp = ti.get("expected_interval")
        sr = ti.get("sampling_rate_hz")
        lines.append(
            f"| `{md_escape(fi['path'])}` | {fi['row_count']} | {fi['column_count']} | "
            f"{md_escape(', '.join(fi['numeric_channels']) or '-')} | {md_escape(fi['time_column'] or '-')} | "
            f"{fmt_num(exp) if exp is not None else '-'} | {fmt_num(sr) if sr is not None else '-'} | "
            f"{'自动推断' if ti.get('inferred') else ('--fs 指定' if ti else '-')} |"
        )
    lines.append("")
    lines.append("## 问题清单")
    lines.append("")
    findings = report["findings"]
    if not findings:
        lines.append("未命中本工具的任何规则（仅代表在给定阈值下未发现常见问题）。")
    else:
        lines.append("| 严重度 | 规则 | 文件 | 列 | 行号 | 描述 | 建议 |")
        lines.append("|---|---|---|---|---|---|---|")
        for f in findings:
            lines.append(
                f"| {f['severity']} | {f['rule_id']} | `{md_escape(f['file'])}` | "
                f"{md_escape(f['column'] or '-')} | {md_escape(f['rows'] or '-')} | "
                f"{md_escape(f['message'])} | {md_escape(f['suggestion'])} |"
            )
    lines.append("")
    lines.append("## 按列问题计数")
    lines.append("")
    any_col = False
    for fname, cols in report["by_column"].items():
        if not cols:
            continue
        any_col = True
        lines.append(f"### `{fname}`")
        lines.append("")
        lines.append("| 列 | error | warn | info |")
        lines.append("|---|---:|---:|---:|")
        for col, c in sorted(cols.items()):
            lines.append(f"| {md_escape(col)} | {c['error']} | {c['warn']} | {c['info']} |")
        lines.append("")
    if not any_col:
        lines.append("无（没有任何列命中规则）。")
        lines.append("")
    lines.append("## 检查参数")
    lines.append("")
    lines.append("| 参数 | 取值 |")
    lines.append("|---|---|")
    for k, v in report["parameters"].items():
        val = "（自动）" if v is None else (json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else str(v))
        lines.append(f"| {k} | {md_escape(val)} |")
    lines.append("")
    lines.append("## 后续步骤与免责声明")
    lines.append("")
    lines.append("1. 先处理 error 级问题（空列、时间乱序/重复、CSV 损坏等），它们会直接影响后续分析。")
    lines.append("2. 逐条核对 warn 级提示与实验记录、仪器日志，再决定保留、修正或剔除，不要仅凭规则直接删数据。")
    lines.append("3. 规则依据、调参建议与误报风险见 `references/rules.md`；CSV 约定与退出码见 `references/csv-conventions-and-exit-codes.md`。")
    lines.append("")
    return "\n".join(lines).rstrip() + "\n"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="data_quality_check.py",
        description=(
            "实验数据 CSV 质量初检（启发式、只读、纯标准库）：检查缺失/空列、离群点、量级/单位异常、"
            "削顶饱和、时间戳乱序/重复/间隔异常、多通道长度与同步性、重复行与全零段，输出 JSON/Markdown 报告。"
        ),
    )
    p.add_argument("csv", nargs="+", help="一个或多个 CSV 文件路径（首行为表头）")
    p.add_argument("--time-col", default=None, metavar="NAME", help="时间列名（省略时自动识别 time/timestamp/t/ts/date/datetime）")
    p.add_argument("--fs", type=float, default=None, help="采样频率 Hz；省略时用时间戳中位间隔自动推断")
    p.add_argument("--outlier-method", choices=("iqr", "mad", "z", "all"), default="iqr", help="离群点方法（默认 iqr；all=三种都跑）")
    p.add_argument("--iqr-k", type=float, default=1.5, help="IQR 法系数 k（默认 1.5）")
    p.add_argument("--mad-z", type=float, default=3.5, help="MAD 修正 z 阈值（默认 3.5）")
    p.add_argument("--z-thresh", type=float, default=3.0, help="z-score 阈值（默认 3.0，样本 <20 时抬高到至少 4.0）")
    p.add_argument("--min-outlier-samples", type=int, default=8, help="离群点检查最少有效样本数（默认 8，低于则跳过以防小样本误报）")
    p.add_argument("--missing-error-ratio", type=float, default=0.5, help="缺失值占比达到该值时 MISSING_VALUE 升级为 error（默认 0.5）")
    p.add_argument("--zero-run", type=int, default=5, help="连续全零段判定长度（默认 5）")
    p.add_argument("--clip-min-repeat", type=int, default=5, help="削顶/饱和判定：边界值最少重复次数（默认 5）")
    p.add_argument("--clip-min-ratio", type=float, default=0.05, help="削顶/饱和判定：边界值最少占有效值比例（默认 0.05）")
    p.add_argument("--gap-factor", type=float, default=3.0, help="时间缺口判定：dt ≥ 期望间隔 × 该倍数（默认 3.0）")
    p.add_argument("--interval-tol", type=float, default=0.2, help="采样间隔允许的相对偏差（默认 0.2 即 20%%）")
    p.add_argument("--decade-jump-factor", type=float, default=10.0, help="量级突变判定：相邻分块中位绝对值之比阈值（默认 10）")
    p.add_argument("--shift-block", type=int, default=10, help="量级突变判定的分块大小（默认 10 个有效值）")
    p.add_argument("--nonnegative-cols", default="", metavar="A,B", help="显式声明应非负的列名（逗号分隔，配合列名启发式）")
    p.add_argument("--check-correlation", action="store_true", help="启用通道间相关异常检查（默认关闭）")
    p.add_argument("--corr-thresh", type=float, default=0.999, help="通道相关异常阈值 |r|（默认 0.999）")
    p.add_argument("--corr-min-samples", type=int, default=20, help="相关检查最少成对样本数（默认 20）")
    p.add_argument("--max-rows", type=int, default=100000, help="每个文件最多分析的数据行数（默认 100000；0 表示不限制）")
    p.add_argument("--json", dest="json_stdout", action="store_true", help="标准输出打印 JSON 而非 Markdown")
    p.add_argument("--out-json", metavar="PATH", help="把 JSON 报告写入文件")
    p.add_argument("--out-md", metavar="PATH", help="把 Markdown 报告写入文件")
    p.add_argument("--quiet", action="store_true", help="不向标准输出打印报告正文（仍写文件与返回退出码）")
    p.add_argument("--fail-on", choices=FAIL_ON_CHOICES, default="error", help="退出码阈值：存在问题 >= 该严重度时返回 1（默认 error；never 恒为 0）")
    return p


def fails_threshold(report: Dict[str, Any], fail_on: str) -> bool:
    if fail_on == "never":
        return False
    threshold = SEVERITY_RANK[fail_on]
    return any(SEVERITY_RANK.get(f["severity"], 0) >= threshold for f in report["findings"])


def main(argv: Optional[List[str]] = None) -> int:
    enable_utf8_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.fs is not None and args.fs <= 0:
        print("错误：--fs 必须为正数", file=sys.stderr)
        return 2
    if args.max_rows < 0:
        print("错误：--max-rows 不能为负", file=sys.stderr)
        return 2
    if args.min_outlier_samples < 2:
        print("错误：--min-outlier-samples 至少为 2", file=sys.stderr)
        return 2
    args.nonnegative_parsed = {s.strip().lower() for s in args.nonnegative_cols.split(",") if s.strip()}

    paths: List[Tuple[Path, str]] = []
    for raw in args.csv:
        p = Path(raw)
        if not p.is_file():
            print(f"错误：CSV 文件不存在或不是文件：{raw}", file=sys.stderr)
            return 2
        paths.append((p, raw))

    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    findings: List[Dict[str, Any]] = []
    file_infos: List[Dict[str, Any]] = []
    try:
        for p, display in paths:
            loaded = load_csv(p, display, args.max_rows, findings)
            if loaded is None:
                continue
            info = analyse_file(loaded, args, args.nonnegative_parsed, findings)
            file_infos.append(info)
        cross_file_checks(file_infos, findings)
    except RuntimeError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2

    report = build_report(file_infos, findings, args, generated_at)
    md_text = render_markdown(report)
    json_text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"

    if args.out_json:
        out = Path(args.out_json)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json_text, encoding="utf-8")
    if args.out_md:
        out = Path(args.out_md)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(md_text, encoding="utf-8")

    if not args.quiet:
        if args.json_stdout:
            print(json_text, end="")
        else:
            print(md_text, end="")

    return 1 if fails_threshold(report, args.fail_on) else 0


if __name__ == "__main__":
    raise SystemExit(main())
