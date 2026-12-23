"""Persistent, concurrency-safe session storage under ~/.cache/draft."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TypeVar

from draft.errors import AmbiguousSessionError, SessionNotFoundError
from draft.models import Session

T = TypeVar("T")


def cache_root() -> Path:
    env = os.environ.get("DRAFT_HOME")
    if env:
        return Path(env).expanduser().resolve()
    xdg = os.environ.get("XDG_CACHE_HOME")
    base = Path(xdg).expanduser() if xdg else Path.home() / ".cache"
    return (base / "draft").resolve()


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]


def _cwd_index_file(cwd: Path) -> Path:
    return cache_root() / "cwds" / f"{_digest(str(cwd.resolve()))}.json"


def _session_file(target_path: Path) -> Path:
    return cache_root() / "sessions" / f"{_digest(str(target_path.resolve()))}.json"


@contextmanager
def _file_lock(path: Path) -> Iterator[None]:
    lock_path = path.with_name(path.name + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+", encoding="utf-8") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def _read_json(path: Path) -> dict | None:
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, data: dict) -> None:
    atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def resolve_target_arg(cwd: Path, target_arg: str) -> Path:
    cwd_resolved = cwd.resolve()
    raw_target = Path(target_arg)
    if not raw_target.suffix:
        raw_target = raw_target.with_suffix(".md")
    return (raw_target if raw_target.is_absolute() else cwd_resolved / raw_target).resolve()


def _load_active_for_dir(dir_path: Path) -> list[Path]:
    idx_file = _cwd_index_file(dir_path)
    if not idx_file.exists():
        return []
    with _file_lock(idx_file):
        data = _read_json(idx_file) or {}
    raw_active = [str(p) for p in data.get("active", []) if str(p)]
    return [Path(p) for p in raw_active if _session_file(Path(p)).exists()]


def list_active_targets(cwd: Path) -> tuple[Path | None, list[Path]]:
    cur = cwd.resolve()
    while True:
        active = _load_active_for_dir(cur)
        if active:
            return cur, active
        if cur.parent == cur:
            break
        cur = cur.parent
    return None, []


def activate_target(cwd: Path, target: Path) -> list[Path]:
    cwd_resolved = cwd.resolve()
    target_str = str(target.resolve())
    idx_file = _cwd_index_file(cwd_resolved)
    with _file_lock(idx_file):
        data = _read_json(idx_file) or {"cwd": str(cwd_resolved), "active": []}
        active = [
            str(p)
            for p in data.get("active", [])
            if str(p) and _session_file(Path(str(p))).exists()
        ]
        if target_str not in active:
            active.append(target_str)
        data["cwd"] = str(cwd_resolved)
        data["active"] = active
        _write_json(idx_file, data)
    return [Path(p) for p in active]


def deactivate_target(cwd: Path, target: Path) -> tuple[bool, list[Path]]:
    target_str = str(target.resolve())
    cur = cwd.resolve()
    while True:
        idx_file = _cwd_index_file(cur)
        if idx_file.exists():
            with _file_lock(idx_file):
                data = _read_json(idx_file) or {"cwd": str(cur), "active": []}
                active = [str(p) for p in data.get("active", []) if str(p)]
                if target_str in active:
                    remaining = [
                        p
                        for p in active
                        if p != target_str and _session_file(Path(p)).exists()
                    ]
                    data["active"] = remaining
                    _write_json(idx_file, data)
                    return True, [Path(p) for p in remaining]
        if cur.parent == cur:
            break
        cur = cur.parent
    return False, []


def format_target_label(cwd: Path, target: Path) -> str:
    try:
        return str(target.resolve().relative_to(cwd.resolve()))
    except ValueError:
        return str(target.resolve())


def resolve_session_target(cwd: Path, file_arg: str | None = None) -> Path:
    if file_arg:
        return resolve_target_arg(cwd, file_arg)
    matched_dir, active = list_active_targets(cwd)
    if not active or matched_dir is None:
        raise SessionNotFoundError(
            "当前目录及上级目录没有进行中的草稿，先运行 `draft init <file.md>`（或用 `-f <file.md>` 指定已有草稿）。"
        )
    if len(active) > 1:
        labels = [format_target_label(cwd, p) for p in active]
        raise AmbiguousSessionError(str(matched_dir), labels)
    return active[0]


def init_session(
    cwd: Path,
    target_arg: str,
    mode: str = "prose",
    goal: str = "",
    on_create: Callable[[Session, Path], None] | None = None,
) -> tuple[Session, Path, list[Path]]:
    target = resolve_target_arg(cwd, target_arg)
    sfile = _session_file(target)
    with _file_lock(sfile):
        session = Session(target=str(target), mode=mode, goal=goal)
        if on_create is not None:
            on_create(session, target)
        _write_json(sfile, session.to_dict())
    active = activate_target(cwd, target)
    return session, target, active


def load_session(cwd: Path, file_arg: str | None = None) -> Session:
    target = resolve_session_target(cwd, file_arg)
    sfile = _session_file(target)
    if not sfile.exists():
        raise SessionNotFoundError(f"找不到草稿状态文件：{target}（先运行 `draft init`）")
    with _file_lock(sfile):
        data = _read_json(sfile)
    if data is None:
        raise SessionNotFoundError(f"找不到草稿状态文件：{target}")
    return Session.from_dict(data)


def update_session(
    cwd: Path,
    file_arg: str | None,
    mutate: Callable[[Session], T],
) -> tuple[Session, T]:
    target = resolve_session_target(cwd, file_arg)
    sfile = _session_file(target)
    if not sfile.exists():
        raise SessionNotFoundError(f"找不到草稿状态文件：{target}（先运行 `draft init`）")
    with _file_lock(sfile):
        data = _read_json(sfile)
        if data is None:
            raise SessionNotFoundError(f"找不到草稿状态文件：{target}")
        session = Session.from_dict(data)
        result = mutate(session)
        _write_json(sfile, session.to_dict())
    return session, result
