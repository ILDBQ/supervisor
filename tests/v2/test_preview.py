"""测试自动预览环境"""

import sys, os
import tempfile
import urllib.request
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../.."))

import pytest
from core.v2.preview import PreviewManager, PreviewServer, PreviewInfo


def _make_html(tmp: str, name: str = "index.html", content: str = "<html></html>") -> str:
    path = os.path.join(tmp, name)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)
    return path


class TestPreviewServer:
    def test_start_and_serve(self):
        with tempfile.TemporaryDirectory() as tmp:
            _make_html(tmp, "index.html", "<h1>Hello Preview</h1>")

            server = PreviewServer(tmp)
            try:
                info = server.start()
                assert info.url.startswith("http://127.0.0.1:")
                assert info.port > 0
                assert "index.html" in info.files

                response = urllib.request.urlopen(f"{info.url}/index.html")
                body = response.read().decode("utf-8")
                assert "Hello Preview" in body
            finally:
                server.stop()
            assert not server.is_running()

    def test_missing_directory(self):
        with pytest.raises(FileNotFoundError):
            PreviewServer("/nonexistent/path/xyz").start()

    def test_find_free_port(self):
        port = PreviewServer._find_free_port()
        assert port > 0
        assert port < 65535


class TestPreviewManager:
    def test_create_and_stop(self):
        with tempfile.TemporaryDirectory() as tmp:
            _make_html(tmp, "page.html")
            mgr = PreviewManager(base_dir=tmp)
            try:
                info = mgr.create_preview("p1", tmp)
                assert info is not None
                assert info.status == "running"
                assert mgr.get_preview("p1") is not None
                assert mgr.stop_preview("p1")
            finally:
                mgr.stop_all()

    def test_find_html_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            sub = os.path.join(tmp, "sub")
            os.makedirs(sub)
            open(os.path.join(tmp, "a.html"), "w").close()
            open(os.path.join(sub, "b.html"), "w").close()
            open(os.path.join(tmp, "c.txt"), "w").close()

            mgr = PreviewManager(base_dir=tmp)
            html_files = mgr.find_html_files(tmp)
            assert len(html_files) == 2
            assert all(f.suffix == ".html" for f in html_files)

    def test_auto_preview_html(self):
        with tempfile.TemporaryDirectory() as tmp:
            _make_html(tmp, "index.html")
            mgr = PreviewManager(base_dir=tmp)
            try:
                info = mgr.auto_preview_html("preview1", tmp)
                assert info is not None
                assert info.status == "running"
            finally:
                mgr.stop_all()

    def test_auto_preview_no_html(self):
        with tempfile.TemporaryDirectory() as tmp:
            _make_html(tmp, "readme.txt")
            mgr = PreviewManager(base_dir=tmp)
            info = mgr.auto_preview_html("preview2", tmp)
            assert info is None

    def test_list_previews(self):
        with tempfile.TemporaryDirectory() as tmp:
            _make_html(tmp, "index.html")
            mgr = PreviewManager(base_dir=tmp)
            try:
                mgr.auto_preview_html("preview1", tmp)
                previews = mgr.list_previews()
                assert len(previews) >= 1
            finally:
                mgr.stop_all()

    def test_stop_all(self):
        with tempfile.TemporaryDirectory() as tmp:
            _make_html(tmp, "index.html")
            mgr = PreviewManager(base_dir=tmp)
            mgr.auto_preview_html("p1", tmp)
            mgr.auto_preview_html("p2", tmp)
            mgr.stop_all()
            assert len(mgr.list_previews()) == 0