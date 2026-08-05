"""mTLS — 自签名证书生成 + 双向认证

使用 openssl 生成 CA / 服务端 / 客户端证书，
Python ssl 模块实现双向认证（CERT_REQUIRED）。
"""

from __future__ import annotations

import os
import ssl
import subprocess
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class CertBundle:
    """证书包路径"""
    ca_cert: str
    server_cert: str
    server_key: str
    client_cert: str
    client_key: str

    def cert_dir(self) -> str:
        return os.path.dirname(self.ca_cert)


class CertManager:
    """证书管理器 — 生成和加载 mTLS 证书"""

    @staticmethod
    def check_openssl() -> bool:
        """检查 openssl 是否可用（Windows 可能未在 PATH）"""
        import shutil
        return shutil.which("openssl") is not None

    def __init__(self, cert_dir: str | None = None):
        self._cert_dir = Path(cert_dir or os.path.expanduser("~/.supervisor/v2/certs"))
        self._cert_dir.mkdir(parents=True, exist_ok=True)

    def cert_paths(self) -> CertBundle:
        """返回证书路径"""
        return CertBundle(
            ca_cert=str(self._cert_dir / "ca.crt"),
            server_cert=str(self._cert_dir / "server.crt"),
            server_key=str(self._cert_dir / "server.key"),
            client_cert=str(self._cert_dir / "client.crt"),
            client_key=str(self._cert_dir / "client.key"),
        )

    def certs_exist(self) -> bool:
        """检查证书是否已生成"""
        bundle = self.cert_paths()
        return all(os.path.exists(p) for p in [
            bundle.ca_cert, bundle.server_cert, bundle.server_key,
            bundle.client_cert, bundle.client_key,
        ])

    def generate(self, force: bool = False) -> CertBundle:
        """生成自签名证书（幂等：已存在则不重复生成）"""
        bundle = self.cert_paths()
        if self.certs_exist() and not force:
            return bundle

        # 1. CA 私钥 + 证书
        self._openssl_quiet([
            "req", "-x509", "-newkey", "rsa:2048", "-days", "3650",
            "-nodes", "-keyout", str(self._cert_dir / "ca.key"),
            "-out", bundle.ca_cert, "-subj", "/CN=Supervisor-CA",
        ])

        # 2. 服务端证书（签自 CA）
        self._openssl_quiet([
            "req", "-newkey", "rsa:2048", "-days", "365",
            "-nodes", "-keyout", bundle.server_key,
            "-out", str(self._cert_dir / "server.csr"),
            "-subj", "/CN=localhost",
        ])
        self._openssl_quiet([
            "x509", "-req", "-in", str(self._cert_dir / "server.csr"),
            "-CA", bundle.ca_cert, "-CAkey", str(self._cert_dir / "ca.key"),
            "-CAcreateserial", "-out", bundle.server_cert, "-days", "365",
        ])

        # 3. 客户端证书（签自 CA）
        self._openssl_quiet([
            "req", "-newkey", "rsa:2048", "-days", "365",
            "-nodes", "-keyout", bundle.client_key,
            "-out", str(self._cert_dir / "client.csr"),
            "-subj", "/CN=supervisor-worker",
        ])
        self._openssl_quiet([
            "x509", "-req", "-in", str(self._cert_dir / "client.csr"),
            "-CA", bundle.ca_cert, "-CAkey", str(self._cert_dir / "ca.key"),
            "-CAcreateserial", "-out", bundle.client_cert, "-days", "365",
        ])

        # 清理 CSR
        for f in ["server.csr", "client.csr"]:
            p = self._cert_dir / f
            if p.exists():
                p.unlink()

        return bundle

    def create_server_context(self) -> ssl.SSLContext:
        """创建 mTLS 服务端上下文（要求客户端证书）"""
        bundle = self.cert_paths()
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(bundle.server_cert, bundle.server_key)
        context.load_verify_locations(bundle.ca_cert)
        context.verify_mode = ssl.CERT_REQUIRED
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        return context

    def create_client_context(self) -> ssl.SSLContext:
        """创建 mTLS 客户端上下文（验证服务端证书 + 提供客户端证书）"""
        bundle = self.cert_paths()
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.load_verify_locations(bundle.ca_cert)
        context.load_cert_chain(bundle.client_cert, bundle.client_key)
        context.check_hostname = False  # 本地测试用 IP
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        return context

    @staticmethod
    def _openssl_quiet(args: list[str]) -> None:
        """静默运行 openssl"""
        subprocess.run(
            ["openssl"] + args,
            check=True, capture_output=True, timeout=30,
        )

    @staticmethod
    def _run_openssl(args: list[str]) -> None:
        subprocess.run(["openssl"] + args, check=True, capture_output=True, timeout=30)