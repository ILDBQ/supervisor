"""自动预览环境 — 检测 HTML 产出并启动本地预览服务器

当 Agent 的任务产出 HTML 页面时，自动启动一个本地 HTTP 服务器，
让用户可以立即在浏览器中查看实际效果。
"""

from __future__ import annotations

import json
import os
import socket
import threading
import webbrowser
from dataclasses import dataclass, field
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any


@dataclass
class PreviewInfo:
    """预览信息"""
    url: str
    port: int
    directory: str
    files: list[str] = field(default_factory=list)
    status: str = "running"  # running | stopped


class PreviewServer:
    """本地预览 HTTP 服务器"""

    def __init__(self, directory: str, port: int = 0):
        self._directory = Path(directory)
        self._port = port
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> PreviewInfo:
        """启动服务器"""
        if not self._directory.exists():
            raise FileNotFoundError(f"预览目录不存在: {self._directory}")

        if self._port == 0:
            self._port = self._find_free_port()

        serve_dir = str(self._directory.resolve())

        class Handler(SimpleHTTPRequestHandler):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, directory=serve_dir, **kwargs)

            def log_message(self, format, *args):
                pass  # 静默日志

        self._server = ThreadingHTTPServer(("127.0.0.1", self._port), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

        files = sorted(
            f.name for f in self._directory.iterdir()
            if f.is_file() and not f.name.startswith(".")
        )

        return PreviewInfo(
            url=f"http://127.0.0.1:{self._port}",
            port=self._port,
            directory=str(self._directory),
            files=files,
        )

    def stop(self) -> None:
        """停止服务器"""
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    def is_running(self) -> bool:
        return self._server is not None

    @staticmethod
    def _find_free_port() -> int:
        """查找空闲端口"""
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            return s.getsockname()[1]


class PreviewManager:
    """预览管理器 — 管理多个预览服务器"""

    def __init__(self, base_dir: str | None = None):
        self._base_dir = Path(base_dir or os.path.expanduser("~/.supervisor/v2/previews"))
        self._base_dir.mkdir(parents=True, exist_ok=True)
        self._servers: dict[str, PreviewServer] = {}
        self._infos: dict[str, PreviewInfo] = {}

    def create_preview(self, preview_id: str, directory: str, auto_open: bool = False) -> PreviewInfo:
        """为目录创建预览"""
        self.stop_preview(preview_id)  # 先停掉旧的

        server = PreviewServer(directory)
        info = server.start()

        self._servers[preview_id] = server
        self._infos[preview_id] = info

        # 保存预览状态
        self._save_state()

        if auto_open:
            webbrowser.open(info.url)

        return info

    def stop_preview(self, preview_id: str) -> bool:
        """停止预览"""
        server = self._servers.pop(preview_id, None)
        if server:
            server.stop()
            info = self._infos.pop(preview_id, None)
            if info:
                info.status = "stopped"
            self._save_state()
            return True
        return False

    def stop_all(self) -> None:
        """停止所有预览"""
        for preview_id in list(self._servers.keys()):
            self.stop_preview(preview_id)

    def get_preview(self, preview_id: str) -> PreviewInfo | None:
        return self._infos.get(preview_id)

    def list_previews(self) -> list[PreviewInfo]:
        return list(self._infos.values())

    def find_html_files(self, directory: str) -> list[Path]:
        """在目录中查找 HTML 文件"""
        d = Path(directory)
        if not d.exists():
            return []
        return sorted(
            f for f in d.rglob("*.html")
            if f.is_file()
        )

    def auto_preview_html(self, preview_id: str, directory: str, auto_open: bool = False) -> PreviewInfo | None:
        """自动检测 HTML 并创建预览。无 HTML 时返回 None"""
        html_files = self.find_html_files(directory)
        if not html_files:
            return None
        return self.create_preview(preview_id, directory, auto_open)

    def _save_state(self) -> None:
        """保存预览状态"""
        state_file = self._base_dir / "previews.json"
        data = {
            "previews": [
                {
                    "id": pid,
                    "url": info.url,
                    "port": info.port,
                    "directory": info.directory,
                    "files": info.files,
                    "status": info.status,
                }
                for pid, info in self._infos.items()
            ]
        }
        try:
            state_file.write_text(
                json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except Exception:
            pass