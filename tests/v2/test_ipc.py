"""测试 IPC 协议 + daemon 生命周期（切片1）"""

import sys, os, json, time, tempfile, subprocess
import asyncio
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

import pytest
from control.protocol import make_request, make_response
from control.server import ControlServer
from control.client import IPCClient, IPCError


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
        lock_file = os.path.join(tmp_home, ".supervisor", "v2", "control.lock")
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