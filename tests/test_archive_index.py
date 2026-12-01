#!/usr/bin/env python3
"""archive-index.py --check 四态：口径不符 → rc=3「判不了」，不许压成 rc=1「过期」。

## 为什么需要（disc-20261123-01，2026-12-01 本人批准落地）

INDEX.md 若在别的口径下生成（将来加「含资料库实读」之类模式），本机恒按本机口径重建必然文本不等，
旧逻辑一律判 rc=1「过期」—— 假红，还会诱导人重建覆盖掉别人的产物。
同族 majiu-archive-index.py 2026-11-22 已踩过同一坑。

## 四态
  0 一致 ｜ 1 过期（口径相同、正文不同）｜ 2 无法比对（无 INDEX.md）｜ 3 口径不符（判不了）

兼容：旧产物无「生成模式」行 → 不触发 rc=3，按原逻辑比对。
"""
from __future__ import annotations

import importlib.util
import io
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / "bin" / "archive-index.py"


def load():
    spec = importlib.util.spec_from_file_location("archive_index_under_test", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def run_check(mod, root: Path):
    argv = ["archive-index.py", "--dir", str(root), "--check"]
    with mock.patch.object(sys, "argv", argv), redirect_stdout(io.StringIO()) as out:
        rc = mod.main()
    return rc, out.getvalue()


class ArchiveIndexModeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "a.bin").write_bytes(b"x" * 100)
        self.mod = load()
        self.fresh, _, _ = self.mod.build(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def _write(self, text: str) -> None:
        (self.root / "INDEX.md").write_text(text, encoding="utf-8")

    def test_other_mode_declared_is_rc3_not_rc1(self):
        other = self.fresh.replace(
            f"{self.mod.MODE_LINE}{self.mod.MODE_LOCAL}", f"{self.mod.MODE_LINE}含资料库实读"
        )
        self.assertNotEqual(other, self.fresh, "替换未生效，用例失效")
        self._write(other + "\n多余行\n")  # 正文也不同，确保不是 rc=0 掩盖
        rc, out = run_check(self.mod, self.root)
        self.assertEqual(rc, 3, out)
        self.assertIn("判不了", out)
        self.assertNotIn("已过期", out)  # 文案含「非过期」，故只断言不含「已过期」

    def test_same_mode_same_content_is_rc0(self):
        self._write(self.fresh)
        rc, out = run_check(self.mod, self.root)
        self.assertEqual(rc, 0, out)

    def test_same_mode_stale_is_rc1(self):
        self._write(self.fresh + "\n多余行\n")
        rc, out = run_check(self.mod, self.root)
        self.assertEqual(rc, 1, out)

    def test_legacy_index_without_mode_line_is_not_rc3(self):
        legacy = "\n".join(
            ln for ln in self.fresh.splitlines() if not ln.startswith(self.mod.MODE_LINE)
        ) + "\n"
        self.assertIsNone(self.mod.detect_mode(legacy))
        self._write(legacy)
        rc, out = run_check(self.mod, self.root)
        self.assertNotEqual(rc, 3, out)  # 旧产物只走正常比对

    def test_detect_mode_reads_declaration(self):
        self.assertEqual(self.mod.detect_mode(self.fresh), self.mod.MODE_LOCAL)
        self.assertEqual(self.mod.detect_mode("> 生成模式：含资料库实读（x）"), "含资料库实读")


if __name__ == "__main__":
    unittest.main()
