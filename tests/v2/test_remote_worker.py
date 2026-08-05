"""测试 mTLS + 远程 Worker 协议（本地双进程验证）"""

import sys, os, tempfile
import asyncio
from types import SimpleNamespace
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

import pytest
from core.v2.mtls import CertManager
from worker.remote_worker import WorkerClient, ControlPlaneServer


# mTLS 测试依赖 openssl 系统工具；缺失时跳过（不报 error）
pytestmark = pytest.mark.skipif(
    not CertManager.check_openssl(),
    reason="系统缺少 openssl，跳过 mTLS/远程 Worker 测试",
)


@pytest.fixture
def certs():
    """生成测试证书"""
    with tempfile.TemporaryDirectory() as tmp:
        mgr = CertManager(cert_dir=tmp)
        bundle = mgr.generate()
        assert os.path.exists(bundle.ca_cert)
        assert os.path.exists(bundle.server_cert)
        assert os.path.exists(bundle.client_cert)
        yield mgr


class TestCertManager:
    def test_generate_certs(self, certs):
        bundle = certs.cert_paths()
        for p in [bundle.ca_cert, bundle.server_cert, bundle.server_key,
                  bundle.client_cert, bundle.client_key]:
            assert os.path.exists(p), f"证书缺失: {p}"

    def test_certs_exist(self, certs):
        assert certs.certs_exist()

    def test_idempotent_generate(self, certs):
        """重复生成不覆盖"""
        bundle1 = certs.cert_paths()
        content1 = open(bundle1.ca_cert).read()
        certs.generate()  # 不强制，应返回现有
        content2 = open(bundle1.ca_cert).read()
        assert content1 == content2

    def test_create_contexts(self, certs):
        server_ctx = certs.create_server_context()
        client_ctx = certs.create_client_context()
        assert server_ctx is not None
        assert client_ctx is not None


class TestRemoteWorker:
    @pytest.mark.asyncio
    async def test_full_flow(self, certs):
        """完整链路：控制平面 ↔ Worker（mTLS）→ 执行 → 结果"""
        server_ctx = certs.create_server_context()
        client_ctx = certs.create_client_context()

        server = ControlPlaneServer(server_ctx, port=0)
        await server.start()
        port = server.port

        worker = WorkerClient(client_ctx, worker_id="test-worker-1")

        # 定义执行器（模拟 Worker 执行）
        async def mock_executor(goal):
            return SimpleNamespace(success=True, output=f"结果: {goal}", error="")

        worker.set_executor(mock_executor)

        connected = await worker.connect("127.0.0.1", port)
        assert connected, "Worker 无法通过 mTLS 连接"

        # 等待注册完成
        await asyncio.sleep(0.2)
        assert "test-worker-1" in server.connected_workers()

        # 启动 worker 服务循环
        serve_task = asyncio.create_task(worker.serve())

        # 下发执行命令
        await server.send_execute("test-worker-1", "attempt-1", "写一个函数")

        # 等待结果
        result = await server.wait_result(timeout=10)
        assert result is not None
        assert result["type"] == "execute_result"
        assert result["attempt_id"] == "attempt-1"
        assert result["success"] is True
        assert "写一个函数" in result["output"]

        # 心跳
        await worker.heartbeat(load=1)
        await asyncio.sleep(0.2)
        info = server.worker_info("test-worker-1")
        assert info is not None
        assert info["load"] == 1

        serve_task.cancel()
        await worker.close()
        await server.stop()

    @pytest.mark.asyncio
    async def test_unauthenticated_rejected(self, certs):
        """无客户端证书的客户端不能被注册为 Worker"""
        server_ctx = certs.create_server_context()
        server = ControlPlaneServer(server_ctx, port=0)
        await server.start()

        # 用不含客户端证书的上下文连接
        import ssl as ssl_mod
        bad_ctx = ssl_mod.SSLContext(ssl_mod.PROTOCOL_TLS_CLIENT)
        bad_ctx.check_hostname = False
        bad_ctx.load_verify_locations(certs.cert_paths().ca_cert)

        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection("127.0.0.1", server.port, ssl=bad_ctx),
                timeout=5,
            )
            # 尝试注册
            import json
            writer.write(json.dumps({
                "type": "register",
                "worker_id": "bad-worker",
                "capabilities": ["general"],
            }).encode("utf-8") + b"\n")
            await writer.drain()
            # 应收到 rejected 或连接被关闭
            response = await asyncio.wait_for(reader.readline(), timeout=5)
            if response:
                msg = json.loads(response.decode("utf-8"))
                assert msg.get("type") == "rejected", f"应被拒绝，实际: {msg}"
            writer.close()
        except Exception:
            pass  # 连接被拒绝也是正确的

        # 未认证的 Worker 不应出现在已连接列表
        await asyncio.sleep(0.3)
        assert "bad-worker" not in server.connected_workers()
        await server.stop()