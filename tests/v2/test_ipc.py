"""测试 IPC 协议 + daemon 生命周期（切片1）"""

import sys, os, json, time, tempfile, subprocess
import asyncio
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

import pytest
from control.protocol import make_request, make_response
from control.server import ControlServer
from control.client import IPCClient, IPCError
from control.handlers import register_runtime_handlers, register_approval_handlers
from adapters.base import BaseAdapter, TaskResult
from core.task import Task


class TestProtocol:
    @pytest.mark.asyncio
    async def test_request_response(self):
        req = make_request("ping", {})
        assert req["method"] == "ping"
        assert req["id"]
        resp = make_response(req["id"], True, {"pong": True})
        assert resp["ok"] is True
        assert resp["id"] == req["id"]


class TestServerAuth:
    @pytest.fixture
    async def server(self):
        srv = ControlServer(token="secret-token", port=0)
        srv.register("ping", lambda p: {"pong": True})
        port = await srv.start()
        yield srv, port
        await srv.stop()

    @pytest.mark.asyncio
    async def test_requires_auth(self, server):
        srv, port = server
        # 连接后不先认证，直接发 ping → 应被拒绝
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        from control.protocol import send_message, recv_message
        await send_message(writer, make_request("ping", {}))
        resp = await recv_message(reader)
        assert resp is not None
        assert resp["ok"] is False  # 未认证被拒绝
        assert "认证" in resp.get("error", "")
        writer.close()

    @pytest.mark.asyncio
    async def test_auth_then_ping(self, server):
        srv, port = server
        client = await IPCClient.connect("127.0.0.1", port, "secret-token")
        result = await client.call("ping")
        assert result["pong"] is True
        await client.close()

    @pytest.mark.asyncio
    async def test_wrong_token_rejected(self, server):
        srv, port = server
        with pytest.raises(IPCError):
            await IPCClient.connect("127.0.0.1", port, "wrong-token")

    @pytest.mark.asyncio
    async def test_unknown_method(self, server):
        srv, port = server
        client = await IPCClient.connect("127.0.0.1", port, "secret-token")
        with pytest.raises(IPCError, match="未知方法"):
            await client.call("nonexistent")
        await client.close()


class TestTaskViaIPC:
    """切片2：跨进程 task.submit/status/list"""

    @pytest.fixture
    async def server_with_runtime(self):
        """in-process server + 快速 MockRuntime"""
        import tempfile as _tf
        from core.v2.runtime import V2Runtime
        from tests.v2.conftest import MockRouter

        with _tf.TemporaryDirectory() as tmp:
            runtime = V2Runtime(v2_dir=tmp, router=MockRouter(success=True, output="mock"))
            srv = ControlServer(token="t2-token", port=0)
            register_runtime_handlers(srv, runtime)
            port = await srv.start()
            yield srv, port, runtime
            await srv.stop()

    @pytest.mark.asyncio
    async def test_submit_returns_task_id(self, server_with_runtime):
        srv, port, runtime = server_with_runtime
        client = await IPCClient.connect("127.0.0.1", port, "t2-token")
        result = await client.call("task.submit", {"goal": "写一个函数", "timeout": 10})
        assert result["task_id"]
        await client.close()

    @pytest.mark.asyncio
    async def test_status_after_submit(self, server_with_runtime):
        srv, port, runtime = server_with_runtime
        client = await IPCClient.connect("127.0.0.1", port, "t2-token")
        task_id = (await client.call("task.submit", {"goal": "测试任务", "timeout": 10}))["task_id"]
        status = await client.call("task.status", {"task_id": task_id})
        assert status["id"] == task_id
        assert status["goal"] == "测试任务"
        assert status["status"] in ("ready_for_review", "failed", "running")
        await client.close()

    @pytest.mark.asyncio
    async def test_list_tasks(self, server_with_runtime):
        srv, port, runtime = server_with_runtime
        client = await IPCClient.connect("127.0.0.1", port, "t2-token")
        await client.call("task.submit", {"goal": "任务A", "timeout": 10})
        await client.call("task.submit", {"goal": "任务B", "timeout": 10})
        tasks = await client.call("task.list", {"limit": 10})
        assert len(tasks) >= 2
        await client.close()

    @pytest.mark.asyncio
    async def test_status_nonexistent_error(self, server_with_runtime):
        srv, port, runtime = server_with_runtime
        client = await IPCClient.connect("127.0.0.1", port, "t2-token")
        with pytest.raises(IPCError, match="不存在"):
            await client.call("task.status", {"task_id": "nonexistent"})
        await client.close()


class SlowCancelAdapter(BaseAdapter):
    """模拟慢 Agent — 真实 spawn sleep 60，可被 cancel 杀进程"""

    name = "slow_cancel"

    def __init__(self):
        super().__init__()

    async def run(self, task: Task) -> TaskResult:
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-c", "import time; time.sleep(60)",
        )
        self._track_process(task.id, proc)
        await proc.wait()
        return TaskResult(success=True, output="done")

    async def cancel(self, task_id: str) -> bool:
        proc = self._processes.pop(task_id, None)
        if not proc:
            return False
        try:
            proc.kill()
        except Exception:
            pass
        try:
            await asyncio.wait_for(proc.wait(), timeout=5)
        except Exception:
            pass
        return True


class TestCancelViaIPC:
    """切片3：跨进程 cancel 真实终止进程"""

    @pytest.fixture
    async def server_slow(self):
        """in-process server + 慢 adapter 的 runtime"""
        import tempfile as _tf
        from core.v2.runtime import V2Runtime
        from core.v2.agent_router import AgentRouter

        with _tf.TemporaryDirectory() as tmp:
            router = AgentRouter()
            adapter = SlowCancelAdapter()
            router._adapters = {
                "slow_cancel": {
                    "instance": adapter, "name": "slow_cancel",
                    "display_name": "Slow Cancel", "capabilities": ["general"],
                    "timeout": 600,
                }
            }
            runtime = V2Runtime(v2_dir=tmp, router=router)
            srv = ControlServer(token="c3-token", port=0)
            register_runtime_handlers(srv, runtime)
            port = await srv.start()
            yield srv, port, runtime, adapter
            await srv.stop()

    @pytest.mark.asyncio
    async def test_cross_process_cancel_kills_process(self, server_slow):
        """提交慢任务 → cancel → 进程被终止 + 状态 CANCELLED"""
        srv, port, runtime, adapter = server_slow
        client = await IPCClient.connect("127.0.0.1", port, "c3-token")

        # 提交慢任务
        task_id = (await client.call("task.submit", {"goal": "慢任务", "timeout": 60}))["task_id"]
        assert task_id

        # 等待子进程真正启动
        await asyncio.sleep(0.8)
        assert len(adapter._processes) == 1, "慢任务的子进程应已启动"

        # 跨进程 cancel
        result = await client.call("task.cancel", {"task_id": task_id})
        assert result["cancelled"] is True

        # 验证：进程注册表清空（进程被杀了）
        assert len(adapter._processes) == 0, f"cancel 后仍有进程: {adapter._processes}"

        # 验证：状态 CANCELLED
        status = await client.call("task.status", {"task_id": task_id})
        assert status["status"] == "cancelled"

        await client.close()

    @pytest.mark.asyncio
    async def test_cancel_nonexistent(self, server_slow):
        srv, port, runtime, adapter = server_slow
        client = await IPCClient.connect("127.0.0.1", port, "c3-token")
        with pytest.raises(IPCError):
            await client.call("task.cancel", {"task_id": "nonexistent"})
        await client.close()

    @pytest.mark.asyncio
    async def test_runtime_shutdown_kills_tasks(self, server_slow):
        """daemon 退出时 shutdown 应取消运行中任务"""
        srv, port, runtime, adapter = server_slow
        client = await IPCClient.connect("127.0.0.1", port, "c3-token")
        task_id = (await client.call("task.submit", {"goal": "慢任务", "timeout": 60}))["task_id"]

        # 等子进程启动
        await asyncio.sleep(0.8)
        assert len(adapter._processes) == 1

        # 模拟 daemon shutdown
        cancelled = await runtime.shutdown()
        assert cancelled >= 1
        # 进程被终止
        assert len(adapter._processes) == 0, f"shutdown 后仍有进程: {adapter._processes}"
        # 状态 CANCELLED
        status = (await client.call("task.status", {"task_id": task_id}))["status"]
        assert status == "cancelled"
        await client.close()


class TestAsyncApproval:
    """切片5：跨会话异步审批"""

    @pytest.fixture
    async def server_approval(self):
        """in-process server + AsyncApprovalHandler + MockRuntime"""
        import tempfile as _tf
        from core.v2.runtime import V2Runtime
        from tests.v2.conftest import MockRouter
        from control.handlers import AsyncApprovalHandler, register_approval_handlers

        with _tf.TemporaryDirectory() as tmp:
            runtime = V2Runtime(v2_dir=tmp, router=MockRouter(success=True, output="mock"))
            handler = AsyncApprovalHandler()
            runtime.set_approval_handler(handler)

            srv = ControlServer(token="a5-token", port=0)
            register_runtime_handlers(srv, runtime)
            register_approval_handlers(srv, handler)
            port = await srv.start()
            yield srv, port, runtime, handler
            await srv.stop()

    @pytest.mark.asyncio
    async def test_dangerous_task_waits_for_approval(self, server_approval):
        """危险任务应挂起并出现在 approval.list"""
        srv, port, runtime, handler = server_approval
        client = await IPCClient.connect("127.0.0.1", port, "a5-token")

        task_id = (await client.call("task.submit", {"goal": "sudo rm -rf /etc 清理配置", "timeout": 10}))["task_id"]

        # 等待审批请求出现（后台任务走到审批点）
        pending = []
        for _ in range(40):
            result = await client.call("approval.list", {})
            pending = result.get("pending", [])
            if pending:
                break
            await asyncio.sleep(0.1)
        assert pending, "危险任务应产生待审批请求"

        await client.close()

    @pytest.mark.asyncio
    async def test_resolve_approves_and_task_resumes(self, server_approval):
        """逐个 approve 所有审批请求，任务应恢复执行并完成"""
        srv, port, runtime, handler = server_approval
        client = await IPCClient.connect("127.0.0.1", port, "a5-token")

        task_id = (await client.call("task.submit", {"goal": "sudo rm -rf /etc 清理配置", "timeout": 10}))["task_id"]

        # 循环批完所有 pending 审批（每个 step 可能都触发审批）
        approved_count = 0
        for _ in range(20):
            result = await client.call("approval.list", {})
            pending = result.get("pending", [])
            if not pending:
                # 无 pending → 检查任务是否已完成
                status = (await client.call("task.status", {"task_id": task_id}))["status"]
                if status in ("ready_for_review", "failed"):
                    break
                await asyncio.sleep(0.1)
                continue
            # 批当前第一个 pending
            req_id = pending[0]["id"]
            r = await client.call("approval.resolve", {"req_id": req_id, "approved": True})
            assert r["resolved"] is True
            approved_count += 1
            await asyncio.sleep(0.1)

        # 最终状态应为 ready_for_review
        status = (await client.call("task.status", {"task_id": task_id}))["status"]
        assert status == "ready_for_review", f"批准后任务应完成，实际 {status}（批了 {approved_count} 次）"
        await client.close()

    @pytest.mark.asyncio
    async def test_resolve_reject_blocks(self, server_approval):
        """reject 所有审批 → 任务应被阻断（failed）"""
        srv, port, runtime, handler = server_approval
        client = await IPCClient.connect("127.0.0.1", port, "a5-token")

        task_id = (await client.call("task.submit", {"goal": "sudo rm -rf /etc 清理配置", "timeout": 10}))["task_id"]

        # 循环拒绝所有 pending 审批
        rejected = 0
        for _ in range(20):
            result = await client.call("approval.list", {})
            pending = result.get("pending", [])
            if not pending:
                break
            await client.call("approval.resolve", {"req_id": pending[0]["id"], "approved": False})
            rejected += 1
            await asyncio.sleep(0.1)

        # 所有审批被拒 → 任务失败
        assert rejected >= 1, "应有审批请求被拒绝"
        status = (await client.call("task.status", {"task_id": task_id}))["status"]
        assert status == "failed", f"拒绝后任务应失败，实际 {status}"

        await client.close()

    @pytest.mark.asyncio
    async def test_resolve_unknown_req(self, server_approval):
        srv, port, runtime, handler = server_approval
        client = await IPCClient.connect("127.0.0.1", port, "a5-token")
        with pytest.raises(IPCError, match="不存在"):
            await client.call("approval.resolve", {"req_id": "nonexistent", "approved": True})
        await client.close()


class TestDurableApproval:
    """切片5 加固：审批落库 + daemon 重启后可见"""

    def _make_handler(self, tmp):
        from control.approval_store import ApprovalStore
        from control.handlers import AsyncApprovalHandler
        store = ApprovalStore(db_path=os.path.join(tmp, "approvals.db"))
        return AsyncApprovalHandler(store=store), store

    @pytest.mark.asyncio
    async def test_approval_persisted_across_restart(self):
        """审批请求落库后，新 handler（模拟重启）仍可见"""
        import tempfile as _tf
        from core.v2.runtime import V2Runtime
        from tests.v2.conftest import MockRouter

        # Windows 下 SQLite WAL 文件偶发在 tempdir 清理时仍被锁，忽略清理错误
        with _tf.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            # 第一个 daemon 实例：提交危险任务，产生审批
            runtime = V2Runtime(v2_dir=tmp, router=MockRouter(success=True, output="mock"))
            handler1, store1 = self._make_handler(tmp)
            runtime.set_approval_handler(handler1)
            store2 = None

            srv = ControlServer(token="da-token", port=0)
            register_runtime_handlers(srv, runtime)
            register_approval_handlers(srv, handler1)
            port = await srv.start()

            try:
                client = await IPCClient.connect("127.0.0.1", port, "da-token")
                task_id = (await client.call("task.submit", {"goal": "sudo rm -rf /etc 清理", "timeout": 10}))["task_id"]

                # 等审批请求落库
                req_id = None
                for _ in range(40):
                    result = await client.call("approval.list", {})
                    pending = result.get("pending", [])
                    if pending:
                        req_id = pending[0]["id"]
                        break
                    await asyncio.sleep(0.1)
                assert req_id

                # 模拟 daemon 重启：新 handler + 同一 store，仍能看到 pending
                handler2, store2 = self._make_handler(tmp)
                assert handler2.pending_count() >= 1
                pending = handler2.list_pending()
                assert any(p["id"] == req_id for p in pending), "重启后审批请求应仍可见"

                # 重启后决议：标记落库（无 live 任务）
                resolved = handler2.resolve(req_id, approved=True)
                assert resolved
                assert handler2.pending_count() == 0

                await client.close()
            finally:
                await srv.stop()
                # 逆序关闭（先关后开的连接，避免多连接下 WAL 锁文件）
                for st in (store2, store1):
                    if st is not None:
                        st.close()

    def test_store_save_and_resolve(self):
        """ApprovalStore 基础 CRUD"""
        import tempfile as _tf
        with _tf.TemporaryDirectory() as tmp:
            handler, store = self._make_handler(tmp)
            try:
                store.save("req-1", "attempt-1", "COMMAND_EXEC", "sudo x", "R4", "危险")
                assert store.pending_count() == 1
                assert len(store.list_pending()) == 1
                store.mark_resolved("req-1", "approved")
                assert store.pending_count() == 0
                assert store.get("req-1")["status"] == "approved"
            finally:
                store.close()


class TestDaemonLifecycle:
    """通过子进程验证 daemon start → ping → stop"""

    def _start_daemon(self, tmp_home: str) -> subprocess.Popen:
        """在临时 HOME 下启动 daemon（前台，后台进程）"""
        env = dict(os.environ, HOME=tmp_home, USERPROFILE=tmp_home)
        return subprocess.Popen(
            [sys.executable, "-m", "cli.main", "v2", "daemon", "start"],
            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )

    def _read_lock(self, tmp_home: str) -> dict | None:
        lock_file = os.path.join(tmp_home, ".supervisor", "v2", "control.info")
        if not os.path.exists(lock_file):
            return None
        return json.loads(open(lock_file).read())

    @pytest.mark.asyncio
    async def test_start_ping_stop(self):
        """daemon 启动 → 锁文件出现 → IPC ping → 停止 → 锁清理"""
        if os.name != "nt":
            pytest.skip("子进程 daemon 测试当前聚焦 Windows 环境")
        with tempfile.TemporaryDirectory() as tmp:
            proc = self._start_daemon(tmp)
            try:
                # 等待锁文件出现
                lock = None
                for _ in range(40):
                    lock = self._read_lock(tmp)
                    if lock and lock.get("port"):
                        break
                    await asyncio.sleep(0.25)
                assert lock and lock.get("port"), "daemon 未创建带端口的锁文件"
                assert lock["token"]

                # IPC ping（单个事件循环内）
                client = await IPCClient.connect("127.0.0.1", lock["port"], lock["token"])
                result = await client.call("ping")
                assert result["pong"] is True

                # 请求停止
                await client.call("daemon.shutdown")
                await client.close()

                # 等待进程退出 + 锁清理
                await asyncio.to_thread(proc.wait, 10)
                for _ in range(20):
                    if not self._read_lock(tmp):
                        break
                    await asyncio.sleep(0.25)
                assert not self._read_lock(tmp), "停止后锁文件应被清理"
            finally:
                if proc.poll() is None:
                    proc.kill()