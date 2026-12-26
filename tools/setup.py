"""Bind existing local directories to an empty, private SMB destination."""
import argparse
import json
import os
import secrets
import shutil
import sqlite3
import stat
import sys
import tempfile
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"
sys.path.insert(0, str(APP))
from routing import H, R, checked_directory, mount_source, require, validate_profile


def exclusive(p, data):
    with p.open("xb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    require(p.read_bytes() == data, "无法核对初始化文件")


def prepare(cfg):
    require(set(cfg) == {"mount", "destination", "mapping"}, "配置项不符合示例")
    volume = validate_profile(cfg)
    server = mount_source(volume)
    require(server, "请先在 Finder 挂载 SMB 共享")
    st = volume.lstat()
    require(stat.S_ISDIR(st.st_mode) and volume.resolve() == volume, "挂载点异常")
    dst = volume / cfg["destination"]
    checked_directory(dst, volume, st.st_dev)
    require(not any(dst.iterdir()), "首次绑定必须使用已有、可写、完全空白的私有子目录")
    roots = {}
    dev = H.stat().st_dev
    for name in cfg["mapping"]:
        path = H / name
        checked_directory(path, H, dev)
        require(path.resolve() == path and os.access(path, os.R_OK | os.X_OK), "源目录不可读")
        roots[name] = [dev, path.stat().st_ino]
    return dict(cfg, roots=roots, server=server, dev=dev, marker=secrets.token_hex(32))


def initialize(settings):
    require(not os.path.lexists(R), "此账户已经有同步配置，禁止覆盖")
    R.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    require(R.parent.resolve() == R.parent, "本机状态目录不可为链接")
    dst = Path(settings["mount"]) / settings["destination"]
    temp = Path(tempfile.mkdtemp(prefix=".ProjectSync-", dir=R.parent))
    try:
        exclusive(temp / "identity.json", json.dumps(settings, ensure_ascii=False).encode())
        exclusive(temp / "view.tpl", (APP / "view.tpl").read_bytes())
        db = sqlite3.connect(temp / "files.sqlite")
        try:
            with db:
                db.execute("""CREATE TABLE files(path TEXT PRIMARY KEY, dst TEXT UNIQUE,
                    n INTEGER,mt INTEGER,ino INTEGER,h TEXT,base TEXT,
                    result TEXT,remote TEXT,seen INTEGER)""")
        finally:
            db.close()
        exclusive(temp / "baseline.ok", b"empty destination\n")
        require(mount_source(Path(settings["mount"])) == settings["server"], "挂载已变化")
        require(not any(dst.iterdir()), "目标已有内容，停止")
        meta = dst / ".project-sync"
        meta.mkdir(mode=0o700)
        exclusive(meta / "sync.id", settings["marker"].encode())
        require(not os.path.lexists(R), "同步目录已存在")
        temp.rename(R)
    finally:
        if temp.exists():
            shutil.rmtree(temp)


def main():
    os.umask(0o077)
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("config", type=Path)
    cli.add_argument("--apply", action="store_true", help="create marker and local state")
    args = cli.parse_args()
    require(not os.path.lexists(R), "已有同步配置，禁止覆盖")
    settings = prepare(json.loads(args.config.read_text()))
    for source, target in settings["mapping"].items():
        print(H / source, "→", Path(settings["mount"]) / settings["destination"] / target)
    if args.apply:
        initialize(settings)
        print("配置已写入。打开应用后开始同步。")
    else:
        print("只检查映射，未写入。确认后使用 --apply。")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, sqlite3.Error) as exc:
        raise SystemExit(str(exc))
