"""CLI 冒烟测试 — 用 subprocess 调用真实 CLI

覆盖 CI 门槛：
  - --help / --version 正常
  - --v2 --legacy 冲突必须失败
  - 默认/--legacy 提示只进 stderr
  - --v2 不得输出 legacy 提示
"""

import sys, os
import subprocess
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest

CLI = [sys.executable, "-m", "cli.main"]


def run_cli(*args, timeout=30, stdin=None):
    """运行 CLI，返回 (returncode, stdout, stderr)"""
    proc = subprocess.run(
        CLI + list(args),
        capture_output=True, text=True, timeout=timeout,
        input=stdin, cwd=os.path.join(os.path.dirname(__file__), ".."),
    )
    return proc.returncode, proc.stdout, proc.stderr


class TestCLIBasics:
    def test_help(self):
        code, out, err = run_cli("--help")
        assert code == 0
        assert "Usage" in out or "Usage" in err

    def test_version(self):
        code, out, err = run_cli("--version")
        assert code == 0
        assert "0.2.0" in out + err

    def test_no_command_shows_help(self):
        code, out, err = run_cli()
        # 无命令应提示用法
        assert code != 0 or "Usage" in out + err


class TestLegacyV2Conflict:
    def test_conflict_fails(self):
        """--v2 --legacy 同时指定必须失败"""
        code, out, err = run_cli("--v2", "--legacy", "list")
        assert code != 0
        # 用 ASCII 子串断言（中文输出在不同编码下可能被转义）
        assert "--v2" in err or "--v2" in out


class TestLegacyNotice:
    def test_legacy_notice_to_stderr(self):
        """--legacy 提示只能进 stderr"""
        code, out, err = run_cli("--legacy", "list")
        assert "maintenance" in err, "提示应在 stderr"
        assert "maintenance" not in out, "stdout 不应被提示污染"

    def test_default_is_legacy_notice(self):
        """默认（无标志）走 legacy，提示进 stderr"""
        code, out, err = run_cli("list")
        assert "maintenance" in err

    def test_v2_no_legacy_notice(self):
        """--v2 不得输出 legacy 提示"""
        code, out, err = run_cli("--v2", "list")
        assert "maintenance" not in err
        assert "maintenance" not in out

    def test_notice_printed_once(self):
        """每个进程只打印一次提示"""
        code, out, err = run_cli("--legacy", "list")
        count = err.count("maintenance")
        assert count == 1, f"提示应只出现一次，实际 {count} 次"


class TestVersionAndHelpDoNotPollute:
    def test_version_no_notice(self):
        """--version 不应输出 legacy 提示"""
        code, out, err = run_cli("--version")
        assert "maintenance" not in out
        assert "maintenance" not in err

    def test_help_no_notice(self):
        """--help 不应输出 legacy 提示"""
        code, out, err = run_cli("--help")
        assert "maintenance" not in out


class TestV2Subcommand:
    """验证 v2 命令组静态注册（防止动态注册 bug 回归）"""

    def test_v2_group_registered(self):
        code, out, err = run_cli("v2", "--help")
        assert code == 0
        assert "batch" in out  # v2 命令应可见

    def test_v2_batch_registered(self):
        code, out, err = run_cli("v2", "batch", "--help")
        assert code == 0

    def test_v2_history_registered(self):
        code, out, err = run_cli("v2", "history", "--help")
        assert code == 0

    def test_v2_commands_no_legacy_notice(self):
        """v2 子命令不应输出 legacy 维护提示"""
        code, out, err = run_cli("v2", "status")
        assert "maintenance" not in err
        assert "maintenance" not in out

    def test_legacy_commands_still_work(self):
        """legacy 命令仍可用"""
        code, out, err = run_cli("status")
        assert code == 0