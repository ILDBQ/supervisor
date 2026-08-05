"""包安装后的入口测试 — 验证 console script 而非源码目录运行

需要先 `pip install -e .` 安装。若未安装则跳过（本地开发常用 python -m）。
CI 中通过 `pip install -e ".[web,test,notify,remote,postgres]"` 安装后必跑。
"""

import shutil
import subprocess

import pytest

HAS_SUPERVISOR = shutil.which("supervisor") is not None

pytestmark = pytest.mark.skipif(
    not HAS_SUPERVISOR,
    reason="supervisor console script 未安装（需 pip install -e .）",
)


def run_entry(*args, timeout=30):
    proc = subprocess.run(
        ["supervisor"] + list(args),
        capture_output=True, text=True, timeout=timeout,
    )
    return proc.returncode, proc.stdout, proc.stderr


class TestInstalledEntry:
    def test_entry_exists(self):
        assert HAS_SUPERVISOR

    def test_entry_version(self):
        code, out, err = run_entry("--version")
        assert code == 0
        assert "0.2.0" in out + err

    def test_entry_help(self):
        code, out, err = run_entry("--help")
        assert code == 0
        assert "Usage" in out + err

    def test_entry_conflict(self):
        """已安装入口同样要拦 --v2 --legacy 冲突"""
        code, out, err = run_entry("--v2", "--legacy", "list")
        assert code != 0

    def test_entry_v2_available(self):
        """已安装入口应能识别 --v2"""
        code, out, err = run_entry("--v2", "--help")
        assert code == 0