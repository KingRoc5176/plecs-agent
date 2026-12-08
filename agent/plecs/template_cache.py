"""mine_templates 结果缓存（V8.0）。

为什么需要它：`mine_templates` 每次生成电路都要重新解析若干真实 .plecs，
只为找一份「该类型在这些端子上有真实连线证据」的样板。典型一次 1.36 s
（实测 2026-11-10），BUCK 生成要扫 9 个文件；模板库一自证不符就整体失败，
所以这份「证据」值得缓存。

缓存的安全语义（重要）：
- **只读模型，不写模型**：本模块只读 .plecs 的大小与修改时间，唯一写入
  是 results/cache/template_cache.json；
- **指纹覆盖全部候选文件**：list 出的每个 .plecs 的 (路径, 大小, mtime_ns)
  都进哈希。任何文件新增、删除、修改都会让指纹变化 → 缓存自动失效；
- **缓存只提供候选，不做自证**：命中后仍按原逻辑核对端子证据，
  不符就照旧报错；也就是说缓存错了只会变慢，不会让错电路通过；
- **永不因缓存失败而中断生成**：读写异常一律吞掉并退回「重新扫描」；
- 设 `PLECS_TEMPLATE_CACHE=off` 可整体关闭。
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path

# 缓存版本：payload 结构变了就 +1，老条目自动丢弃
CACHE_VERSION = 1

# 最多保留多少条不同需求的条目（LRU，按 last_used 排序）
MAX_ENTRIES = 32

CACHE_FILE_NAME = "template_cache.json"


def cache_enabled() -> bool:
    """环境开关：PLECS_TEMPLATE_CACHE=off / 0 / false 时关闭缓存。"""

    raw = os.environ.get("PLECS_TEMPLATE_CACHE", "").strip().lower()

    return raw not in ("off", "0", "false", "no")


def default_cache_path() -> Path:
    """results/cache/template_cache.json（与本项目其它产物同处 results 下）。"""

    project_root = Path(__file__).resolve().parents[2]

    return project_root / "results" / "cache" / CACHE_FILE_NAME


def file_fingerprint(paths) -> str:
    """对一组文件算指纹：路径 + 大小 + mtime_ns 全部参与哈希。

    只读 stat，不读文件内容，也不打开 .plecs。
    先按路径字符串排序：指纹只反映「这批文件是什么样」，
    不因为调用方传进来的顺序不同而变。
    """

    digest = hashlib.sha1()

    for path in sorted(Path(item) for item in paths):
        candidate = Path(path)

        try:
            stat = candidate.stat()

        except OSError:
            digest.update(b"%s|missing\n" % str(candidate).encode("utf-8"))
            continue

        digest.update(
            ("%s|%d|%d\n" % (str(candidate), stat.st_size,
                             stat.st_mtime_ns)).encode("utf-8")
        )

    return digest.hexdigest()


def load(path=None) -> dict:
    """读缓存文件；不存在、损坏或版本不符时返回空结构（不抛异常）。"""

    target = Path(path) if path is not None else default_cache_path()

    empty = {"version": CACHE_VERSION, "entries": {}}

    if not target.is_file():
        return empty

    try:
        with target.open(encoding="utf-8") as handle:
            payload = json.load(handle)

    except (OSError, ValueError):
        return empty

    if not isinstance(payload, dict):
        return empty

    if payload.get("version") != CACHE_VERSION:
        return empty

    entries = payload.get("entries")

    if not isinstance(entries, dict):
        return empty

    return {"version": CACHE_VERSION, "entries": entries}


def get_entry(data: dict, key: str, fingerprint: str) -> dict | None:
    """按键取条目；指纹不一致视为失效。返回 payload（dict）或 None。"""

    entries = data.get("entries") or {}
    entry = entries.get(key)

    if not isinstance(entry, dict):
        return None

    if entry.get("fingerprint") != fingerprint:
        return None

    payload = entry.get("payload")

    return payload if isinstance(payload, dict) else None


def set_entry(data: dict, key: str, fingerprint: str, payload: dict) -> None:
    """写入/覆盖一条条目，并按 last_used 做 LRU 截断。"""

    entries = data.setdefault("entries", {})
    entries[key] = {
        "fingerprint": fingerprint,
        "payload": payload,
        "last_used": int(payload.get("timestamp") or 0),
    }

    if len(entries) > MAX_ENTRIES:
        ordered = sorted(entries.items(),
                         key=lambda pair: pair[1].get("last_used") or 0)

        for name, _ in ordered[:len(entries) - MAX_ENTRIES]:
            entries.pop(name, None)


def save(data: dict, path=None) -> bool:
    """原子写缓存；任何异常都吞掉并返回 False（缓存失败不影响生成）。"""

    target = Path(path) if path is not None else default_cache_path()

    try:
        target.parent.mkdir(parents=True, exist_ok=True)

        fd, tmp_name = tempfile.mkstemp(
            dir=str(target.parent),
            prefix="." + target.name + "_",
            suffix=".tmp",
        )

        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(data, handle, ensure_ascii=False, indent=1)
                handle.flush()
                os.fsync(handle.fileno())

            os.replace(tmp_name, target)

        except Exception:                                      # noqa: BLE001
            try:
                os.remove(tmp_name)
            except OSError:
                pass
            raise

    except Exception:                                          # noqa: BLE001
        return False

    return True
