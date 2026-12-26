"""Public profile for a user-mounted SMB share. No credentials in this package."""
import json
import os
import re
import stat
import subprocess
import unicodedata
from pathlib import Path

H = Path.home().resolve()
R = H / "Library/Application Support/ProjectSync"


def norm(s):
    return unicodedata.normalize("NFC", str(s))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def relative(text):
    require(isinstance(text, str) and text and len(text) < 2048, "需要相对目录")
    parts = text.split("/")
    for p in parts:
        require(p and not p.startswith(".") and p == p.rstrip(" .")
                and not re.search(r'[\x00-\x1f:*?"<>|\\]', p), "不安全的路径")
    return Path(text)


def checked_directory(path, ancestor, device):
    current = ancestor
    for part in path.relative_to(ancestor).parts:
        current = current / part
        st = current.lstat()
        require(stat.S_ISDIR(st.st_mode) and st.st_dev == device,
                "目录包含链接或跨卷")


def mount_source(volume):
    # Compare the exact mount entry, not just whether /Volumes/<name> exists.
    entries = subprocess.check_output(["/sbin/mount", "-t", "smbfs"],
                                      timeout=8, text=True)
    suffix = " on " + str(volume) + " (smbfs,"
    rows = [s.split(suffix)[0] for s in entries.splitlines() if suffix in s]
    if not rows:
        return None
    require(len(rows) == 1 and rows[0].startswith("//"), "SMB 挂载不唯一")
    user, sep, _ = rows[0][2:].partition("@")
    require(not sep or ":" not in user, "请使用系统存储的凭据")
    return rows[0]


def validate_profile(cfg):
    volume = Path(cfg["mount"])
    require(volume.parent == Path("/Volumes") and volume.name not in ("", ".", "..")
            and str(volume) == cfg["mount"], "使用 /Volumes 下的 SMB 挂载点")
    relative(cfg["destination"])
    mapping = cfg["mapping"]
    require(isinstance(mapping, dict) and mapping, "至少配置一对目录")
    for source, target in mapping.items():
        src = relative(source)
        dst = relative(target)
        require(src.parts[0] in ("Desktop", "Documents", "Projects") and len(src.parts) >= 2,
                "仅支持用户 Desktop、Documents 或 Projects 下的子目录")
        require(dst.parts[0] in ("research", "private") and len(dst.parts) >= 2,
                "目标必须是 research 或 private 下的子目录")
        require(not norm(target).casefold().startswith("private/inbox/sync-conflicts"),
                "冲突目录由同步程序管理")
    for group in (list(mapping), list(mapping.values())):
        paths = [norm(x).casefold() + "/" for x in group]
        for i, a in enumerate(paths):
            require(not any(a.startswith(b) or b.startswith(a) for b in paths[:i]),
                    "目录之间不能重复或嵌套")
    return volume


def load_binding(state):
    st = state.lstat()
    require(stat.S_ISDIR(st.st_mode) and state.resolve() == state and
            st.st_uid == os.getuid() and st.st_mode & 0o077 == 0, "同步状态目录权限异常")
    data = json.loads((state / "identity.json").read_text())
    validate_profile(data)
    require(set(data["roots"]) == set(data["mapping"]), "需要重新核实本地目录")
    require(re.fullmatch("[0-9a-f]{64}", data["marker"]), "无效的卷标记")
    return data


def make_resolver(mapping):
    def resolve(path):
        key = next((k for k in mapping if path.startswith(k + "/")), None)
        require(key is not None, "未登记的目录")
        tail = relative(path[len(key)+1:])
        return norm(Path(mapping[key]) / tail), key
    return resolve
