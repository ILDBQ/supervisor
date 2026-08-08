"""确定性 Windows .cmd shim 回归测试

背景：npm 安装的 CLI（claude/codex/opencode）在 Windows 是 .CMD 批处理，
create_subprocess_exec 无法直接执行，必须经 cmd.exe 包装（resolve_exec_args）。
本测试用动态生成的临时 .cmd 验证该路径，不依赖真实 Agent/账号/网络。
"""

import sys, os, tempfile
import asyncio
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

import pytest
from worker.process_wrapper import ProcessWrapper


def _make_cmd_script(tmp: str, name: str, content: str) -> str:
    """在 tmp 下创建一个 .cmd 脚本，返回完整路径"""
    path = os.path.join(tmp, name)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)
    return path


class TestCmdShim:
    def test_resolve_cmd_wraps_on_windows(self):
        """Windows 上 .cmd 应被 cmd.exe 包装"""
        args = ["C:/test/agent.cmd", "-p", "hello"]
        resolved = ProcessWrapper.resolve_exec_args(args)
        if os.name == "nt":
            assert resolved[0] == "cmd"
            assert resolved[1] == "/c"
            assert resolved[2:] == args
        else:
            # 非 Windows 不包装
            assert resolved == args

    def test_resolve_non_cmd_unchanged(self):
        """非 .cmd 命令不包装"""
        args = ["python", "-c", "print(1)"]
        resolved = ProcessWrapper.resolve_exec_args(args)
        assert resolved == args

    @pytest.mark.asyncio
    async def test_cmd_script_launches_and_outputs(self):
        """临时 .cmd 能通过 resolve_exec_args 启动并拿到输出"""
        if os.name != "nt":
            pytest.skip("仅 Windows 验证 .cmd shim")
        with tempfile.TemporaryDirectory() as tmp:
            script = _make_cmd_script(
                tmp, "echo_agent.cmd",
                "@echo off\r\necho HELLO_FROM_CMD_SHIM\r\n",
            )
            wrapper = ProcessWrapper()
            result = await wrapper.run(
                [script, "arg1"], task_id="cmd-shim", timeout=10
            )
            # 必须真实启动并成功，绝不允许 returncode=-1 假绿
            assert result.returncode == 0, f"returncode={result.returncode}, stderr={result.stderr}"
            assert "HELLO_FROM_CMD_SHIM" in result.stdout

    @pytest.mark.asyncio
    async def test_cmd_timeout_kills_and_cleans(self):
        """慢 .cmd 超时后进程被终止，进程注册表清空"""
        if os.name != "nt":
            pytest.skip("仅 Windows 验证 .cmd shim")
        with tempfile.TemporaryDirectory() as tmp:
            # ping -n 10 是可靠 Windows 慢命令（timeout 可能被 PATH 里 Unix 版覆盖），
            # 超时 2s 杀掉 cmd 后，ping 孤儿最迟 10s 自灭
            script = _make_cmd_script(
                tmp, "slow_agent.cmd",
                "@echo off\r\nping -n 10 127.0.0.1 >nul\r\necho SHOULD_NOT_APPEAR\r\n",
            )
            wrapper = ProcessWrapper()
            start = asyncio.get_event_loop().time()
            result = await wrapper.run([script], task_id="cmd-slow", timeout=2)
            elapsed = asyncio.get_event_loop().time() - start
            # 硬超时：2s 超时，~5s 内返回
            assert elapsed < 10, f"应硬超时返回，实际 {elapsed:.1f}s"
            # 进程被终止（超时或取消）
            assert result.cancelled or result.returncode != 0
            # 输出不应包含慢脚本的最终 echo
            assert "SHOULD_NOT_APPEAR" not in result.stdout
            # 进程注册表清空（无孤儿）
            assert len(wrapper._processes) == 0, f"存在孤儿进程: {wrapper._processes}"

    @pytest.mark.asyncio
    async def test_missing_cmd_returns_nonzero(self):
        """不存在的 .cmd 经 cmd 包装后返回非 0（不是假绿的 -1）"""
        wrapper = ProcessWrapper()
        result = await wrapper.run(["C:/nonexistent_xyz.cmd"], task_id="missing", timeout=5)
        # cmd /c 找不到文件 → 返回非 0。关键：绝不是 returncode==0 假绿
        assert result.returncode != 0