#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""experiment-data-quality 离线单元测试（标准库 unittest，全部使用临时合成 CSV）。"""
from __future__ import annotations

import contextlib
import io
import json
import math
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL_DIR / "scripts"))
import data_quality_check as dqc  # noqa: E402


def run_cli(args):
    out = io.StringIO()
    err = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = dqc.main(list(args))
    return code, out.getvalue(), err.getvalue()


def run_json(args):
    code, out, err = run_cli(list(args) + ["--json"])
    try:
        report = json.loads(out)
    except json.JSONDecodeError as exc:  # pragma: no cover
        raise AssertionError(f"--json 输出无法解析：{exc}\nstdout={out[:500]}\nstderr={err[:500]}")
    return code, report


def rule_ids(report):
    return [f["rule_id"] for f in report["findings"]]


def rules_findings(report, rule_id):
    return [f for f in report["findings"] if f["rule_id"] == rule_id]


class BaseCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def write_csv(self, name, header, rows, encoding="utf-8"):
        p = self.tmp / name
        lines = [",".join(str(c) for c in header)]
        for r in rows:
            lines.append(",".join("" if c is None else str(c) for c in r))
        p.write_text("\n".join(lines) + "\n", encoding=encoding)
        return str(p)

    def write_raw(self, name, text, encoding="utf-8"):
        p = self.tmp / name
        p.write_bytes(text.encode(encoding))
        return str(p)


def clean_rows(n=40, dt=0.1):
    rows = []
    for i in range(n):
        t = i * dt
        v = 5.0 + 0.05 * math.sin(i / 4.0) + 0.01 * math.cos(i / 7.0)
        w = 3.0 + 0.02 * math.cos(i / 5.0)
        rows.append([f"{t:.4f}", f"{v:.5f}", f"{w:.5f}"])
    return rows


class TestCleanAndSchema(BaseCase):
    def test_clean_data_no_findings_and_schema(self):
        p = self.write_csv("clean.csv", ["time", "voltage_v", "current_a"], clean_rows())
        code, rep = run_json([p, "--outlier-method", "all"])
        self.assertEqual(code, 0)
        self.assertEqual(rep["schema"], "experiment-data-quality.report")
        self.assertEqual(rep["schema_version"], "1.0")
        self.assertEqual(rep["tool"]["name"], "experiment-data-quality")
        self.assertTrue(rep["tool"]["version"])
        self.assertTrue(rep["generated_at"].endswith("Z"))
        self.assertEqual(rep["findings"], [])
        self.assertEqual(rep["summary"]["files"], 1)
        self.assertEqual(rep["summary"]["rows"], 40)
        self.assertEqual(rep["summary"]["verdict"], "pass")
        self.assertIn("通过初检", rep["summary"]["verdict_cn"])
        self.assertIn("启发式", rep["disclaimer"])
        f0 = rep["files"][0]
        self.assertEqual(f0["time_column"], "time")
        self.assertAlmostEqual(f0["time_info"]["expected_interval"], 0.1, places=6)
        self.assertAlmostEqual(f0["time_info"]["sampling_rate_hz"], 10.0, places=4)
        self.assertTrue(f0["time_info"]["inferred"])
        kinds = {c["name"]: c["column_kind"] for c in f0["columns"]}
        self.assertEqual(kinds, {"time": "time", "voltage_v": "numeric", "current_a": "numeric"})

    def test_out_json_out_md_and_quiet(self):
        p = self.write_csv("clean.csv", ["time", "voltage_v"], [[i * 0.1, 1 + 0.01 * math.sin(i)] for i in range(30)])
        oj = self.tmp / "r" / "report.json"
        om = self.tmp / "r" / "report.md"
        code, out, _err = run_cli([p, "--quiet", "--out-json", str(oj), "--out-md", str(om)])
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), "")
        rep = json.loads(oj.read_text(encoding="utf-8"))
        self.assertEqual(rep["schema"], "experiment-data-quality.report")
        md = om.read_text(encoding="utf-8")
        self.assertIn("# 实验数据质量初检报告", md)
        self.assertIn("总体结论", md)
        self.assertIn("启发式", md)

    def test_markdown_contains_conclusion_and_disclaimer(self):
        p = self.write_csv("const.csv", ["v"], [[1]] * 10)
        code, out, _err = run_cli([p])
        self.assertEqual(code, 0)
        self.assertIn("总体结论", out)
        self.assertIn("COL_CONSTANT", out)
        self.assertIn("人工确认", out)
        self.assertIn("references/rules.md", out)


class TestMissing(BaseCase):
    def test_missing_value_warn(self):
        rows = [[i, "" if i in (5, 6) else (10.0 + i * 0.1)] for i in range(1, 21)]
        rows[3][1] = "NA"
        p = self.write_csv("missing.csv", ["idx", "signal"], rows)
        code, rep = run_json([p])
        self.assertEqual(code, 0)
        fs = rules_findings(rep, "MISSING_VALUE")
        self.assertEqual(len(fs), 1)
        self.assertEqual(fs[0]["severity"], "warn")
        self.assertEqual(fs[0]["column"], "signal")
        self.assertEqual(fs[0]["rows"], "4-6")
        self.assertEqual(fs[0]["row_count"], 3)
        self.assertTrue(fs[0]["heuristic"])

    def test_missing_value_escalates_to_error(self):
        rows = [[i, "" if i <= 12 else (1.0 + i * 0.01)] for i in range(1, 21)]
        p = self.write_csv("high_missing.csv", ["idx", "signal"], rows)
        code, rep = run_json([p])
        self.assertEqual(code, 1)
        f = rules_findings(rep, "MISSING_VALUE")[0]
        self.assertEqual(f["severity"], "error")
        self.assertEqual(rep["summary"]["verdict"], "fail")
        self.assertIn("不通过", rep["summary"]["verdict_cn"])

    def test_missing_error_ratio_threshold(self):
        rows = [[i, "" if i <= 12 else (1.0 + i * 0.01)] for i in range(1, 21)]
        p = self.write_csv("high_missing.csv", ["idx", "signal"], rows)
        code, rep = run_json([p, "--missing-error-ratio", "0.9"])
        self.assertEqual(code, 0)
        self.assertEqual(rules_findings(rep, "MISSING_VALUE")[0]["severity"], "warn")

    def test_empty_column(self):
        rows = [["" if i % 2 == 0 else "NA", 1.0 + i * 0.01] for i in range(10)]
        p = self.write_csv("empty_col.csv", ["blank", "signal"], rows)
        code, rep = run_json([p])
        self.assertEqual(code, 1)
        fs = rules_findings(rep, "COL_EMPTY")
        self.assertEqual(len(fs), 1)
        self.assertEqual(fs[0]["column"], "blank")
        self.assertEqual(fs[0]["severity"], "error")
        self.assertEqual(rules_findings(rep, "MISSING_VALUE"), [])


class TestOutliers(BaseCase):
    def _outlier_csv(self, n=30):
        rows = []
        for i in range(n):
            v = 1.0 + 0.01 * math.sin(i / 3.0)
            if i == 20:
                v = 50.0
            rows.append([f"{i * 0.1:.2f}", f"{v:.5f}"])
        return self.write_csv("outlier.csv", ["time", "voltage_v"], rows)

    def test_outlier_iqr_default(self):
        p = self._outlier_csv()
        code, rep = run_json([p])
        self.assertEqual(code, 0)
        fs = rules_findings(rep, "OUTLIER_IQR")
        self.assertEqual(len(fs), 1)
        self.assertEqual(fs[0]["rows"], "21")
        self.assertEqual(fs[0]["severity"], "warn")
        self.assertNotIn("OUTLIER_MAD", rule_ids(rep))
        self.assertNotIn("OUTLIER_Z", rule_ids(rep))

    def test_outlier_all_methods(self):
        p = self._outlier_csv()
        code, rep = run_json([p, "--outlier-method", "all"])
        ids = rule_ids(rep)
        for rid in ("OUTLIER_IQR", "OUTLIER_MAD", "OUTLIER_Z"):
            fs = rules_findings(rep, rid)
            self.assertEqual(len(fs), 1, msg=rid)
            self.assertEqual(fs[0]["rows"], "21", msg=rid)
            self.assertIn("21", fs[0]["message"])

    def test_outlier_mad_only(self):
        p = self._outlier_csv()
        _code, rep = run_json([p, "--outlier-method", "mad"])
        self.assertEqual(rule_ids(rep), ["OUTLIER_MAD"])

    def test_outlier_z_only(self):
        p = self._outlier_csv()
        _code, rep = run_json([p, "--outlier-method", "z"])
        self.assertEqual(rule_ids(rep), ["OUTLIER_Z"])

    def test_small_sample_not_flagged(self):
        vals = [1.0, 1.01, 0.99, 1.02, 0.98, 100.0]
        p = self.write_csv("small.csv", ["v"], [[v] for v in vals])
        _code, rep = run_json([p, "--outlier-method", "all"])
        self.assertEqual([r for r in rule_ids(rep) if r.startswith("OUTLIER_")], [])

    def test_min_outlier_samples_option(self):
        vals = [1.0, 1.01, 0.99, 1.02, 0.98, 100.0]
        p = self.write_csv("small.csv", ["v"], [[v] for v in vals])
        _code, rep = run_json([p, "--fail-on", "never"])
        self.assertNotIn("OUTLIER_IQR", rule_ids(rep))
        _code, rep = run_json([p, "--min-outlier-samples", "5"])
        self.assertIn("OUTLIER_IQR", rule_ids(rep))

    def test_iqr_k_threshold(self):
        p = self._outlier_csv()
        _code, rep = run_json([p, "--iqr-k", "100000"])
        self.assertNotIn("OUTLIER_IQR", rule_ids(rep))

    def test_small_sample_z_uses_stricter_threshold(self):
        # n=15：构造 z 介于 3 与 4 之间的点，按小样本规则不应报 z 离群
        vals = [float(i) for i in range(14)]
        mean = sum(vals) / len(vals)
        var = sum((v - mean) ** 2 for v in vals) / (len(vals) - 1)
        std = math.sqrt(var)
        target = mean + 3.5 * std
        rows = [[v] for v in vals + [target]]
        p = self.write_csv("small_z.csv", ["v"], rows)
        _code, rep = run_json([p, "--outlier-method", "z"])
        self.assertNotIn("OUTLIER_Z", rule_ids(rep))
        _code, rep = run_json([p, "--outlier-method", "z", "--min-outlier-samples", "30"])
        self.assertNotIn("OUTLIER_Z", rule_ids(rep))


class TestTime(BaseCase):
    def _generic(self, times, values=None):
        if values is None:
            values = [1.0 + 0.01 * math.sin(i) for i in range(len(times))]
        rows = [[t, v] for t, v in zip(times, values)]
        return self.write_csv("t.csv", ["time", "signal"], rows)

    def test_out_of_order(self):
        p = self._generic([0, 1, 2, 1.5, 4, 5])
        code, rep = run_json([p])
        self.assertEqual(code, 1)
        fs = rules_findings(rep, "TIME_OUT_OF_ORDER")
        self.assertEqual(len(fs), 1)
        self.assertEqual(fs[0]["severity"], "error")
        self.assertEqual(fs[0]["rows"], "4")

    def test_duplicate_timestamps(self):
        p = self._generic([0, 1, 2, 2, 3, 4])
        code, rep = run_json([p])
        self.assertEqual(code, 1)
        fs = rules_findings(rep, "TIME_DUPLICATE")
        self.assertEqual(len(fs), 1)
        self.assertEqual(fs[0]["severity"], "error")
        self.assertEqual(fs[0]["rows"], "4")

    def test_gap_detection(self):
        times = [i * 0.1 for i in range(10)] + [2.0 + i * 0.1 for i in range(10)]
        p = self._generic(times)
        _code, rep = run_json([p])
        fs = rules_findings(rep, "TIME_GAP")
        self.assertEqual(len(fs), 1)
        self.assertEqual(fs[0]["rows"], "11")
        self.assertEqual(fs[0]["severity"], "warn")
        self.assertAlmostEqual(fs[0]["detail"]["expected_interval"], 0.1, places=6)

    def test_interval_anomaly(self):
        times = [0, 0.1, 0.2, 0.45, 0.55, 0.65, 0.75, 0.85, 0.95, 1.05, 1.15, 1.25]
        p = self._generic(times)
        _code, rep = run_json([p])
        fs = rules_findings(rep, "TIME_INTERVAL_ANOMALY")
        self.assertEqual(len(fs), 1)
        self.assertEqual(fs[0]["rows"], "4")
        self.assertEqual(fs[0]["severity"], "warn")
        self.assertNotIn("TIME_GAP", rule_ids(rep))

    def test_fs_mismatch(self):
        times = [i * 0.1 for i in range(15)]
        p = self._generic(times)
        _code, rep = run_json([p, "--fs", "5"])
        fs = rules_findings(rep, "FS_MISMATCH")
        self.assertEqual(len(fs), 1)
        self.assertEqual(fs[0]["severity"], "warn")
        self.assertAlmostEqual(fs[0]["detail"]["observed_fs"], 10.0, places=4)
        _code, rep = run_json([p, "--fs", "10"])
        self.assertNotIn("FS_MISMATCH", rule_ids(rep))
        self.assertFalse(rep["files"][0]["time_info"]["inferred"])

    def test_invalid_time_values(self):
        rows = [[0, 1.0], [1, 1.01], ["bad", 1.02], ["", 1.03], [4, 1.04]]
        p = self.write_csv("badtime.csv", ["time", "signal"], rows)
        code, rep = run_json([p])
        self.assertEqual(code, 1)
        fs = rules_findings(rep, "TIME_INVALID")
        self.assertEqual(len(fs), 1)
        self.assertEqual(fs[0]["rows"], "3-4")

    def test_time_col_not_found(self):
        p = self.write_csv("x.csv", ["a", "b"], [[1, 2], [3, 4]])
        code, rep = run_json([p, "--time-col", "nope"])
        self.assertEqual(code, 1)
        fs = rules_findings(rep, "TIME_COL_NOT_FOUND")
        self.assertEqual(len(fs), 1)
        self.assertEqual(fs[0]["severity"], "error")

    def test_explicit_time_col_not_auto_detected(self):
        rows = [[i * 0.1, 1.0 + 0.01 * math.sin(i)] for i in range(20)]
        p = self.write_csv("explicit.csv", ["elapsed_s", "signal"], rows)
        _code, rep = run_json([p])
        self.assertIsNone(rep["files"][0]["time_column"])
        _code, rep = run_json([p, "--time-col", "elapsed_s"])
        self.assertEqual(rep["files"][0]["time_column"], "elapsed_s")
        self.assertAlmostEqual(rep["files"][0]["time_info"]["expected_interval"], 0.1, places=6)

    def test_iso_timestamps(self):
        from datetime import datetime, timedelta
        base = datetime(2026, 1, 1, 0, 0, 0)
        rows = []
        secs = [0, 1, 2, 3, 10, 11, 12, 13]
        for i, s in enumerate(secs):
            ts = (base + timedelta(seconds=s)).strftime("%Y-%m-%dT%H:%M:%S")
            rows.append([ts, 1.0 + 0.01 * math.sin(i)])
        p = self.write_csv("iso.csv", ["timestamp", "signal"], rows)
        _code, rep = run_json([p])
        self.assertEqual(rep["files"][0]["time_column"], "timestamp")
        self.assertNotIn("TIME_INVALID", rule_ids(rep))
        self.assertIn("TIME_GAP", rule_ids(rep))


class TestChannels(BaseCase):
    def test_within_file_channel_length_mismatch(self):
        rows = []
        for i in range(20):
            a = 1.0 + 0.01 * math.sin(i)
            b = "" if i in (3, 7, 11) else f"{2.0 + 0.01 * math.cos(i):.4f}"
            rows.append([f"{i * 0.1:.2f}", f"{a:.4f}", b])
        p = self.write_csv("chan.csv", ["time", "ch_a", "ch_b"], rows)
        _code, rep = run_json([p])
        fs = rules_findings(rep, "CHANNEL_LENGTH_MISMATCH")
        self.assertEqual(len(fs), 1)
        self.assertEqual(fs[0]["detail"]["channel_valid_counts"], {"ch_a": 20, "ch_b": 17})
        self.assertEqual(fs[0]["severity"], "warn")

    def test_cross_file_length_mismatch(self):
        p1 = self.write_csv("a.csv", ["time", "ch"], [[i * 0.1, 1 + 0.01 * math.sin(i)] for i in range(20)])
        p2 = self.write_csv("b.csv", ["time", "ch"], [[i * 0.1, 2 + 0.01 * math.sin(i)] for i in range(15)])
        _code, rep = run_json([p1, p2])
        fs = [f for f in rules_findings(rep, "CHANNEL_LENGTH_MISMATCH") if f["file"] == "<multiple>"]
        self.assertEqual(len(fs), 1)
        self.assertEqual(fs[0]["detail"]["row_counts"][p1], 20)
        self.assertEqual(fs[0]["detail"]["row_counts"][p2], 15)
        self.assertEqual(rep["summary"]["files"], 2)

    def test_cross_file_desync(self):
        p1 = self.write_csv("a.csv", ["time", "ch"], [[i * 0.1, 1 + 0.01 * math.sin(i)] for i in range(20)])
        p2 = self.write_csv("b.csv", ["time", "ch"], [[100 + i * 0.1, 2 + 0.01 * math.sin(i)] for i in range(20)])
        _code, rep = run_json([p1, p2])
        fs = rules_findings(rep, "CHANNEL_DESYNC")
        self.assertEqual(len(fs), 1)
        self.assertEqual(fs[0]["severity"], "warn")
        self.assertIn("起始时间", fs[0]["message"])

    def test_cross_file_aligned_clean(self):
        rows1 = [[i * 0.1, 1 + 0.01 * math.sin(i)] for i in range(20)]
        rows2 = [[i * 0.1, 2 + 0.01 * math.cos(i)] for i in range(20)]
        p1 = self.write_csv("a.csv", ["time", "ch"], rows1)
        p2 = self.write_csv("b.csv", ["time", "ch"], rows2)
        code, rep = run_json([p1, p2])
        self.assertEqual(code, 0)
        self.assertEqual([r for r in rule_ids(rep) if r.startswith("CHANNEL_")], [])

    def test_correlation_optional(self):
        rows = []
        for i in range(30):
            v = 1.0 + 0.1 * math.sin(i / 3.0) + 0.01 * i
            rows.append([f"{i * 0.1:.2f}", f"{v:.5f}", f"{2.0 * v + 1.0:.5f}"])
        p = self.write_csv("corr.csv", ["time", "ch_a", "ch_b"], rows)
        _code, rep = run_json([p])
        self.assertNotIn("CHANNEL_CORRELATION", rule_ids(rep))
        _code, rep = run_json([p, "--check-correlation"])
        fs = rules_findings(rep, "CHANNEL_CORRELATION")
        self.assertEqual(len(fs), 1)
        self.assertEqual(fs[0]["severity"], "warn")
        self.assertGreater(abs(fs[0]["detail"]["r"]), 0.999)
        self.assertEqual(fs[0]["column"], "ch_a × ch_b")

    def test_correlation_can_be_thresholded(self):
        rows = [[f"{i * 0.1:.2f}", 1.0 + 0.1 * math.sin(i / 3.0), 1.0 + 0.1 * math.sin(i / 3.0) + 0.01 * math.cos(i)] for i in range(30)]
        p = self.write_csv("corr2.csv", ["time", "a", "b"], rows)
        _code, rep = run_json([p, "--check-correlation", "--corr-thresh", "1.1"])
        self.assertEqual(rules_findings(rep, "CHANNEL_CORRELATION"), [])


class TestMagnitudeAndSensor(BaseCase):
    def test_constant_column(self):
        rows = [[i * 0.1, 5.0] for i in range(20)]
        p = self.write_csv("const.csv", ["time", "signal"], rows)
        _code, rep = run_json([p])
        fs = rules_findings(rep, "COL_CONSTANT")
        self.assertEqual(len(fs), 1)
        self.assertEqual(fs[0]["rows"], "1-20")
        self.assertEqual(fs[0]["detail"]["value"], 5.0)
        self.assertEqual(fs[0]["severity"], "warn")

    def test_constant_zero_column_not_zero_run(self):
        rows = [[5.0] for _ in range(20)]
        p = self.write_csv("zero.csv", ["signal"], rows)
        _code, rep = run_json([p])
        self.assertIn("COL_CONSTANT", rule_ids(rep))
        self.assertNotIn("ZERO_RUN", rule_ids(rep))

    def test_zero_run(self):
        vals = [5.0 + 0.01 * math.sin(i) for i in range(4)] + [0.0] * 6 + [5.0 + 0.01 * math.cos(i) for i in range(10)]
        rows = [[i * 0.1, v] for i, v in enumerate(vals)]
        p = self.write_csv("zr.csv", ["time", "signal"], rows)
        _code, rep = run_json([p, "--fail-on", "never"])
        fs = rules_findings(rep, "ZERO_RUN")
        self.assertEqual(len(fs), 1)
        self.assertEqual(fs[0]["rows"], "5-10")
        self.assertEqual(fs[0]["severity"], "warn")

    def test_zero_run_threshold(self):
        vals = [5.0 + 0.01 * math.sin(i) for i in range(4)] + [0.0] * 6 + [5.0 + 0.01 * math.cos(i) for i in range(10)]
        p = self.write_csv("zr.csv", ["time", "signal"], [[i * 0.1, v] for i, v in enumerate(vals)])
        _code, rep = run_json([p, "--zero-run", "10", "--fail-on", "never"])
        self.assertNotIn("ZERO_RUN", rule_ids(rep))

    def test_saturation_max(self):
        vals = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0] + [10.0] * 7 + [2.5, 4.5, 6.5, 8.5]
        rows = [[i * 0.1, v] for i, v in enumerate(vals)]
        p = self.write_csv("sat.csv", ["time", "signal"], rows)
        _code, rep = run_json([p])
        fs = rules_findings(rep, "SATURATION")
        self.assertEqual(len(fs), 1)
        self.assertEqual(fs[0]["detail"]["edge"], "max")
        self.assertEqual(fs[0]["detail"]["value"], 10.0)
        self.assertEqual(fs[0]["detail"]["count"], 7)
        self.assertEqual(fs[0]["severity"], "warn")

    def test_saturation_min(self):
        vals = [0.0] * 6 + [1.5, 2.5, 3.5, 4.5, 5.5, 6.5, 7.5, 8.5, 9.5, 2.2, 4.2, 6.2, 8.2]
        p = self.write_csv("satmin.csv", ["signal"], [[v] for v in vals])
        _code, rep = run_json([p])
        fs = rules_findings(rep, "SATURATION")
        self.assertEqual(len(fs), 1)
        self.assertEqual(fs[0]["detail"]["edge"], "min")

    def test_saturation_threshold(self):
        vals = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0] + [10.0] * 7 + [2.5, 4.5, 6.5, 8.5]
        p = self.write_csv("sat.csv", ["signal"], [[v] for v in vals])
        _code, rep = run_json([p, "--clip-min-repeat", "10", "--clip-min-ratio", "0.5"])
        self.assertNotIn("SATURATION", rule_ids(rep))

    def test_binary_column_not_saturation(self):
        vals = [0.0 if i % 2 == 0 else 1.0 for i in range(30)]
        p = self.write_csv("bin.csv", ["state"], [[v] for v in vals])
        _code, rep = run_json([p])
        self.assertNotIn("SATURATION", rule_ids(rep))

    def test_negative_nonnegative_hint(self):
        rows = []
        for i in range(12):
            v = 3.3 + 0.01 * math.sin(i)
            if i == 5:
                v = -1.5
            rows.append([f"{i * 0.1:.2f}", f"{v:.4f}", f"{-0.5 + i * 0.01:.4f}"])
        p = self.write_csv("neg.csv", ["time", "voltage_V", "temperature_C"], rows)
        _code, rep = run_json([p, "--fail-on", "never"])
        fs = rules_findings(rep, "UNIT_NEGATIVE")
        self.assertEqual(len(fs), 1)
        self.assertEqual(fs[0]["column"], "voltage_V")
        self.assertEqual(fs[0]["rows"], "6")
        self.assertEqual(fs[0]["severity"], "warn")

    def test_negative_explicit_nonnegative_cols(self):
        rows = [[i * 0.1, -0.1 if i == 4 else 1.0 + 0.01 * math.sin(i)] for i in range(12)]
        p = self.write_csv("neg2.csv", ["time", "mystery"], rows)
        _code, rep = run_json([p, "--fail-on", "never"])
        self.assertNotIn("UNIT_NEGATIVE", rule_ids(rep))
        _code, rep = run_json([p, "--nonnegative-cols", "mystery", "--fail-on", "never"])
        fs = rules_findings(rep, "UNIT_NEGATIVE")
        self.assertEqual(len(fs), 1)
        self.assertEqual(fs[0]["rows"], "5")

    def test_decade_shift(self):
        vals = [1.0 + 0.01 * i for i in range(10)] + [100.0 + 0.1 * i for i in range(10)]
        p = self.write_csv("shift.csv", ["signal"], [[v] for v in vals])
        _code, rep = run_json([p, "--fail-on", "never"])
        fs = rules_findings(rep, "UNIT_SCALE_SHIFT")
        self.assertEqual(len(fs), 1)
        self.assertEqual(fs[0]["severity"], "warn")
        self.assertAlmostEqual(fs[0]["detail"]["ratio"], 100.0, delta=5.0)
        self.assertIn("10^2", fs[0]["message"])
        self.assertEqual(fs[0]["rows"], "1-20")

    def test_decade_shift_threshold(self):
        vals = [1.0 + 0.01 * i for i in range(10)] + [100.0 + 0.1 * i for i in range(10)]
        p = self.write_csv("shift.csv", ["signal"], [[v] for v in vals])
        _code, rep = run_json([p, "--decade-jump-factor", "1000", "--fail-on", "never"])
        self.assertNotIn("UNIT_SCALE_SHIFT", rule_ids(rep))


class TestRowsAndMalformed(BaseCase):
    def test_duplicate_row(self):
        rows = [[1.0 + i * 0.01, 2.0 + i * 0.02] for i in range(10)]
        rows[5] = list(rows[4])
        p = self.write_csv("dup.csv", ["a", "b"], rows)
        _code, rep = run_json([p, "--fail-on", "never"])
        fs = rules_findings(rep, "DUPLICATE_ROW")
        self.assertEqual(len(fs), 1)
        self.assertEqual(fs[0]["rows"], "5-6")
        self.assertEqual(fs[0]["severity"], "warn")

    def test_row_width_mismatch(self):
        text = "a,b\n1,2\n3,4,5\n6,7\n"
        p = self.write_raw("width.csv", text)
        code, rep = run_json([p])
        self.assertEqual(code, 1)
        fs = rules_findings(rep, "CSV_ROW_WIDTH")
        self.assertEqual(len(fs), 1)
        self.assertEqual(fs[0]["rows"], "2")
        self.assertEqual(fs[0]["severity"], "error")

    def test_empty_file(self):
        p = self.write_raw("empty.csv", "")
        code, rep = run_json([p])
        self.assertEqual(code, 1)
        fs = rules_findings(rep, "CSV_EMPTY_FILE")
        self.assertEqual(len(fs), 1)
        self.assertEqual(fs[0]["severity"], "error")

    def test_whitespace_only_file(self):
        p = self.write_raw("blank.csv", "  \n\n  \n")
        code, rep = run_json([p])
        self.assertEqual(code, 1)
        self.assertIn("CSV_EMPTY_FILE", rule_ids(rep))

    def test_header_only(self):
        p = self.write_raw("headonly.csv", "a,b\n")
        code, rep = run_json([p])
        self.assertEqual(code, 0)
        fs = rules_findings(rep, "CSV_NO_DATA")
        self.assertEqual(len(fs), 1)
        self.assertEqual(fs[0]["severity"], "warn")

    def test_no_header_empty_cells(self):
        p = self.write_raw("nohead.csv", ",,\n1,2,3\n")
        code, rep = run_json([p])
        self.assertEqual(code, 1)
        self.assertIn("CSV_NO_HEADER", rule_ids(rep))

    def test_duplicate_header(self):
        p = self.write_raw("duphead.csv", "v,v\n1,2\n3,4\n")
        _code, rep = run_json([p, "--fail-on", "never"])
        fs = rules_findings(rep, "CSV_DUP_HEADER")
        self.assertEqual(len(fs), 1)
        self.assertEqual(fs[0]["severity"], "warn")
        names = [c["name"] for c in rep["files"][0]["columns"]]
        self.assertEqual(names, ["v", "v#2"])

    def test_encoding_error(self):
        p = self.tmp / "bin.csv"
        p.write_bytes(b"\xff\xff\xff\x00\x80\x81\xfe")
        code, rep = run_json([str(p)])
        self.assertEqual(code, 1)
        self.assertIn("CSV_ENCODING", rule_ids(rep))

    def test_gbk_csv_readable(self):
        text = "时间,电压\n0,1.0\n1,1.1\n"
        p = self.tmp / "gbk.csv"
        p.write_bytes(text.encode("gbk"))
        code, rep = run_json([str(p), "--fail-on", "never"])
        self.assertNotIn("CSV_ENCODING", rule_ids(rep))
        self.assertEqual(rep["summary"]["rows"], 2)

    def test_missing_file_exit_2(self):
        code, _out, err = run_cli([str(self.tmp / "not_exist.csv")])
        self.assertEqual(code, 2)
        self.assertIn("不存在", err)

    def test_invalid_fs_exit_2(self):
        p = self.write_raw("a.csv", "a\n1\n")
        code, _out, err = run_cli([p, "--fs", "0"])
        self.assertEqual(code, 2)
        self.assertIn("--fs", err)


class TestCliBehaviour(BaseCase):
    def test_fail_on_levels(self):
        # 仅 warn：恒定列
        p = self.write_csv("warn.csv", ["a"], [[1.0]] * 10)
        code, _out, _err = run_cli([p])
        self.assertEqual(code, 0)
        code, _out, _err = run_cli([p, "--fail-on", "warn"])
        self.assertEqual(code, 1)
        code, _out, _err = run_cli([p, "--fail-on", "info"])
        self.assertEqual(code, 1)
        code, _out, _err = run_cli([p, "--fail-on", "never"])
        self.assertEqual(code, 0)

    def test_fail_on_info_only_with_truncation(self):
        rows = [[1.0 + i * 0.01] for i in range(30)]
        p = self.write_csv("trunc.csv", ["v"], rows)
        code, rep = run_json([p, "--max-rows", "10"])
        self.assertEqual(code, 0)
        self.assertEqual(rule_ids(rep), ["CSV_TRUNCATED"])
        self.assertEqual(rep["findings"][0]["severity"], "info")
        self.assertEqual(rep["files"][0]["row_count"], 10)
        self.assertEqual(rep["files"][0]["raw_row_count"], 30)
        self.assertTrue(rep["files"][0]["truncated"])
        code, _rep = run_json([p, "--max-rows", "10", "--fail-on", "info"])
        self.assertEqual(code, 1)
        code, _rep = run_json([p, "--max-rows", "10", "--fail-on", "warn"])
        self.assertEqual(code, 0)

    def test_error_exit_code_and_verdict(self):
        p = self.write_raw("bad.csv", "time,v\n0,1\n1,2\n0.5,3\n")
        code, rep = run_json([p])
        self.assertEqual(code, 1)
        self.assertEqual(rep["summary"]["verdict"], "fail")
        self.assertGreaterEqual(rep["summary"]["findings"]["error"], 1)
        code, rep = run_json([p, "--fail-on", "never"])
        self.assertEqual(code, 0)
        self.assertEqual(rep["summary"]["verdict"], "fail")

    def test_by_column_and_by_rule_aggregation(self):
        rows = [[i * 0.1, "" if i < 12 else f"{1.0 + 0.01 * i:.4f}", 5.0] for i in range(20)]
        p = self.write_csv("agg.csv", ["time", "signal", "flat"], rows)
        code, rep = run_json([p])
        self.assertEqual(code, 1)
        self.assertIn("MISSING_VALUE", rep["by_rule"])
        self.assertIn("COL_CONSTANT", rep["by_rule"])
        self.assertEqual(rep["by_rule"]["MISSING_VALUE"]["count"], 1)
        self.assertEqual(rep["by_rule"]["MISSING_VALUE"]["error"], 1)
        cols = rep["by_column"][p]
        self.assertEqual(cols["signal"]["error"], 1)
        self.assertEqual(cols["flat"]["warn"], 1)

    def test_all_findings_have_structured_fields(self):
        rows = []
        for i in range(30):
            t = i * 0.1
            v = 1.0 + 0.01 * math.sin(i)
            if i == 20:
                v = 80.0
            rows.append([f"{t:.2f}", f"{v:.4f}", "" if i == 3 else "7.0"])
        p = self.write_csv("mixed.csv", ["time", "voltage_v", "flat"], rows)
        _code, rep = run_json([p, "--outlier-method", "all"])
        self.assertTrue(rep["findings"])
        for f in rep["findings"]:
            for key in ("rule_id", "severity", "category", "file", "column", "rows", "row_count", "message", "suggestion", "heuristic"):
                self.assertIn(key, f)
            self.assertIn(f["severity"], ("error", "warn", "info"))
            self.assertIs(f["heuristic"], True)
            self.assertTrue(f["message"])
            self.assertTrue(f["suggestion"])
            self.assertIn(f["rule_id"], dqc.RULES)

    def test_quiet_suppresses_stdout(self):
        p = self.write_csv("warn.csv", ["a"], [[1.0]] * 10)
        code, out, _err = run_cli([p, "--quiet", "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(out, "")

    def test_markdown_escapes_pipe(self):
        p = self.write_csv("warn.csv", ["a|b"], [[1.0]] * 10)
        code, out, _err = run_cli([p])
        self.assertEqual(code, 0)
        self.assertIn("a\\|b", out)

    def test_subprocess_entrypoint_exit_codes(self):
        p = self.write_raw("bad.csv", "time,v\n0,1\n1,2\n0.5,3\n")
        script = str(SKILL_DIR / "scripts" / "data_quality_check.py")
        proc = subprocess.run(
            [sys.executable, "-B", script, p, "--json"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
        )
        self.assertEqual(proc.returncode, 1)
        rep = json.loads(proc.stdout)
        self.assertIn("TIME_OUT_OF_ORDER", [f["rule_id"] for f in rep["findings"]])
        proc = subprocess.run(
            [sys.executable, "-B", script, p, "--fail-on", "never", "--quiet"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, "")


if __name__ == "__main__":
    unittest.main()
