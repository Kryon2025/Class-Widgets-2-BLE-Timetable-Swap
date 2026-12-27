# -*- coding: utf-8 -*-
"""按需解包随插件分发的 bleak / winrt 运行库。

cw-plugin-pack 打包时会忽略 *.pyd，并会用打包机的 Python 版本安装依赖，
而 CW2 宿主是 PyInstaller 冻结的 Python 3.12。为了在宿主里直接用 bleak 访问
Windows BLE，这里把预先准备好的纯 Python + 带 ABI 标签的 winrt 扩展（cp312、
cp313 两套）存成 vendor/winrt_runtime.cwlib（zip），首次启用时解包到用户数据目录，
再把该目录加入 sys.path。这样不会污染插件安装目录，也不受打包器忽略 *.pyd 影响。
"""
from __future__ import annotations

import os
import shutil
import sys
import zipfile
from pathlib import Path
from typing import Optional

ARCHIVE_NAME = "winrt_runtime.cwlib"
READY_MARKER = ".ready"
RUNTIME_DIR_NAME = "watchbridge_runtime"


def default_data_dir() -> Path:
    """CW2 的用户数据目录（与宿主 WORK_PATH 一致，优先用宿主常量）。"""
    try:
        from src.core.storage.directories import WORK_PATH  # type: ignore
        return Path(WORK_PATH)
    except Exception:
        pass
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return Path(local) / "Class_Widgets_2"
    return Path.home() / ".class_widgets_2"


def runtime_dir(data_dir: Optional[Path] = None) -> Path:
    base = Path(data_dir) if data_dir is not None else default_data_dir()
    return base / RUNTIME_DIR_NAME


def ensure_runtime(plugin_dir: Path, data_dir: Optional[Path] = None) -> Path:
    """解包 vendor 运行库（幂等），返回可加入 sys.path 的目录。"""
    archive = Path(plugin_dir) / "vendor" / ARCHIVE_NAME
    if not archive.is_file():
        raise FileNotFoundError(f"缺少蓝牙运行库: {archive}")
    target = runtime_dir(data_dir)
    marker = target / READY_MARKER
    stamp = f"{archive.stat().st_size}:{int(archive.stat().st_mtime)}"
    try:
        if marker.is_file() and marker.read_text(encoding="utf-8").strip() == stamp:
            return target
    except OSError:
        pass
    # 重新解包：先解到临时目录再替换，避免半成品被导入
    tmp = target.with_name(target.name + ".tmp")
    if tmp.exists():
        shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive, "r") as zf:
        for member in zf.infolist():
            name = member.filename
            if not name or name.startswith("/") or ".." in Path(name).parts or ":" in name:
                continue
            zf.extract(member, tmp)
    (tmp / READY_MARKER).write_text(stamp, encoding="utf-8")
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)
    try:
        tmp.replace(target)
    except OSError:
        # 文件被占用时退化为原地使用临时目录
        target = tmp
    return target


def activate_runtime(plugin_dir: Path, data_dir: Optional[Path] = None) -> tuple[bool, str]:
    """解包并把运行库加入 sys.path；返回 (是否成功, 说明)。"""
    try:
        target = ensure_runtime(plugin_dir, data_dir)
        path_str = str(target)
        if path_str not in sys.path:
            sys.path.insert(0, path_str)
        return True, path_str
    except Exception as exc:  # noqa: BLE001
        return False, f"{exc.__class__.__name__}: {exc}"


def import_bleak():
    """导入 bleak，返回 (module, error_text)。"""
    try:
        import bleak  # type: ignore
        return bleak, ""
    except Exception as exc:  # noqa: BLE001
        return None, f"{exc.__class__.__name__}: {exc}"
