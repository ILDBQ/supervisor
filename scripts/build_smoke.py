"""发布包冒烟测试 — 构建 wheel → 干净 venv 安装 → 验证可用

目的：证明发布 wheel 包含所有模块（尤其 control*），入口命令可用。
不依赖 GitHub infra，可本地运行。

用法:
    python scripts/build_smoke.py
"""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).parent.parent


def run(cmd, cwd=None, check=True, env=None):
    """运行命令并打印"""
    print(f"\n$ {' '.join(cmd)}")
    r = subprocess.run(cmd, cwd=cwd or ROOT, capture_output=True, text=True, env=env)
    if r.stdout:
        print(r.stdout[-1500:])
    if r.returncode != 0 and check:
        print(r.stderr[-1500:])
        raise SystemExit(f"命令失败: {' '.join(cmd)}")
    return r


def main():
    # Windows 下 daemon 子进程可能短暂持有 SQLite 文件，忽略清理错误
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        dist_dir = Path(tmp) / "dist"
        venv_dir = Path(tmp) / "venv"
        dist_dir.mkdir()

        print("=" * 60)
        print("1. 构建 wheel")
        print("=" * 60)
        run([sys.executable, "-m", "pip", "wheel", ".", "--no-deps", "-w", str(dist_dir)])

        wheels = list(dist_dir.glob("*.whl"))
        assert wheels, "未生成 wheel"
        print(f"\n[OK] wheel: {wheels[0].name}")

        print("\n" + "=" * 60)
        print("2. 创建干净 venv，安装 wheel（含依赖 — 真实发布安装测试）")
        print("=" * 60)
        run([sys.executable, "-m", "venv", str(venv_dir)])
        venv_python = str(venv_dir / ("Scripts/python.exe" if os.name == "nt" else "bin/python"))
        venv_pip = str(venv_dir / ("Scripts/pip.exe" if os.name == "nt" else "bin/pip"))

        # 带依赖安装 wheel（CI 无 system-site-packages 继承，必须装 deps）
        run([venv_pip, "install", str(wheels[0])])

        print("\n" + "=" * 60)
        print("3. 验证 wheel 含关键模块（control* / core.v2*）")
        print("=" * 60)
        import_check = (
            "import control.daemon, control.server, control.client, control.handlers; "
            "import control.approval_store; "
            "import core.v2.runtime, core.v2.scheduler; "
            "print('[OK] 全部关键模块可导入')"
        )
        run([venv_python, "-c", import_check])

        print("\n" + "=" * 60)
        print("4. 入口命令冒烟")
        print("=" * 60)
        sup_exe = str(venv_dir / ("Scripts/supervisor.exe" if os.name == "nt" else "bin/supervisor"))
        r = run([sup_exe, "--version"])
        assert "0.2.0" in r.stdout + r.stderr, "版本号错误"

        run([sup_exe, "--help"])
        run([sup_exe, "v2", "daemon", "--help"])

        print("\n" + "=" * 60)
        print("5. daemon 生命周期（wheel 内的 control 包）")
        print("=" * 60)
        # 用临时 HOME 避免污染真实状态
        test_home = Path(tmp) / "home"
        test_home.mkdir()
        env = dict(os.environ, HOME=str(test_home), USERPROFILE=str(test_home))
        # 启动 daemon（后台）
        daemon_proc = subprocess.Popen(
            [sup_exe, "v2", "daemon", "start"],
            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        import time
        time.sleep(3)

        # 验证锁文件存在 + daemon 可被 status 识别
        lock_info = Path(test_home) / ".supervisor" / "v2" / "control.info"
        assert lock_info.exists(), "daemon 未创建 control.info"
        print(f"[OK] daemon 已启动，control.info 存在")

        r = run([sup_exe, "v2", "daemon", "status"], env=env)
        assert "运行中" in r.stdout + r.stderr or "running" in (r.stdout + r.stderr).lower() or "IPC" in r.stdout + r.stderr

        # 停止
        run([sup_exe, "v2", "daemon", "stop"], env=env)
        time.sleep(2)
        # 确保 daemon 进程完全退出（释放文件句柄）
        for _ in range(10):
            if daemon_proc.poll() is not None:
                break
            time.sleep(0.5)
        if daemon_proc.poll() is None:
            daemon_proc.kill()
            daemon_proc.wait(timeout=5)

        print("\n" + "=" * 60)
        print("[PASS] 发布包冒烟测试全部通过")
        print("=" * 60)


if __name__ == "__main__":
    main()