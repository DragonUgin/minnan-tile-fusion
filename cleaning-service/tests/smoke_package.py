# -*- coding: utf-8 -*-
"""发布包冒烟测试：依赖可导入、服务能启动、/health 可访问。"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORT = 8799


def main():
    import numpy  # noqa: F401
    import PIL  # noqa: F401
    sys.path.insert(0, str(ROOT / "src"))
    import hz  # noqa: F401
    import py_compile
    py_compile.compile(str(ROOT / "pipeline" / "qwen_quad_clean.py"), doraise=True)

    env = dict(os.environ)
    env["HZ_HOST"] = "127.0.0.1"
    env["HZ_PORT"] = str(PORT)
    data = tempfile.mkdtemp(prefix="hz_smoke_")
    env["HZ_DATA"] = data
    proc = subprocess.Popen([sys.executable, str(ROOT / "service" / "server.py")], env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        url = f"http://127.0.0.1:{PORT}/health"
        ok = False
        deadline = time.time() + 25
        while time.time() < deadline:
            if proc.poll() is not None:
                err = proc.stderr.read().decode("utf-8", "replace")[-2000:]
                raise SystemExit("服务启动失败:\n" + err)
            try:
                with urllib.request.urlopen(url, timeout=2) as r:
                    body = r.read().decode()
                print("health:", body)
                ok = True
                break
            except Exception:
                time.sleep(0.4)
        if not ok:
            raise SystemExit("25s 内 /health 不可用")
        print("PASS: 发布包可导入、服务可启动")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


if __name__ == "__main__":
    main()
