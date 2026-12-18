"""PLECS 安装目录解析（V8.6）：把「PLECS 装在哪个盘」从代码里挪到环境变量。

背景：本机两版 PLECS 都装在 D 盘（``D:\\PLECS4.7.5`` / ``D:\\PLECS4.8.2``），
于是元件库、模板库、工程目录的候选路径都按这两个前缀写。队友的机器上
盘符和目录名都不一样，写死的路径会直接失效（不是报错，而是「找不到」。

约定
----
环境变量 ``PLECS_INSTALL_DIR``：PLECS 安装根目录，多个用 ``os.pathsep``
（Windows 是分号）分隔，例如::

    PLECS_INSTALL_DIR=E:\\PLECS4.8.2;E:\\PLECS4.7.5

各模块自己的默认候选**原样保留在各自文件里**（未设置环境变量时行为
逐字不变），本模块只负责把环境变量解析成候选路径，由调用方决定拼在
前面（本项目统一拼在最前面，因为显式配置优先于默认猜测）。

不做的事
--------
不读注册表、不扫盘猜目录：猜出来的路径一旦错，调用方会拿到「找不到」
却不知道是猜错了。要自定义就明说，没说就用默认。
"""

from __future__ import annotations

import os
from pathlib import Path

ENV_INSTALL_DIR = "PLECS_INSTALL_DIR"

__all__ = ["ENV_INSTALL_DIR", "install_dirs", "install_subdirs", "install_files"]


def install_dirs() -> tuple[Path, ...]:
    """读 ``PLECS_INSTALL_DIR``，返回去重后的安装根目录；未设置时返回空元组。

    容错：每段两端空白与引号会被去掉（Windows 下写成 ``"E:\\PLECS4.8.2"``
    也能认），``~`` 与环境变量（如 ``%USERPROFILE%``）会被展开。
    """

    raw = os.environ.get(ENV_INSTALL_DIR, "")

    result: list[Path] = []
    seen: set[str] = set()

    for item in raw.split(os.pathsep):
        item = item.strip().strip('"').strip("'").strip()

        if not item:
            continue

        path = Path(os.path.expandvars(os.path.expanduser(item)))
        key = os.path.normcase(str(path))

        if key in seen:
            continue

        seen.add(key)
        result.append(path)

    return tuple(result)


def install_subdirs(*names: str) -> tuple[Path, ...]:
    """每个安装根目录下拼子目录（如 projects / examples）：根在外层、名字在内层。"""

    return tuple(root / name for root in install_dirs() for name in names)


def install_files(*names: str) -> tuple[Path, ...]:
    """每个安装根目录下拼文件（如 components.plecs）。"""

    return install_subdirs(*names)
