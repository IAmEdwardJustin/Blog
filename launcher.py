"""Open only this copy of Studio and never terminate an unrelated listener."""
import hashlib
import json
from pathlib import Path
import socket
import subprocess
import sys
import urllib.request
import webbrowser

BASE=Path(__file__).resolve().parent
URL="http://127.0.0.1:18647/"
IDENTITY=hashlib.sha256(str(BASE).casefold().encode()).hexdigest()
VERSION=hashlib.sha256(b"".join(f.read_bytes() for f in sorted(BASE.glob("*.py")))).hexdigest()


def main():
    try:
        with socket.create_connection(("127.0.0.1",18647),timeout=2):
            pass
    except (ConnectionRefusedError, TimeoutError, socket.timeout, ConnectionResetError):
        return subprocess.call([sys.executable,"-B","studio.py","--port","18647"],cwd=BASE)
    try:
        with urllib.request.urlopen(URL+"api/instance",timeout=3) as r:
            status=json.loads(r.read(4096))
        if status["identity"]!=IDENTITY:
            raise ValueError()
    except (OSError,ValueError,KeyError):
        print("18647 已被其他目录或旧版服务占用。请保存修改并关闭原服务再启动。未结束任何进程。")
        return 1
    if status["version"]!=VERSION:
        print("后台需要重启。先保存所有窗口，在站点管理中停止旧服务，再双击启动器。")
    if status["pending"] or status["scheduled"]:
        print("请在文章管理核对待推送任务与排期。")
    webbrowser.open(URL)
    return int(status["version"]!=VERSION)


if __name__=="__main__":
    raise SystemExit(main())
