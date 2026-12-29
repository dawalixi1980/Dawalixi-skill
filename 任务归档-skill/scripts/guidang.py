#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""guidang.py — 任务归档引擎（guidang.skill 的核心脚本）。

能力：
  scan     扫描工作区：未归档文件/目录、既有归档、canvas、任务笔记
  plan     生成可编辑的归档计划（单工程 / 多工程回填）
  archive  按计划归档：dry-run 预演、move/copy、冲突保护、清单、索引、校验
  restore  按 run_id 回滚一次归档
  index    重建归档索引
  note     记录任务过程中的新要求/约束/决策（供 canvas 与清单使用）

设计原则：不覆盖、不删除、可预演、可回滚、同工程合并、多工程按名称分桶。
只依赖 Python 标准库。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unicodedata
import uuid
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

try:  # Windows 管道/控制台统一 UTF-8，避免中文乱码
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

VERSION = "1.0.0"
DEFAULT_ARCHIVE = "归档文件夹"
ARCHIVE_NAMES = ["归档文件夹", "归档文件", "成果归档", "投标成果归档", "归档", "Archive", "archive", "_归档"]
STANDARD_CATEGORIES = [
    "01_目标文件",
    "02_成果文件",
    "03_源文件",
    "04_处理脚本",
    "05_核查记录",
    "06_工作流",
    "07_过程文件",
]
CATEGORY_HINTS = {
    "01_目标文件": "输入原件（只读，不覆盖）",
    "02_成果文件": "最终交付物",
    "03_源文件": "模板/素材/签章/字体等源资产",
    "04_处理脚本": "可复用的处理脚本",
    "05_核查记录": "日志、报告、预览图、联系表",
    "06_工作流": "canvas 与工作流说明",
    "07_过程文件": "中间稿、测试、备份、草稿",
}
SKIP_DIRS = {
    ".obsidian",
    ".git",
    ".svn",
    ".hg",
    ".guidang",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    "env",
    ".idea",
    ".vscode",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "$RECYCLE.BIN",
    "System Volume Information",
}
SKIP_FILES = {".DS_Store", "Thumbs.db", "desktop.ini", "~$"}
RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *{f"COM{i}" for i in range(1, 10)},
    *{f"LPT{i}" for i in range(1, 10)},
}
STATE_DIR = ".guidang"
INDEX_NAME = "归档索引.md"
MANIFEST_NAME = "归档清单.md"
RECORD_NAME = "_归档记录.json"
PROJECT_RE = re.compile(r"^(\d{1,3})([\s_\-\.、]*)(.+)$", re.UNICODE)
ILLEGAL_FS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


# ==========================================================================
# 基础工具
# ==========================================================================
def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def stamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def abort(message: str, code: int = 2) -> "NoReturn":
    print(f"❌ {message}", file=sys.stderr)
    raise SystemExit(code)


def eprint(*args: Any) -> None:
    print(*args, file=sys.stderr)


def norm(path: str | os.PathLike[str]) -> str:
    return os.path.normpath(os.path.abspath(os.path.expanduser(str(path))))


def wp(path: str | os.PathLike[str]) -> str:
    """Windows 长路径前缀；其他平台原样返回。"""
    p = norm(path)
    if os.name != "nt" or len(p) < 240 or p.startswith("\\\\?\\"):
        return p
    if p.startswith("\\\\"):
        return "\\\\?\\UNC\\" + p[2:]
    return "\\\\?\\" + p


def exists(path: str | os.PathLike[str]) -> bool:
    return os.path.exists(wp(path))


def isdir(path: str | os.PathLike[str]) -> bool:
    return os.path.isdir(wp(path))


def isfile(path: str | os.PathLike[str]) -> bool:
    return os.path.isfile(wp(path))


def is_relative_to(child: str, parent: str) -> bool:
    try:
        c = os.path.normcase(norm(child))
        p = os.path.normcase(norm(parent))
        return os.path.commonpath([c, p]) == p
    except ValueError:
        return False


def is_junction(path: str | os.PathLike[str]) -> bool:
    return bool(os.name == "nt" and hasattr(os.path, "isjunction") and os.path.isjunction(str(path)))


def relpath(path: str, start: str) -> str:
    try:
        return os.path.relpath(path, start)
    except ValueError:
        return path


def human_size(num: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(num) < 1024 or unit == "TB":
            return f"{num:.0f} {unit}" if unit == "B" else f"{num:.1f} {unit}"
        num /= 1024
    return f"{num:.1f} TB"


def file_size(path: str) -> int:
    try:
        return os.path.getsize(wp(path))
    except OSError:
        return 0


def dir_size(path: str) -> int:
    total = 0
    for base, _dirs, files in os.walk(wp(path)):
        for name in files:
            total += file_size(os.path.join(base, name))
    return total


def count_files(path: str) -> int:
    return sum(len(files) for _base, _dirs, files in os.walk(wp(path)))


def sha256_file(path: str, chunk: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with open(wp(path), "rb") as f:
        while True:
            block = f.read(chunk)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


def hash_or_none(path: str, mode: str, size: int | None = None) -> str | None:
    """mode: always / auto / never。auto 只对 <=64MB 的普通文件取哈希。"""
    if mode == "never" or not isfile(path):
        return None
    size = file_size(path) if size is None else size
    if mode == "auto" and size > 64 * 1024 * 1024:
        return None
    try:
        return sha256_file(path)
    except OSError:
        return None


def read_json(path: str) -> Any:
    with open(wp(path), "r", encoding="utf-8-sig") as f:
        return json.load(f)


def write_text(path: str, text: str) -> None:
    os.makedirs(wp(os.path.dirname(norm(path))), exist_ok=True)
    with open(wp(path), "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def write_json(path: str, data: Any) -> None:
    write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def safe_folder_name(name: str, max_len: int = 96) -> str:
    name = unicodedata.normalize("NFKC", str(name)).strip()
    name = ILLEGAL_FS.sub("_", name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    if not name:
        name = "待确认工程"
    if name.upper().split(".")[0] in RESERVED_NAMES:
        name = "_" + name
    if len(name) > max_len:
        name = name[:max_len].rstrip(" .")
    return name


def safe_category(cat: str) -> bool:
    if not isinstance(cat, str) or not cat.strip():
        return False
    if cat in (".", "..") or os.path.isabs(cat):
        return False
    if "/" in cat or "\\" in cat:
        return False
    if ILLEGAL_FS.search(cat):
        return False
    if cat.endswith(" ") or cat.endswith("."):
        return False
    return True


def normalize_key(name: str) -> str:
    s = unicodedata.normalize("NFKC", str(name)).casefold()
    s = PROJECT_RE.sub(lambda m: m.group(3), s)
    s = re.sub(r"[\s_\-\.·]+", "", s)
    return s


def parse_since(value: str | None) -> float | None:
    if not value:
        return None
    value = value.strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%Y/%m/%d", "%Y/%m/%d %H:%M"):
        try:
            return datetime.strptime(value, fmt).timestamp()
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(value).timestamp()
    except ValueError:
        abort(f"--since 格式无法识别：{value}（示例 2026-12-10 或 '2026-12-10 14:00'）")


def fmt_ts(ts: float | None) -> str:
    if not ts:
        return ""
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


def walk_files(root: str, skip_names: set[str] | None = None, max_files: int = 200_000) -> list[str]:
    """递归列文件；不跟随符号链接/junction；跳过系统/工具目录。"""
    skip_names = set(skip_names or set()) | SKIP_DIRS
    root = norm(root)
    result: list[str] = []
    if isfile(root):
        return [root]
    for base, dirs, files in os.walk(wp(root), followlinks=False):
        base_norm = base
        dirs[:] = [
            d
            for d in dirs
            if not d.startswith(".")
            and d.casefold() not in {s.casefold() for s in skip_names}
            and not is_junction(os.path.join(base_norm, d))
            and not os.path.islink(os.path.join(base_norm, d))
        ]
        for name in files:
            if name in SKIP_FILES or name.startswith("~$") or name.startswith("."):
                continue
            result.append(os.path.join(base_norm, name))
            if len(result) >= max_files:
                return result
    return result


# ==========================================================================
# 工作区 / 归档根探测
# ==========================================================================
def archive_dir_name(root: str) -> str:
    root = norm(root)
    try:
        entries = [e for e in os.scandir(wp(root)) if e.is_dir(follow_symlinks=False)]
    except OSError:
        return DEFAULT_ARCHIVE
    by_case = {e.name.casefold(): e.name for e in entries}
    for cand in ARCHIVE_NAMES:
        hit = by_case.get(cand.casefold())
        if hit:
            return hit
    fuzzy = [e.name for e in entries if "归档" in e.name and not re.match(r"^\d", e.name)]
    if fuzzy:
        return sorted(fuzzy, key=lambda s: (len(s), s))[0]
    return DEFAULT_ARCHIVE


def has_archive_dir(root: str) -> bool:
    name = archive_dir_name(root)
    return isdir(os.path.join(root, name))


def find_workspace_root(start: str | os.PathLike[str] = ".") -> str:
    """从当前目录向上找 .obsidian/.git/.guidang/已有归档目录；都没有则用起点。"""
    start_abs = norm(start)
    cur = start_abs
    while True:
        if (
            isdir(os.path.join(cur, ".obsidian"))
            or isdir(os.path.join(cur, ".git"))
            or isdir(os.path.join(cur, STATE_DIR))
            or has_archive_dir(cur)
        ):
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            return start_abs
        cur = parent


def resolve_context(root_arg: str | None) -> tuple[str, str, str]:
    """返回 (workspace_root, archive_dir_name, archive_root_abs)。"""
    if root_arg:
        if not isdir(root_arg):
            abort(f"--root 不存在或不是目录：{root_arg}")
        root = find_workspace_root(root_arg)
    else:
        root = find_workspace_root(".")
    name = archive_dir_name(root)
    return root, name, os.path.join(root, name)


# ==========================================================================
# 既有归档解析
# ==========================================================================
def parse_projects(archive_root: str) -> list[dict[str, Any]]:
    if not isdir(archive_root):
        return []
    out: list[dict[str, Any]] = []
    try:
        entries = [e for e in os.scandir(wp(archive_root)) if e.is_dir(follow_symlinks=False)]
    except OSError:
        return []
    for entry in entries:
        if entry.name.startswith(".") or entry.name.startswith("_"):
            continue
        m = PROJECT_RE.match(entry.name)
        if not m:
            out.append(
                {
                    "dir_name": entry.name,
                    "seq": None,
                    "seq_str": "",
                    "sep": "",
                    "name": entry.name,
                    "width": 0,
                    "parsed": False,
                    "path": entry.path,
                }
            )
            continue
        seq_str, sep, name = m.group(1), m.group(2), m.group(3).strip()
        out.append(
            {
                "dir_name": entry.name,
                "seq": int(seq_str),
                "seq_str": seq_str,
                "sep": sep,
                "name": name,
                "width": len(seq_str),
                "parsed": True,
                "path": entry.path,
            }
        )
    out.sort(key=lambda p: (p["seq"] is None, p["seq"] or 0, p["dir_name"]))
    return out


def dominant_sep(projects: list[dict[str, Any]]) -> str:
    parsed = [p for p in projects if p.get("parsed")]
    if not parsed:
        return "_"
    counts = Counter(p["sep"] for p in parsed)
    # 分隔符为空也很常见；完全平票时优先下划线，其次空格
    priority = {"_": 2, " ": 1, "": 0, "-": 0, ".": 0, "、": 0}
    return max(counts.items(), key=lambda kv: (kv[1], priority.get(kv[0], 0)))[0]


def seq_width(projects: list[dict[str, Any]]) -> int:
    widths = [p["width"] for p in projects if p.get("parsed") and p.get("width")]
    return max([2, *widths])


def existing_match(projects: list[dict[str, Any]], name: str) -> list[dict[str, Any]]:
    key = normalize_key(name)
    return [p for p in projects if normalize_key(p["name"]) == key]


def resolve_project_folder(
    project: dict[str, Any],
    projects: list[dict[str, Any]],
    reserved: set[int],
    archive_root: str,
) -> dict[str, Any]:
    name = str(project.get("name") or "").strip()
    if not name:
        raise ValueError("project.name 不能为空")

    if project.get("dir_name"):
        dir_name = safe_folder_name(str(project["dir_name"]))
        full = os.path.join(archive_root, dir_name)
        m = PROJECT_RE.match(dir_name)
        seq = int(m.group(1)) if m else project.get("seq")
        merge = isdir(full)
        if merge and not m:
            raise ValueError(f"dir_name 不是“序号+工程名”格式：{dir_name}")
        if seq is not None and any(
            p.get("seq") == int(seq) and normalize_key(p["name"]) != normalize_key(name) for p in projects
        ):
            raise ValueError(f"序号 {seq} 已被其他工程占用，拒绝使用 dir_name={dir_name}")
        if seq is not None:
            reserved.add(int(seq))
        return {"dir_name": dir_name, "name": name, "seq": seq, "merge": merge, "sep": m.group(2) if m else ""}

    matches = existing_match(projects, name)
    if len(matches) > 1:
        raise ValueError(f"归档里已有多个同名工程，无法自动合并：{name} -> {[m['dir_name'] for m in matches]}")
    if len(matches) == 1:
        p = matches[0]
        if not p.get("parsed"):
            raise ValueError(f"同名目录不是“序号+工程名”格式，请手工指定 dir_name：{p['dir_name']}")
        return {"dir_name": p["dir_name"], "name": name, "seq": p["seq"], "merge": True, "sep": p["sep"]}

    width = seq_width(projects)
    sep = dominant_sep(projects)
    seq = project.get("seq")
    if seq is None:
        seq = max([p["seq"] for p in projects if p.get("seq") is not None] + [0]) + 1
        while seq in reserved:
            seq += 1
    seq = int(seq)
    if seq in reserved:
        raise ValueError(f"序号 {seq} 已被本计划中的其他工程占用")
    if any(p.get("seq") == seq for p in projects):
        raise ValueError(f"序号 {seq} 在归档中已存在，请换一个序号或让工具自动编号")
    dir_name = f"{seq:0{width}d}{sep}{safe_folder_name(name)}"
    reserved.add(seq)
    return {"dir_name": dir_name, "name": name, "seq": seq, "merge": False, "sep": sep}


# ==========================================================================
# 扫描
# ==========================================================================
def archive_root_name(archive_root: str) -> str:
    return os.path.basename(norm(archive_root))


def strip_suffixes(name: str) -> str:
    base = os.path.splitext(name)[0]
    base = re.sub(r"^(成果|输出|最终|新建|副本|copy|final|output|result)[-_ ]*", "", base, flags=re.I)
    for _ in range(2):
        base = re.sub(
            r"(?:[-_ ]*(?:v?\d+(?:[._]\d+)*|最终|final|副本|copy|备份|backup|旧|old|20\d{6}|20\d{2}[-_.]\d{1,2}[-_.]\d{1,2}))+$",
            "",
            base,
            flags=re.I,
        )
        base = re.sub(r"(?:[-_ ]*(?:水印签章|已签章|签章版|成果版?|输出|成品|最终版?))+$", "", base, flags=re.I)
    base = re.sub(r"^\d{1,4}[-_ .、]*", "", base)
    return base.strip(" _-.") or name


def scan_candidates(root: str, archive_root: str, since: float | None = None) -> list[dict[str, Any]]:
    root = norm(root)
    archive_root = norm(archive_root)
    out: list[dict[str, Any]] = []
    try:
        entries = sorted(os.scandir(wp(root)), key=lambda e: e.name.casefold())
    except OSError:
        return out

    for entry in entries:
        name = entry.name
        if name.casefold() in {s.casefold() for s in SKIP_DIRS}:
            continue
        if name.startswith("~$") or name in SKIP_FILES:
            continue
        if name.startswith("."):
            continue
        if re.match(r"^guidang-plan.*\.json$", name, flags=re.I):
            continue
        path = entry.path
        if norm(path) == archive_root:
            continue
        if entry.is_dir(follow_symlinks=False):
            if is_junction(path):
                continue
            if os.path.islink(path):
                continue
            files = walk_files(path, skip_names={archive_root_name(archive_root)})
            if since:
                files = [f for f in files if os.path.getmtime(wp(f)) >= since]
            if not files:
                continue
            size = sum(file_size(f) for f in files)
            mtimes = [os.path.getmtime(wp(f)) for f in files]
            out.append(
                {
                    "path": relpath(path, root),
                    "abs": path,
                    "kind": "dir",
                    "files": len(files),
                    "size": size,
                    "mtime": max(mtimes) if mtimes else os.path.getmtime(wp(path)),
                    "suggested_project": strip_suffixes(name),
                    "sample": [relpath(f, path) for f in files[:10]],
                }
            )
        elif entry.is_file(follow_symlinks=False):
            if since and os.path.getmtime(wp(path)) < since:
                continue
            out.append(
                {
                    "path": name,
                    "abs": path,
                    "kind": "file",
                    "files": 1,
                    "size": file_size(path),
                    "mtime": os.path.getmtime(wp(path)),
                    "suggested_project": strip_suffixes(name),
                    "sample": [],
                }
            )
    return out


def scan_canvases(root: str, archive_root: str, max_depth: int = 6) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    root = norm(root)
    for base, dirs, files in os.walk(wp(root), followlinks=False):
        depth = len(Path(relpath(base, root)).parts)
        if depth >= max_depth:
            dirs[:] = []
        dirs[:] = [
            d
            for d in dirs
            if not d.startswith(".")
            and d.casefold() not in {s.casefold() for s in SKIP_DIRS}
            and not os.path.islink(os.path.join(base, d))
            and not is_junction(os.path.join(base, d))
        ]
        for name in files:
            if not name.lower().endswith(".canvas"):
                continue
            path = os.path.join(base, name)
            if is_relative_to(path, archive_root):
                continue
            first = ""
            nodes = edges = 0
            try:
                data = read_json(path)
                nodes = len(data.get("nodes", []))
                edges = len(data.get("edges", []))
                for n in data.get("nodes", []):
                    if n.get("type") == "text" and n.get("text"):
                        t = str(n["text"]).split("\n")[0].strip()
                        if t.startswith(("# 新增要求", "# 全局约束")):
                            continue
                        first = t[:60]
                        break
            except Exception:
                first = "（无法解析）"
            out.append(
                {
                    "path": relpath(path, root),
                    "abs": path,
                    "mtime": os.path.getmtime(wp(path)),
                    "nodes": nodes,
                    "edges": edges,
                    "first": first,
                }
            )
    out.sort(key=lambda x: x["mtime"], reverse=True)
    return out


def notes_path(root: str) -> str:
    return os.path.join(root, STATE_DIR, "notes.jsonl")


def load_notes(root: str) -> list[dict[str, Any]]:
    path = notes_path(root)
    if not isfile(path):
        return []
    out: list[dict[str, Any]] = []
    try:
        with open(wp(path), "r", encoding="utf-8-sig") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    except OSError:
        return []
    return out


def add_note(root: str, text: str, kind: str = "requirement", project: str = "") -> dict[str, Any]:
    note = {
        "ts": now_iso(),
        "kind": kind,
        "project": project,
        "text": text.strip(),
        "session": os.environ.get("OPENCODE_SESSION_ID", ""),
    }
    path = notes_path(root)
    os.makedirs(wp(os.path.dirname(path)), exist_ok=True)
    with open(wp(path), "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(note, ensure_ascii=False) + "\n")
    return note


# ==========================================================================
# 计划生成
# ==========================================================================
def classify_file(rel_path: str) -> tuple[str, str]:
    p = rel_path.replace("\\", "/").lower()
    name = os.path.basename(p)
    ext = os.path.splitext(name)[1]
    if ext == ".canvas":
        return "06_工作流", "canvas 工作流"
    if ext in {".py", ".js", ".cjs", ".mjs", ".ts", ".ps1", ".bat", ".cmd", ".sh", ".r", ".sql"}:
        return "04_处理脚本", "脚本"
    if ext in {".log"} or re.search(r"(核查|核验|验证|检查|report|日志|记录|对比|contact|预览|截图|screenshot)", p):
        return "05_核查记录", "日志/核查/预览"
    if re.search(r"(成果|输出|最终|完成|final|output|result|成图|成品|交付|签章后|已签章|_水印签章)", p):
        return "02_成果文件", "成果/交付"
    if re.search(r"(测试|temp|tmp|临时|备份|backup|bak|中间|过程|草稿|old|旧|__pycache__)", p):
        return "07_过程文件", "测试/中间/备份"
    if re.search(r"(模板|template|源文件|素材|签章|水印|图框|字体|logo|印章)", p):
        return "03_源文件", "模板/源资产"
    if ext in {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".dwg", ".dxf", ".jpg", ".jpeg", ".png", ".tif", ".tiff", ".zip", ".rar", ".7z"}:
        return "01_目标文件", "输入原件"
    return "07_过程文件", "未识别，暂放过程文件"


def make_project_stub(name: str, source_root: str | None = None) -> dict[str, Any]:
    return {
        "name": name,
        "seq": None,
        "dir_name": None,
        "source_root": source_root,
        "summary": "",
        "notes": [],
        "files": [],
        "exclude": [],
        "canvas": {
            "action": "auto",
            "path": None,
            "spec": None,
            "output_name": f"{safe_folder_name(name)}工作流.canvas",
            "keep_working_copy": False,
        },
    }


def build_plan(
    root: str,
    archive_name: str,
    candidates: list[dict[str, Any]],
    project_name: str | None,
    paths: list[str] | None,
    multi: bool,
    auto_classify: bool,
) -> dict[str, Any]:
    root = norm(root)
    projects: list[dict[str, Any]] = []
    by_abs = {c["abs"]: c for c in candidates}

    if multi:
        groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for c in candidates:
            if c["kind"] == "dir":
                key = c["suggested_project"] or os.path.splitext(os.path.basename(c["path"]))[0]
            else:
                key = c["suggested_project"] or f"待确认_{today()}"
            groups[key].append(c)
        for key in sorted(groups, key=lambda s: (s.startswith("待确认"), s.casefold())):
            items = groups[key]
            proj = make_project_stub(key, source_root=None)
            scope: list[str] = []
            for c in items:
                if c["kind"] == "dir":
                    proj.setdefault("source_roots", []).append(c["path"])
                    scope.append(c["path"])
                    files = walk_files(c["abs"])
                    for f in files:
                        rel = relpath(f, root)
                        cat, _reason = classify_file(rel) if auto_classify else ("07_过程文件", "")
                        proj["files"].append({"path": rel, "category": cat, "role": ""})
                else:
                    scope.append(c["path"])
                    cat, _reason = classify_file(c["path"]) if auto_classify else ("07_过程文件", "")
                    proj["files"].append({"path": c["path"], "category": cat, "role": ""})
            proj["scope"] = scope
            if proj["files"]:
                projects.append(proj)
    else:
        name = project_name or f"待确认_{today()}"
        proj = make_project_stub(name, source_root=None)
        selected: list[dict[str, Any]] = []
        if paths:
            for p in paths:
                p_abs = norm(p if os.path.isabs(p) else os.path.join(root, p))
                if p_abs in by_abs:
                    selected.append(by_abs[p_abs])
                elif isfile(p_abs):
                    selected.append(
                        {
                            "path": relpath(p_abs, root),
                            "abs": p_abs,
                            "kind": "file",
                            "files": 1,
                            "size": file_size(p_abs),
                            "mtime": os.path.getmtime(wp(p_abs)),
                            "suggested_project": strip_suffixes(os.path.basename(p_abs)),
                            "sample": [],
                        }
                    )
                elif isdir(p_abs):
                    selected.append(
                        {
                            "path": relpath(p_abs, root),
                            "abs": p_abs,
                            "kind": "dir",
                            "files": count_files(p_abs),
                            "size": dir_size(p_abs),
                            "mtime": os.path.getmtime(wp(p_abs)),
                            "suggested_project": strip_suffixes(os.path.basename(p_abs)),
                            "sample": [],
                        }
                    )
                else:
                    raise ValueError(f"路径不存在：{p}")
        else:
            selected = candidates

        for c in selected:
            if c["kind"] == "dir":
                proj.setdefault("source_roots", []).append(c["path"])
                for f in walk_files(c["abs"]):
                    rel = relpath(f, root)
                    cat, _reason = classify_file(rel) if auto_classify else ("07_过程文件", "")
                    proj["files"].append({"path": rel, "category": cat, "role": ""})
            else:
                cat, _reason = classify_file(c["path"]) if auto_classify else ("07_过程文件", "")
                proj["files"].append({"path": c["path"], "category": cat, "role": ""})
        proj["scope"] = [c["path"] for c in selected]
        if proj["files"]:
            projects.append(proj)

    # 同一计划内路径去重：同一文件只能属于一个工程
    seen: dict[str, str] = {}
    for proj in projects:
        unique = []
        for f in proj["files"]:
            key = norm(os.path.join(root, f["path"])) if not os.path.isabs(f["path"]) else norm(f["path"])
            if key in seen:
                raise ValueError(f"文件同时出现在两个工程中：{f['path']}（{seen[key]} / {proj['name']}）")
            seen[key] = proj["name"]
            unique.append(f)
        proj["files"] = unique

    return {
        "version": 1,
        "generated_at": now_iso(),
        "tool": "guidang.skill",
        "root": root,
        "archive_dir": archive_name,
        "mode": "move",
        "hash": "auto",
        "projects": projects,
    }


# ==========================================================================
# 计划校验
# ==========================================================================
def resolve_path(root: str, plan_dir: str, value: str) -> str:
    if os.path.isabs(value):
        return norm(value)
    for base in (root, plan_dir):
        candidate = norm(os.path.join(base, value))
        if exists(candidate):
            return candidate
    return norm(os.path.join(root, value))


def validate_plan(plan: dict[str, Any], plan_path: str) -> tuple[str, str, list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    if not isinstance(plan, dict):
        abort("计划文件顶层必须是 JSON 对象")
    root = norm(plan.get("root") or ".")
    plan_dir = os.path.dirname(norm(plan_path))
    archive_name = plan.get("archive_dir") or DEFAULT_ARCHIVE
    if not isdir(root):
        errors.append(f"root 不存在或不是目录：{root}")
    if not safe_category(archive_name):
        errors.append(f"archive_dir 非法：{archive_name}")
    if plan.get("mode", "move") not in ("move", "copy"):
        errors.append("mode 必须是 move 或 copy")
    if plan.get("hash", "auto") not in ("always", "auto", "never"):
        errors.append("hash 必须是 always/auto/never")
    projects = plan.get("projects")
    if not isinstance(projects, list) or not projects:
        errors.append("projects 必须是非空数组")
        projects = []

    seen_paths: dict[str, str] = {}
    seen_names: dict[str, int] = {}
    for pi, project in enumerate(projects):
        pname = project.get("name") or f"projects[{pi}]"
        if not str(project.get("name") or "").strip() and not project.get("dir_name"):
            errors.append(f"{pname}: name 不能为空")
        if project.get("name"):
            key_name = normalize_key(str(project["name"]))
            if key_name in seen_names:
                errors.append(f"计划内工程名重复：{project['name']}（projects[{seen_names[key_name]}] 与 projects[{pi}]）")
            seen_names[key_name] = pi
        files = project.get("files")
        if not isinstance(files, list) or not files:
            errors.append(f"{pname}: files 必须是非空数组")
            files = []
        excludes = project.get("exclude") or []
        if not isinstance(excludes, list):
            errors.append(f"{pname}: exclude 必须是数组")
            excludes = []
        excluded = set()
        for ex in excludes:
            if isinstance(ex, str):
                excluded.add(ex)
            elif isinstance(ex, dict) and ex.get("path"):
                excluded.add(str(ex["path"]))
        for fi, f in enumerate(files):
            if not isinstance(f, dict) or not f.get("path"):
                errors.append(f"{pname}.files[{fi}]: 缺少 path")
                continue
            src = resolve_path(root, plan_dir, str(f["path"]))
            if not exists(src):
                errors.append(f"{pname}: 源不存在 -> {f['path']}")
            if str(f["path"]) in excluded:
                errors.append(f"{pname}: 文件同时在 files 与 exclude 中 -> {f['path']}")
            cat = str(f.get("category") or "")
            if not safe_category(cat):
                errors.append(f"{pname}: category 非法 -> {cat!r}（{f['path']}）")
            dest_value = str(f.get("dest") or "")
            if dest_value:
                if os.path.isabs(dest_value) or ".." in Path(dest_value).parts:
                    errors.append(f"{pname}: dest 必须是工程目录内的相对路径 -> {dest_value!r}")
            key = norm(src)
            if key in seen_paths:
                errors.append(f"文件重复归属：{f['path']}（{seen_paths[key]} / {pname}）")
            seen_paths[key] = pname
        scope = project.get("scope") or []
        if isinstance(scope, list):
            norm_files = {str(f.get("path", "")).replace("\\", "/") for f in files if isinstance(f, dict)}
            norm_ex = {str(x).replace("\\", "/") for x in excluded}
            for s in scope:
                sp = str(s).replace("\\", "/").rstrip("/")
                if sp in norm_files or sp in norm_ex:
                    continue
                if any(x.startswith(sp + "/") for x in norm_files | norm_ex):
                    continue
                warnings.append(f"{pname}: scope 中的 {s} 没有对应文件（可能已空）")
        canvas = project.get("canvas") or {}
        if not isinstance(canvas, dict):
            errors.append(f"{pname}: canvas 必须是对象")
            canvas = {}
        if canvas.get("action") not in (None, "auto", "update", "create", "none"):
            errors.append(f"{pname}: canvas.action 必须是 auto/update/create/none")
        elif canvas.get("action") == "create" and canvas.get("spec"):
            spec = resolve_path(root, plan_dir, str(canvas["spec"]))
            if not isfile(spec):
                errors.append(f"{pname}: canvas.spec 不存在 -> {canvas['spec']}")
        canvas_files = [f for f in files if isinstance(f, dict) and str(f.get("path", "")).lower().endswith(".canvas")]
        if len(canvas_files) > 1 and not canvas.get("path"):
            warnings.append(f"{pname}: 计划内有 {len(canvas_files)} 个 canvas 且未指定 canvas.path，建议明确选一个")
        if canvas.get("path"):
            cp = resolve_path(root, plan_dir, str(canvas["path"]))
            if not isfile(cp):
                errors.append(f"{pname}: canvas.path 不存在 -> {canvas['path']}")
    return root, archive_name, errors, warnings


def print_plan_errors(errors: list[str], warnings: list[str]) -> None:
    for w in warnings:
        print(f"⚠️ {w}")
    for e in errors:
        print(f"❌ {e}")


# ==========================================================================
# 归档执行
# ==========================================================================
def compute_dest(
    root: str,
    project_dir: str,
    project: dict[str, Any],
    file_entry: dict[str, Any],
    src: str,
) -> str:
    if file_entry.get("dest"):
        dest_rel = str(file_entry["dest"])
    else:
        cat = str(file_entry.get("category") or "07_过程文件")
        if not is_relative_to(src, root):
            dest_rel = os.path.join(cat, os.path.basename(src))
        else:
            source_root = project.get("source_root")
            source_roots = project.get("source_roots") or []
            base = root
            if source_root:
                base = resolve_path(root, root, str(source_root))
            elif source_roots:
                for sr in source_roots:
                    sr_abs = resolve_path(root, root, str(sr))
                    if is_relative_to(src, sr_abs):
                        base = sr_abs
                        break
            rel = relpath(src, base)
            parts = Path(rel).parts
            if rel in (".", "") or not parts:
                dest_rel = os.path.join(cat, os.path.basename(src))
            elif isdir(src):
                dest_rel = os.path.join(cat, *parts)
            elif len(parts) > 1:
                dest_rel = os.path.join(cat, *parts[:-1], parts[-1])
            else:
                dest_rel = os.path.join(cat, parts[-1])
    dest = norm(os.path.join(project_dir, dest_rel))
    if not is_relative_to(dest, project_dir):
        raise ValueError(f"目标路径越界：{dest_rel}")
    return dest


def unique_conflict_path(dest: str) -> str:
    base, ext = os.path.splitext(dest)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    candidate = f"{base}__conflict_{ts}{ext}"
    i = 2
    while exists(candidate):
        candidate = f"{base}__conflict_{ts}_{i}{ext}"
        i += 1
    return candidate


def same_content(a: str, b: str, hash_mode: str) -> bool:
    if not isfile(a) or not isfile(b):
        return False
    if file_size(a) != file_size(b):
        return False
    if hash_mode == "never":
        return True
    try:
        return sha256_file(a) == sha256_file(b)
    except OSError:
        return False


def ensure_archive_lock(root: str, force: bool = False) -> str:
    lock = os.path.join(root, STATE_DIR, "archive.lock")
    os.makedirs(wp(os.path.dirname(lock)), exist_ok=True)
    if isfile(lock) and not force:
        age = time.time() - os.path.getmtime(wp(lock))
        if age < 6 * 3600:
            raise RuntimeError(f"已有归档任务在运行（锁文件 {lock}，{int(age/60)} 分钟前）。确认无进程后用 --force。")
        eprint(f"⚠️ 发现过期锁（{int(age/3600)} 小时），已忽略。")
    write_json(lock, {"pid": os.getpid(), "created_at": now_iso()})
    return lock


def release_lock(lock: str) -> None:
    try:
        if isfile(lock):
            os.remove(wp(lock))
    except OSError:
        pass


def run_canvas_tool(args: list[str], timeout: int = 120) -> tuple[int, str, str]:
    script = os.path.join(os.path.dirname(norm(__file__)), "canvas_tool.py")
    cmd = [sys.executable, script, *args]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
        return p.returncode, p.stdout, p.stderr
    except Exception as exc:
        return 2, "", str(exc)


def requirements_from_project(project: dict[str, Any], root: str) -> list[str]:
    lines: list[str] = []
    for item in project.get("requirements") or []:
        if str(item).strip():
            lines.append(str(item).strip())
    for item in project.get("notes") or []:
        if str(item).strip():
            lines.append(str(item).strip())
    pname = str(project.get("name") or "")
    for note in load_notes(root):
        if note.get("project") and note.get("project") != pname:
            continue
        text = str(note.get("text") or "").strip()
        if not text:
            continue
        kind = str(note.get("kind") or "requirement")
        lines.append(f"[{kind}] {text}")
    # 去重，保持顺序
    out: list[str] = []
    seen = set()
    for line in lines:
        key = re.sub(r"\s+", "", line)
        if key in seen:
            continue
        seen.add(key)
        out.append(line)
    return out


def choose_canvas(project: dict[str, Any], root: str, archive_root: str, project_dir: str | None = None) -> str | None:
    canvas = project.get("canvas") or {}
    if canvas.get("path"):
        return resolve_path(root, root, str(canvas["path"]))
    # 0) 合并归档时，优先用该工程已有的 canvas
    if project_dir:
        wf = os.path.join(project_dir, "06_工作流")
        if isdir(wf):
            found = sorted(
                [os.path.join(wf, n) for n in os.listdir(wp(wf)) if n.lower().endswith(".canvas")],
                key=lambda p: os.path.getmtime(wp(p)),
                reverse=True,
            )
            if found:
                if len(found) > 1:
                    eprint(f"⚠️ 该工程 06_工作流 有多个 canvas，无法自动选择：{[os.path.basename(p) for p in found]}")
                    return None
                return found[0]
    # 1) 工程文件里的 canvas
    found = []
    for f in project.get("files", []):
        p = resolve_path(root, root, str(f.get("path", "")))
        if p.lower().endswith(".canvas") and isfile(p):
            found.append(p)
    if len(found) == 1:
        return found[0]
    if len(found) > 1:
        eprint(f"⚠️ 工程内有多个 canvas，无法自动选择：{[relpath(p, root) for p in found]}")
        return None
    # 2) 工作区里唯一的 canvas
    canvases = scan_canvases(root, archive_root)
    if len(canvases) == 1:
        return canvases[0]["abs"]
    if len(canvases) > 1:
        eprint(f"⚠️ 工作区有 {len(canvases)} 个 canvas，无法自动选择，请在计划的 canvas.path 指定。")
    return None


def build_default_canvas_spec(project: dict[str, Any], root: str) -> dict[str, Any]:
    """没有 canvas 且没有 spec 时的兜底工作流：仍按本次真实文件/分类生成，不写空话。"""
    name = str(project.get("name") or "未命名工程")
    by_cat: dict[str, list[str]] = defaultdict(list)
    for f in project.get("files", []):
        cat = str(f.get("category") or "07_过程文件")
        by_cat[cat].append(os.path.basename(str(f.get("path") or "")))
    inputs = by_cat.get("01_目标文件", []) + by_cat.get("03_源文件", [])
    outputs = by_cat.get("02_成果文件", [])
    scripts = by_cat.get("04_处理脚本", [])
    checks = by_cat.get("05_核查记录", [])
    reqs = requirements_from_project(project, root)

    def bullets(items: list[str], limit: int = 10) -> str:
        return "\n".join(f"- `{x}`" for x in items[:limit]) or "- （本次未登记）"

    constraint_lines = [
        "原文件只读，任何写入另存新文件。",
        "不覆盖、不删除；同名冲突改名并记录。",
        "顺序：输入 → 处理 → 核查 → 交付 →（用户说“归档”才归档）。",
    ]
    if reqs:
        constraint_lines.append("本次追加要求：")
        constraint_lines.extend(reqs[:12])
    if scripts:
        constraint_lines.append("处理脚本：" + "、".join(f"`{s}`" for s in scripts[:8]))
    if checks:
        constraint_lines.append("核查记录：" + "、".join(f"`{c}`" for c in checks[:8]))

    nodes = [
        {
            "id": "goal",
            "text": f"# 任务目标\n完成《{name}》的处理、核查与交付。\n- 产出可追溯、可复核\n- 归档到 `归档文件夹/<序号>_{name}`",
            "group": "目标与约束",
            "color": "4",
        },
        {
            "id": "inputs",
            "text": "# 输入\n" + bullets(inputs),
            "group": "输入",
            "color": "1",
        },
        {
            "id": "constraints",
            "text": "# 全局约束（每个阶段生效）\n" + "\n".join(f"- {x}" for x in constraint_lines),
            "group": "目标与约束",
            "color": "2",
        },
        {
            "id": "process",
            "text": "# 处理\n- 按本次实际脚本/步骤执行\n- 中间结果放 `07_过程文件`，不混入成果\n- 每步保留可复现命令或参数",
            "group": "处理与核查",
            "color": "3",
        },
        {
            "id": "verify",
            "text": "# 核查（缺一不可）\n1. 数量/命名/目录与计划一致\n2. 关键结果逐项抽查（数值、页数、图号、签章位置等）\n3. 归档清单文件数/大小/哈希与实物一致\n4. 失败或跳过项在清单中写明原因",
            "group": "处理与核查",
            "color": "6",
        },
        {
            "id": "outputs",
            "text": "# 产出\n" + bullets(outputs),
            "group": "产出与归档",
            "color": "5",
        },
        {
            "id": "archive",
            "text": "# 归档（触发词：“归档”）\n- 目标：`归档文件夹/<序号>_<工程名称>/`\n- 标准分类：目标/成果/源文件/脚本/核查/工作流/过程\n- 同工程再次归档合并，不新建重复序号\n- 先生成 `归档清单.md`，再重建 `归档索引.md`",
            "group": "产出与归档",
            "color": "5",
        },
    ]
    edges = [
        {"from": "goal", "to": "inputs", "label": "明确范围"},
        {"from": "inputs", "to": "process", "label": "输入就绪"},
        {"from": "constraints", "to": "process", "label": "约束贯穿"},
        {"from": "process", "to": "verify", "label": "处理完成"},
        {"from": "constraints", "to": "verify", "label": "按约束核查"},
        {"from": "verify", "to": "outputs", "label": "核查通过"},
        {"from": "outputs", "to": "archive", "label": "用户说“归档”"},
    ]
    groups = [
        {"id": "g_goal", "label": "目标与约束", "color": "4"},
        {"id": "g_input", "label": "输入", "color": "1"},
        {"id": "g_process", "label": "处理与核查", "color": "3"},
        {"id": "g_out", "label": "产出与归档", "color": "5"},
    ]
    return {"title": f"{name}工作流", "nodes": nodes, "edges": edges, "groups": groups}


def prepare_canvas(
    project: dict[str, Any],
    project_dir: str,
    root: str,
    archive_root: str,
    plan_dir: str,
    hash_mode: str,
    apply: bool,
) -> dict[str, Any]:
    """返回 {action, path, created, requirements_added, warning, working_copy}。"""
    canvas = project.get("canvas") or {}
    action = canvas.get("action") or "auto"
    result: dict[str, Any] = {
        "action": "none",
        "path": None,
        "created": False,
        "requirements_added": 0,
        "warning": "",
        "working_copy": None,
    }
    if action == "none":
        return result

    existing = choose_canvas(project, root, archive_root, project_dir)
    reqs = requirements_from_project(project, root)

    if existing and action in ("auto", "update"):
        result["action"] = "update"
        result["path"] = existing
        if reqs and apply:
            text = "\n".join(reqs)
            fd, tmp = tempfile.mkstemp(prefix="guidang_req_", suffix=".txt", dir=tempfile.gettempdir())
            try:
                with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
                    f.write(text)
                args = ["append", "--canvas", existing, "--text-file", tmp, "--date", today()]
                rc, out, err = run_canvas_tool(args)
                if rc != 0:
                    result["warning"] = f"canvas 更新失败：{err.strip() or out.strip()}"
                else:
                    m = re.search(r"已追加\s*(\d+)\s*条", out)
                    result["requirements_added"] = int(m.group(1)) if m else 0
            finally:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
        # 如果 canvas 不在工程文件里，补一个归档操作
        if isfile(existing) and not any(
            norm(resolve_path(root, root, str(f.get("path", "")))) == norm(existing) for f in project.get("files", [])
        ):
            if not is_relative_to(existing, archive_root):
                project.setdefault("files", []).append(
                    {
                        "path": existing,
                        "category": "06_工作流",
                        "dest": os.path.join("06_工作流", os.path.basename(existing)),
                        "role": "工作流 canvas",
                    }
                )
        return result

    if action in ("auto", "create"):
        output_name = safe_folder_name(str(canvas.get("output_name") or f"{project['name']}工作流.canvas"))
        if not output_name.lower().endswith(".canvas"):
            output_name += ".canvas"
        target = os.path.join(project_dir, "06_工作流", output_name)
        if exists(target):
            target = unique_conflict_path(target)
        result["path"] = target
        spec_value = canvas.get("spec")
        if spec_value:
            spec = resolve_path(root, plan_dir, str(spec_value))
            if not isfile(spec):
                result["warning"] = f"canvas spec 不存在：{spec}"
                return result
        else:
            # 没有现成 canvas、也没有手写 spec：按本次真实文件/分类生成兜底工作流
            spec_data = build_default_canvas_spec(project, root)
            fd, spec = tempfile.mkstemp(prefix="guidang_spec_", suffix=".json", dir=tempfile.gettempdir())
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
                json.dump(spec_data, f, ensure_ascii=False, indent=2)
        try:
            if apply:
                rc, out, err = run_canvas_tool(["create", "--spec", spec, "--output", target])
                if rc != 0:
                    result["warning"] = f"canvas 创建失败：{err.strip() or out.strip()}"
                    return result
                result["created"] = True
            result["action"] = "create"
        finally:
            if not spec_value:
                try:
                    os.remove(spec)
                except OSError:
                    pass
        keep = canvas.get("keep_working_copy", False)
        if keep and apply:
            wc = os.path.join(root, output_name)
            if norm(wc) != norm(target) and not exists(wc):
                os.makedirs(wp(os.path.dirname(wc)), exist_ok=True)
                shutil.copy2(wp(target), wp(wc))
                result["working_copy"] = wc
        return result

    if action == "update" and not existing:
        result["warning"] = "canvas.action=update 但找不到 canvas 文件"
    return result


def build_ops(
    root: str,
    project_dir: str,
    project: dict[str, Any],
    hash_mode: str,
) -> list[dict[str, Any]]:
    ops: list[dict[str, Any]] = []
    for f in project.get("files", []):
        raw = str(f.get("path") or "")
        src = resolve_path(root, root, raw)
        dest = compute_dest(root, project_dir, project, f, src)
        kind = "dir" if isdir(src) else "file"
        size = dir_size(src) if kind == "dir" else file_size(src)
        ops.append(
            {
                "project": project.get("name"),
                "src": src,
                "dest": dest,
                "category": str(f.get("category") or "07_过程文件"),
                "kind": kind,
                "size": size,
                "hash": hash_or_none(src, hash_mode, size) if kind == "file" else None,
                "status": "pending",
                "note": "",
                "source_rel": relpath(src, root),
            }
        )
    return ops


def check_ops(ops: list[dict[str, Any]], root: str, archive_root: str, mode: str) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    seen_dest: dict[str, str] = {}
    total = 0
    for op in ops:
        src, dest = op["src"], op["dest"]
        if not exists(src):
            errors.append(f"源不存在：{op['source_rel']}")
            continue
        if is_relative_to(src, archive_root):
            errors.append(f"源已在归档目录内，拒绝重复归档：{op['source_rel']}")
        if op["kind"] == "dir" and is_relative_to(archive_root, src):
            errors.append(f"归档目录位于待移动目录内，拒绝整体移动：{op['source_rel']}")
        if norm(src) == norm(dest):
            errors.append(f"源与目标相同：{op['source_rel']}")
        key = norm(dest)
        if key in seen_dest:
            errors.append(f"目标冲突（计划内）：{op['source_rel']} 与 {seen_dest[key]}")
        seen_dest[key] = op["source_rel"]
        if op["kind"] == "dir":
            if os.path.islink(src) or is_junction(src):
                errors.append(f"符号链接/junction 不自动归档：{op['source_rel']}")
        total += op["size"]
    need_space = mode == "copy" or os.path.splitdrive(norm(archive_root))[0].lower() != os.path.splitdrive(norm(root))[0].lower()
    if need_space:
        try:
            free = shutil.disk_usage(wp(archive_root if exists(archive_root) else root)).free
            if free < total * 1.05 + 50 * 1024 * 1024:
                errors.append(f"归档盘空间不足：需要约 {human_size(total)}，可用 {human_size(free)}")
        except OSError:
            pass
    # 目录与其内部文件不能同时作为独立项，否则移动顺序会互相打断
    dir_ops = [op for op in ops if op["kind"] == "dir" and exists(op["src"])]
    for d in dir_ops:
        for op in ops:
            if op is d or not exists(op["src"]):
                continue
            if is_relative_to(op["src"], d["src"]):
                errors.append(f"源目录与其内部文件同时列出：{op['source_rel']} 在 {d['source_rel']} 内")
    return errors, warnings


def execute_ops(
    ops: list[dict[str, Any]],
    mode: str,
    hash_mode: str,
    prune_empty: bool,
    root: str,
    on_done: Any = None,
) -> list[dict[str, Any]]:
    done: list[dict[str, Any]] = []
    for op in ops:
        src, dest = op["src"], op["dest"]
        op = dict(op)
        if not exists(src):
            op["status"] = "failed"
            op["note"] = "源在预检后消失"
            done.append(op)
            if on_done:
                on_done(op)
            continue
        # 目标已存在：相同内容跳过，不同内容改名，绝不覆盖
        if exists(dest):
            if op["kind"] == "file" and same_content(src, dest, hash_mode):
                op["status"] = "skipped"
                op["note"] = "目标已存在且内容相同"
                done.append(op)
                if on_done:
                    on_done(op)
                continue
            new_dest = unique_conflict_path(dest)
            op["note"] = f"目标同名不同内容，已改名 -> {os.path.basename(new_dest)}"
            dest = new_dest
            op["dest"] = dest
        try:
            os.makedirs(wp(os.path.dirname(dest)), exist_ok=True)
            # 源可能在预检后被更新（例如 canvas 刚追加过要求），移动前重新取大小
            if op["kind"] == "file":
                op["size"] = file_size(src)
            if mode == "copy":
                if op["kind"] == "dir":
                    shutil.copytree(wp(src), wp(dest), symlinks=True)
                else:
                    shutil.copy2(wp(src), wp(dest))
            else:
                try:
                    shutil.move(wp(src), wp(dest))
                except PermissionError:
                    try:
                        os.chmod(wp(src), stat.S_IWRITE)
                    except OSError:
                        pass
                    shutil.move(wp(src), wp(dest))
            op["status"] = "done"
            # 移动后校验
            if not exists(dest):
                op["status"] = "failed"
                op["note"] = (op["note"] + "；目标未生成").strip("；")
            elif op["kind"] == "file" and file_size(dest) != op["size"]:
                op["status"] = "failed"
                op["note"] = (op["note"] + "；大小不一致").strip("；")
        except Exception as exc:
            op["status"] = "failed"
            op["note"] = f"{type(exc).__name__}: {exc}"
        done.append(op)
        if on_done:
            on_done(op)

    if mode == "move" and prune_empty:
        for op in done:
            if op["status"] != "done":
                continue
            cur = os.path.dirname(op["src"])
            cur = norm(cur)
            root_norm = norm(root)
            while is_relative_to(cur, root_norm) and cur != root_norm:
                if cur.lower().endswith(STATE_DIR.lower()) or os.path.basename(cur).startswith("."):
                    break
                try:
                    if os.listdir(wp(cur)):
                        break
                    os.rmdir(wp(cur))
                except OSError:
                    break
                cur = os.path.dirname(cur)
    return done


# ==========================================================================
# 清单 / 索引 / 运行日志
# ==========================================================================
def scan_project_tree(project_dir: str, hash_mode: str, added: set[str]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for base, dirs, files in os.walk(wp(project_dir)):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for name in files:
            path = os.path.join(base, name)
            rel = relpath(path, project_dir)
            if rel in (MANIFEST_NAME, RECORD_NAME):
                continue
            size = file_size(path)
            rows.append(
                {
                    "rel": rel,
                    "size": size,
                    "hash": hash_or_none(path, hash_mode, size),
                    "added": norm(path) in added,
                }
            )
    rows.sort(key=lambda r: r["rel"].casefold())
    return rows


def write_manifest(
    project_dir: str,
    project: dict[str, Any],
    run: dict[str, Any],
    ops: list[dict[str, Any]],
    hash_mode: str,
) -> tuple[str, dict[str, Any]]:
    added = {norm(op["dest"]) for op in ops if op["status"] == "done"}
    rows = scan_project_tree(project_dir, hash_mode, added)
    total_size = sum(r["size"] for r in rows)
    added_count = sum(1 for r in rows if r["added"])
    by_cat: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        top = r["rel"].split(os.sep)[0]
        if os.sep in r["rel"] and isdir(os.path.join(project_dir, top)):
            by_cat[top].append(r)
        else:
            by_cat["根目录"].append(r)

    lines: list[str] = []
    lines.append(f"# 归档清单：{os.path.basename(project_dir)}")
    lines.append("")
    lines.append("<!-- GUIDANG:MANIFEST v1 -->")
    lines.append(f"- 归档日期：{run['date']}")
    lines.append(f"- 工程名称：{project.get('name')}")
    seq_value = run.get("seq")
    seq_label = f"{seq_value:02d}" if isinstance(seq_value, int) else ""
    lines.append(f"- 归档序号：{seq_label}")
    lines.append(f"- 本次操作：{'首次归档' if run.get('first') else '合并归档'}（{run['mode']}）")
    lines.append(f"- 工作区：`{run['root']}`")
    lines.append(f"- 目录：`{project_dir}`")
    if run.get("session"):
        lines.append(f"- 会话：`{run['session']}`")
    lines.append(f"- 文件数：{len(rows)}（本次新增 {added_count}）")
    lines.append(f"- 总大小：{human_size(total_size)}（{total_size:,} bytes）")
    lines.append("")
    if project.get("summary"):
        lines.append("## 任务摘要")
        lines.append("")
        lines.append(str(project["summary"]).strip())
        lines.append("")
    reqs = requirements_from_project(project, run["root"])
    if reqs:
        lines.append("## 本次新增要求 / 约束")
        lines.append("")
        for r in reqs:
            lines.append(f"- {r}")
        lines.append("")
    lines.append("## 目录结构")
    lines.append("")
    for cat in sorted(by_cat, key=lambda c: (c == "根目录", c)):
        lines.append(f"### {cat}")
        lines.append("")
        for r in by_cat[cat]:
            mark = " 🆕" if r["added"] else ""
            h = f"；sha256: `{r['hash']}`" if r["hash"] else ""
            lines.append(f"- `{r['rel']}`（{r['size']:,} bytes{h}）{mark}")
        lines.append("")
    excludes = project.get("exclude") or []
    if excludes:
        lines.append("## 排除项")
        lines.append("")
        for ex in excludes:
            if isinstance(ex, dict):
                lines.append(f"- `{ex.get('path')}`：{ex.get('reason') or '不归档'}")
            else:
                lines.append(f"- `{ex}`")
        lines.append("")
    canvas = run.get("canvas") or {}
    if canvas.get("action") and canvas.get("action") != "none":
        lines.append("## Canvas")
        lines.append("")
        lines.append(f"- 动作：{canvas.get('action')}")
        if canvas.get("path"):
            lines.append(f"- 文件：`{relpath(canvas['path'], project_dir) if is_relative_to(canvas['path'], project_dir) else canvas['path']}`")
        if canvas.get("requirements_added"):
            lines.append(f"- 追加要求：{canvas['requirements_added']} 条")
        if canvas.get("working_copy"):
            lines.append(f"- 工作副本：`{canvas['working_copy']}`")
        if canvas.get("warning"):
            lines.append(f"- ⚠️ {canvas['warning']}")
        lines.append("")
    lines.append("## 校验")
    lines.append("")
    failed = [op for op in ops if op["status"] == "failed"]
    skipped = [op for op in ops if op["status"] == "skipped"]
    lines.append(f"- [{'x' if not failed else ' '}] 计划文件全部落位（成功 {sum(1 for o in ops if o['status']=='done')} / {len(ops)}）")
    lines.append(f"- [{'x' if not failed else ' '}] 无失败项" + (f"（失败 {len(failed)}）" if failed else ""))
    lines.append(f"- [x] 同名冲突不覆盖（改名 {sum(1 for o in ops if '__conflict_' in str(o.get('dest','')) or '已改名' in str(o.get('note','')))} 项）")
    lines.append(f"- [x] 内容相同跳过 {len(skipped)} 项")
    if canvas.get("action") not in (None, "none"):
        lines.append(f"- [{'x' if not canvas.get('warning') else ' '}] canvas 已同步")
    lines.append("")
    if failed or skipped:
        lines.append("## 异常 / 跳过明细")
        lines.append("")
        for op in failed + skipped:
            lines.append(f"- [{op['status']}] `{op['source_rel']}`：{op.get('note')}")
        lines.append("")
    lines.append("## 备注")
    lines.append("")
    lines.append("- 本清单由 guidang.skill 自动生成；再次归档会重建本清单并保留历史运行记录。")
    lines.append(f"- 回滚：`{cli_cmd()} restore --run {run['run_id']} --apply`")
    lines.append("")
    text = "\n".join(lines)
    manifest_path = os.path.join(project_dir, MANIFEST_NAME)
    if isfile(manifest_path):
        try:
            with open(wp(manifest_path), "r", encoding="utf-8-sig") as f:
                head = f.read(400)
            if "GUIDANG:MANIFEST" not in head:
                backup = os.path.join(project_dir, "归档清单_历史.md")
                if exists(backup):
                    backup = unique_conflict_path(backup)
                shutil.copy2(wp(manifest_path), wp(backup))
        except OSError:
            pass
    write_text(manifest_path, text)

    # 机器可读运行记录
    record_path = os.path.join(project_dir, RECORD_NAME)
    record: dict[str, Any] = {"project": project.get("name"), "dir": os.path.basename(project_dir), "runs": []}
    if isfile(record_path):
        try:
            old = read_json(record_path)
            if isinstance(old, dict) and isinstance(old.get("runs"), list):
                record = old
        except Exception:
            pass
    record["project"] = project.get("name")
    record["dir"] = os.path.basename(project_dir)
    record.setdefault("runs", []).append(
        {
            "run_id": run["run_id"],
            "date": run["date"],
            "mode": run["mode"],
            "files": len(rows),
            "added": added_count,
            "total_size": total_size,
            "session": run.get("session", ""),
            "canvas": {k: v for k, v in canvas.items() if k in ("action", "path", "requirements_added", "warning")},
            "failed": len(failed),
        }
    )
    write_json(record_path, record)
    return os.path.join(project_dir, MANIFEST_NAME), {"files": len(rows), "size": total_size, "added": added_count, "failed": len(failed)}


INDEX_START = "<!-- GUIDANG:INDEX:START -->"
INDEX_END = "<!-- GUIDANG:INDEX:END -->"


def rebuild_index(archive_root: str) -> str:
    projects = parse_projects(archive_root)
    rows: list[str] = []
    for p in projects:
        path = p["path"]
        files = [f for f in walk_files(path) if os.path.basename(f) not in (MANIFEST_NAME, RECORD_NAME)]
        size = sum(file_size(f) for f in files)
        manifest = os.path.join(path, MANIFEST_NAME)
        date = ""
        if isfile(manifest):
            try:
                with open(wp(manifest), "r", encoding="utf-8-sig") as f:
                    head = f.read(600)
                m = re.search(r"归档日期：(\d{4}-\d{2}-\d{2})", head)
                if m:
                    date = m.group(1)
            except OSError:
                pass
        if not date:
            date = datetime.fromtimestamp(os.path.getmtime(wp(path))).strftime("%Y-%m-%d")
        status = "已登记" if isfile(manifest) else "未登记"
        rows.append(
            f"| {p['seq_str'] or '—'} | {p['name']} | {date} | {len(files)} | {human_size(size)} | {status} | `{p['dir_name']}` |"
        )
    table = [
        "| 序号 | 工程名称 | 归档日期 | 文件数 | 大小 | 状态 | 目录 |",
        "|---|---|---|---|---|---|---|",
        *rows,
    ]
    block = INDEX_START + "\n" + "\n".join(table) + "\n" + INDEX_END
    index_path = os.path.join(archive_root, INDEX_NAME)
    if isfile(index_path):
        with open(wp(index_path), "r", encoding="utf-8-sig", errors="replace") as f:
            text = f.read()
        if INDEX_START in text and INDEX_END in text:
            text = re.sub(
                re.escape(INDEX_START) + r".*?" + re.escape(INDEX_END),
                lambda _m: block,
                text,
                flags=re.S,
            )
        else:
            text = text.rstrip() + "\n\n" + block + "\n"
    else:
        text = (
            "# 归档索引\n\n"
            "> 本文件由 guidang.skill 自动维护。手工说明请写在标记之外。\n\n"
            + block
            + "\n"
        )
    write_text(index_path, text)
    return index_path


def cleanup_project_if_empty(project_dir: str) -> bool:
    """回滚后若工程目录只剩自动清单/记录，则一并清掉；返回是否删除。"""
    if not isdir(project_dir):
        return False
    leftovers: list[str] = []
    for base, _dirs, files in os.walk(wp(project_dir)):
        for name in files:
            if name not in (MANIFEST_NAME, RECORD_NAME):
                leftovers.append(os.path.join(base, name))
    if leftovers:
        # 即使还有 canvas 等未回滚文件，也清掉空分类目录
        for base, _dirs, _files in os.walk(wp(project_dir), topdown=False):
            try:
                if norm(base) != norm(project_dir) and not os.listdir(base):
                    os.rmdir(base)
            except OSError:
                pass
        return False
    for name in (MANIFEST_NAME, RECORD_NAME):
        p = os.path.join(project_dir, name)
        if isfile(p):
            try:
                os.remove(wp(p))
            except OSError:
                pass
    for base, _dirs, files in os.walk(wp(project_dir), topdown=False):
        try:
            if not os.listdir(base):
                os.rmdir(base)
        except OSError:
            pass
    return not isdir(project_dir)


def save_run(root: str, run: dict[str, Any]) -> str:
    d = os.path.join(root, STATE_DIR, "archive_runs")
    os.makedirs(wp(d), exist_ok=True)
    path = os.path.join(d, f"{run['run_id']}.json")
    write_json(path, run)
    return path


# ==========================================================================
# 主流程：archive
# ==========================================================================
def cli_cmd() -> str:
    return f'"{sys.executable}" "{os.path.abspath(__file__)}"'


def cmd_scan(args: argparse.Namespace) -> int:
    root, archive_name, archive_root = resolve_context(args.root)
    since = parse_since(args.since)
    candidates = scan_candidates(root, archive_root, since)
    projects = parse_projects(archive_root)
    canvases = scan_canvases(root, archive_root)
    notes = load_notes(root)
    data = {
        "root": root,
        "archive_dir": archive_name,
        "archive_root": archive_root,
        "archive_exists": isdir(archive_root),
        "existing_projects": [
            {k: v for k, v in p.items() if k in ("dir_name", "seq", "name", "sep", "parsed")} for p in projects
        ],
        "candidates": candidates,
        "canvases": canvases,
        "notes": notes[-20:],
        "next_seq": (max([p["seq"] for p in projects if p.get("seq")] + [0]) + 1),
        "separator": dominant_sep(projects),
    }
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0

    print(f"# 工作区扫描")
    print(f"\n- 工作区：`{root}`")
    print(f"- 归档目录：`{archive_root}`（{'已存在' if data['archive_exists'] else '不存在，归档时创建'}）")
    print(f"- 下一个序号：{data['next_seq']}；分隔符：{data['separator']!r}")
    print(f"\n## 既有归档（{len(projects)}）")
    if projects:
        for p in projects:
            print(f"- {p['seq_str'] or '—'} | {p['name']} | `{p['dir_name']}`")
    else:
        print("- （无）")
    print(f"\n## 未归档候选（{len(candidates)}）")
    if candidates:
        print("| # | 类型 | 路径 | 文件数 | 大小 | 最近修改 | 建议工程名 |")
        print("|---|---|---|---|---|---|---|")
        for i, c in enumerate(candidates, 1):
            print(
                f"| {i} | {'目录' if c['kind']=='dir' else '文件'} | `{c['path']}` | {c['files']} | "
                f"{human_size(c['size'])} | {fmt_ts(c['mtime'])} | {c['suggested_project']} |"
            )
    else:
        print("- （无）")
    print(f"\n## Canvas（{len(canvases)}）")
    for c in canvases:
        print(f"- `{c['path']}`（{c['nodes']} 节点 / {c['edges']} 连线；{fmt_ts(c['mtime'])}）{c['first']}")
    if not canvases:
        print("- （无，任务完成时会按本次工作流生成）")
    if notes:
        print(f"\n## 任务笔记（最近 {min(len(notes), 20)} 条，共 {len(notes)}）")
        for n in notes[-20:]:
            print(f"- [{n.get('kind')}] {n.get('text')}")
    return 0


def cmd_plan(args: argparse.Namespace) -> int:
    if not args.multi and not args.project:
        abort("单工程计划必须提供正式工程名：--project \"工程名称\"；多工程用 --multi")
    if not args.multi and not args.path and not args.all:
        abort(
            "为避免误归档其他工程，单工程计划请用 --path 指定本任务文件/目录（可重复），"
            "或确认工作区只有本任务后用 --all。"
        )
    root, archive_name, archive_root = resolve_context(args.root)
    since = parse_since(args.since)
    candidates = scan_candidates(root, archive_root, since)
    if not candidates and not args.path:
        abort("工作区没有可归档的候选文件")
    plan = build_plan(
        root,
        archive_name,
        candidates,
        args.project,
        args.path,
        args.multi,
        not args.no_auto_classify,
    )
    out = args.out or os.path.join(root, "guidang-plan.json")
    if exists(out) and not args.force:
        abort(f"计划已存在：{out}（用 --force 覆盖）")
    # 不要把计划文件自己归档进去
    out_abs = norm(out)
    for proj in plan.get("projects", []):
        proj["files"] = [
            f for f in proj.get("files", []) if norm(resolve_path(root, root, str(f.get("path", "")))) != out_abs
        ]
        proj["scope"] = [
            s for s in proj.get("scope", []) if norm(resolve_path(root, root, str(s))) != out_abs
        ]
    plan["projects"] = [p for p in plan.get("projects", []) if p.get("files")]
    if not plan["projects"]:
        abort("排除计划文件后没有可归档内容")
    write_json(out, plan)
    print(f"✅ 已生成归档计划：{out}")
    for p in plan["projects"]:
        cats = Counter(f["category"] for f in p["files"])
        print(f"- {p['name']}：{len(p['files'])} 个文件；" + "，".join(f"{k} {v}" for k, v in cats.items()))
    print("\n下一步：检查/编辑计划（工程名、分类、exclude、canvas），然后运行：")
    print(f'  {cli_cmd()} archive --plan "{out}"')
    return 0


def cmd_archive(args: argparse.Namespace) -> int:
    plan_path = norm(args.plan)
    if not isfile(plan_path):
        abort(f"计划文件不存在：{plan_path}")
    try:
        plan = read_json(plan_path)
    except Exception as exc:
        abort(f"计划读取失败：{exc}")
    plan_dir = os.path.dirname(plan_path)
    root, archive_name, errors, warnings = validate_plan(plan, plan_path)
    archive_root = os.path.join(root, archive_name)
    if exists(archive_root) and not isdir(archive_root):
        abort(f"归档路径已存在但不是目录：{archive_root}")
    if errors:
        print_plan_errors(errors, warnings)
        abort("计划校验未通过，未做任何改动")
    for w in warnings:
        print(f"⚠️ {w}")

    mode = args.mode or plan.get("mode", "move")
    hash_mode = args.hash or plan.get("hash", "auto")
    projects = plan["projects"]
    existing = parse_projects(archive_root)
    reserved: set[int] = set()
    resolved: list[dict[str, Any]] = []

    try:
        seen_dirs: set[str] = set()
        for project in projects:
            info = resolve_project_folder(project, existing, reserved, archive_root)
            key = info["dir_name"].casefold()
            if key in seen_dirs:
                raise ValueError(f"计划内两个工程指向同一目录：{info['dir_name']}")
            seen_dirs.add(key)
            resolved.append(info)
    except ValueError as exc:
        abort(str(exc))

    all_ops: list[dict[str, Any]] = []
    canvas_results: list[dict[str, Any]] = []
    for info, project in zip(resolved, projects):
        project_dir = os.path.join(archive_root, info["dir_name"])
        ops = build_ops(root, project_dir, project, hash_mode)
        all_ops.extend(ops)
        canvas_results.append(
            {
                "project": project.get("name"),
                "project_dir": project_dir,
                "info": info,
                "canvas": (project.get("canvas") or {}),
            }
        )

    # 预检
    pre_errors, pre_warnings = check_ops(all_ops, root, archive_root, mode)
    if pre_errors:
        for e in pre_errors:
            print(f"❌ {e}")
        abort("预检未通过，未做任何改动")
    for w in pre_warnings:
        print(f"⚠️ {w}")

    total_size = sum(op["size"] for op in all_ops)
    print(f"📦 归档计划：{len(projects)} 个工程 / {len(all_ops)} 项 / {human_size(total_size)}")
    print(f"   工作区：{root}")
    print(f"   归档根：{archive_root}")
    print(f"   模式：{mode}；哈希：{hash_mode}")
    print("")
    print("| # | 工程 | 序号 | 源 | 分类 | 动作 | 目标 |")
    print("|---|---|---|---|---|---|---|")
    idx = 0
    for info, project in zip(resolved, projects):
        project_dir = os.path.join(archive_root, info["dir_name"])
        print(f"| — | **{project['name']}** | {info['seq']} | {'合并' if info['merge'] else '新建'} | | | `{info['dir_name']}` |")
        for f in project.get("files", []):
            idx += 1
            src = resolve_path(root, plan_dir, str(f.get("path", "")))
            try:
                dest = compute_dest(root, project_dir, project, f, src)
            except Exception:
                dest = os.path.join(project_dir, str(f.get("category")), os.path.basename(src))
            print(
                f"| {idx} |  |  | `{relpath(src, root)}` | {f.get('category')} | {mode} | `{relpath(dest, root)}` |"
            )

    if not args.apply:
        print("\n🔎 这是预演（dry-run），未移动/复制任何文件。")
        print("   确认后加 `--apply` 执行。")
        if args.json:
            print(
                json.dumps(
                    {
                        "dry_run": True,
                        "root": root,
                        "archive_root": archive_root,
                        "mode": mode,
                        "projects": [
                            {"name": p["name"], "dir": i["dir_name"], "merge": i["merge"], "seq": i["seq"]}
                            for i, p in zip(resolved, projects)
                        ],
                        "ops": [
                            {
                                "project": o["project"],
                                "src": o["source_rel"],
                                "dest": relpath(o["dest"], root),
                                "category": o["category"],
                                "size": o["size"],
                            }
                            for o in all_ops
                        ],
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
        return 0

    # 正式执行
    os.makedirs(wp(archive_root), exist_ok=True)
    lock = ensure_archive_lock(root, args.force)
    run_id = datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:4]
    run: dict[str, Any] = {
        "run_id": run_id,
        "date": today(),
        "created_at": now_iso(),
        "root": root,
        "archive_root": archive_root,
        "mode": mode,
        "hash": hash_mode,
        "session": os.environ.get("OPENCODE_SESSION_ID", ""),
        "projects": [],
        "undo": [],
        "created_dirs": [],
    }
    exit_code = 0
    try:
        for info, project in zip(resolved, projects):
            project_dir = os.path.join(archive_root, info["dir_name"])
            first = not isdir(project_dir)
            os.makedirs(wp(project_dir), exist_ok=True)
            if first:
                run["created_dirs"].append(project_dir)
            project_ops = [o for o in all_ops if o["project"] == project.get("name")]
            canvas_result = prepare_canvas(
                project, project_dir, root, archive_root, plan_dir, hash_mode, apply=True
            )
            # prepare_canvas 可能给 project.files 追加 canvas；补建对应 op
            known = {norm(o["src"]) for o in project_ops}
            for f in project.get("files", []):
                src = resolve_path(root, plan_dir, str(f.get("path", "")))
                if norm(src) not in known and isfile(src):
                    extra = build_ops(root, project_dir, {"name": project["name"], "files": [f], "source_root": None}, hash_mode)
                    project_ops.extend(extra)
                    known.add(norm(src))
            def record_progress(op: dict[str, Any]) -> None:
                if op["status"] == "done" and mode == "move":
                    run["undo"].append(
                        {
                            "src": op["src"],
                            "dest": op["dest"],
                            "kind": op["kind"],
                            "status": "done",
                        }
                    )
                # 每完成一项就落盘，进程被中断也能 restore
                save_run(root, run)

            done = execute_ops(
                project_ops, mode, hash_mode, not args.no_prune_empty, root, on_done=record_progress
            )
            all_ops = [o for o in all_ops if o["project"] != project.get("name")] + done
            # canvas 文件本身可能被本次移动：把记录里的路径改成归档后的真实路径
            if canvas_result.get("path"):
                for op in done:
                    if op["status"] == "done" and norm(op["src"]) == norm(canvas_result["path"]):
                        canvas_result["path"] = op["dest"]
                        break
            added = sum(1 for op in done if op["status"] == "done")
            project_run = {
                "run_id": run_id,
                "date": run["date"],
                "mode": mode,
                "root": root,
                "seq": info["seq"],
                "first": first,
                "session": run["session"],
                "canvas": canvas_result,
            }
            manifest, stats = write_manifest(project_dir, project, project_run, done, hash_mode)
            failed = [o for o in done if o["status"] == "failed"]
            if failed:
                exit_code = 1
            run["projects"].append(
                {
                    "name": project["name"],
                    "dir": info["dir_name"],
                    "seq": info["seq"],
                    "merge": info["merge"],
                    "files": stats["files"],
                    "added": stats["added"],
                    "failed": stats["failed"],
                    "manifest": manifest,
                    "canvas": canvas_result,
                }
            )
            seq_label = f"{info['seq']:02d}" if isinstance(info.get("seq"), int) else "--"
            print(f"\n✅ [{seq_label}] {project['name']} -> {project_dir}")
            print(f"   文件 {stats['files']}（本次 {stats['added']}）/ {human_size(stats['size'])}；失败 {stats['failed']}")
            if canvas_result.get("action") != "none":
                print(f"   Canvas：{canvas_result.get('action')} -> {canvas_result.get('path') or '—'}")
            if canvas_result.get("warning"):
                print(f"   ⚠️ {canvas_result['warning']}")

        index_path = rebuild_index(archive_root)
        run_path = save_run(root, run)
        print(f"\n📑 归档索引：{index_path}")
        print(f"🧾 运行记录：{run_path}")
        print(f"↩️ 回滚命令：{cli_cmd()} restore --run {run_id} --apply")
        if args.json:
            print(
                json.dumps(
                    {"ok": exit_code == 0, "run_id": run_id, "run_log": run_path, "index": index_path, "projects": run["projects"]},
                    ensure_ascii=False,
                    indent=2,
                )
            )
        return exit_code
    except Exception as exc:
        eprint(f"❌ 归档中断：{type(exc).__name__}: {exc}")
        eprint(f"   已保存运行记录：{os.path.join(root, STATE_DIR, 'archive_runs', run_id + '.json')}")
        eprint("   可先用 restore 预演，或人工核对后再处理。")
        raise
    finally:
        release_lock(lock)


def cmd_restore(args: argparse.Namespace) -> int:
    root, archive_name, archive_root = resolve_context(args.root)
    run_dir = os.path.join(root, STATE_DIR, "archive_runs")
    if not isdir(run_dir):
        abort("没有运行记录目录 .guidang/archive_runs")
    if args.run in (None, "latest"):
        files = sorted(Path(run_dir).glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        if not files:
            abort("没有可回滚的运行记录")
        run_path = str(files[0])
    else:
        run_path = os.path.join(run_dir, f"{args.run}.json")
        if not isfile(run_path):
            candidates = list(Path(run_dir).glob(f"*{args.run}*.json"))
            if len(candidates) != 1:
                abort(f"找不到唯一运行记录：{args.run}")
            run_path = str(candidates[0])
    run = read_json(run_path)
    undo = run.get("undo") or []
    if not undo:
        print("该记录没有可回滚的移动项（可能是 copy 模式）。")
        return 0
    ops = []
    for u in reversed(undo):
        src, dest = norm(u["src"]), norm(u["dest"])
        if not exists(dest):
            ops.append({**u, "restore_status": "missing", "note": "归档目标已不存在"})
        elif exists(src):
            ops.append({**u, "restore_status": "conflict", "note": "原位置已有同名文件，未覆盖"})
        else:
            ops.append({**u, "restore_status": "ready", "note": ""})
    ready = [o for o in ops if o["restore_status"] == "ready"]
    print(f"↩️ 回滚 {run['run_id']}：可恢复 {len(ready)} / {len(ops)}")
    for o in ops:
        print(f"- [{o['restore_status']}] {relpath(o['src'], root)} <- {relpath(o['dest'], root)} {o['note']}")
    if not args.apply:
        print("\n这是预演，未移动任何文件。确认后加 `--apply`。")
        return 0
    failed = 0
    for o in ready:
        try:
            os.makedirs(wp(os.path.dirname(o["src"])), exist_ok=True)
            shutil.move(wp(o["dest"]), wp(o["src"]))
        except Exception as exc:
            failed += 1
            eprint(f"❌ 恢复失败 {o['src']}：{exc}")
    # 若某工程的文件已全部回滚，清掉自动生成的清单/记录与空目录
    project_dirs: set[str] = set()
    for o in ready:
        r = relpath(o["dest"], archive_root)
        if r and not r.startswith(".."):
            project_dirs.add(os.path.join(archive_root, r.split(os.sep)[0]))
    for d in project_dirs:
        cleanup_project_if_empty(d)
    if isdir(archive_root):
        rebuild_index(archive_root)
    print(f"\n✅ 回滚完成：成功 {len(ready) - failed}，失败 {failed}")
    return 0 if failed == 0 else 1


def cmd_index(args: argparse.Namespace) -> int:
    root, _archive_name, archive_root = resolve_context(args.root)
    os.makedirs(wp(archive_root), exist_ok=True)
    path = rebuild_index(archive_root)
    print(f"✅ 已重建归档索引：{path}")
    projects = parse_projects(archive_root)
    print(f"   工程 {len(projects)} 个")
    return 0


def cmd_note(args: argparse.Namespace) -> int:
    root, _archive_name, _archive_root = resolve_context(args.root)
    if args.note_command == "list":
        notes = load_notes(root)
        if args.project:
            notes = [n for n in notes if n.get("project") == args.project]
        if args.json:
            print(json.dumps(notes, ensure_ascii=False, indent=2))
        else:
            for n in notes:
                print(f"- {n.get('ts')} [{n.get('kind')}] {n.get('project') or '—'}：{n.get('text')}")
        return 0
    if not args.text:
        abort("note 需要 --text")
    note = add_note(root, args.text, args.kind or "requirement", args.project or "")
    print(f"✅ 已记录：{note['ts']} [{note['kind']}] {note['text']}")
    return 0


# ==========================================================================
# CLI
# ==========================================================================
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="guidang.skill 归档引擎")
    p.add_argument("--version", action="version", version=f"guidang.skill {VERSION}")
    sub = p.add_subparsers(dest="command", required=True)

    sp = sub.add_parser("scan", help="扫描工作区现状")
    sp.add_argument("--root")
    sp.add_argument("--since")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_scan)

    sp = sub.add_parser("plan", help="生成归档计划")
    sp.add_argument("--root")
    sp.add_argument("--project")
    sp.add_argument("--path", action="append", help="只归档指定路径（可重复）")
    sp.add_argument("--multi", action="store_true", help="按顶层目录/建议工程名拆成多个工程")
    sp.add_argument("--all", action="store_true", help="单工程时明确归档全部未归档候选（慎用）")
    sp.add_argument("--since")
    sp.add_argument("--out")
    sp.add_argument("--force", action="store_true")
    sp.add_argument("--no-auto-classify", action="store_true")
    sp.set_defaults(func=cmd_plan)

    sp = sub.add_parser("archive", help="按计划归档")
    sp.add_argument("--plan", required=True)
    sp.add_argument("--apply", action="store_true", help="真正执行；不加则 dry-run")
    sp.add_argument("--mode", choices=["move", "copy"])
    sp.add_argument("--hash", choices=["always", "auto", "never"])
    sp.add_argument("--no-prune-empty", action="store_true")
    sp.add_argument("--force", action="store_true")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_archive)

    sp = sub.add_parser("restore", help="回滚一次归档")
    sp.add_argument("--run", default="latest")
    sp.add_argument("--root")
    sp.add_argument("--apply", action="store_true")
    sp.set_defaults(func=cmd_restore)

    sp = sub.add_parser("index", help="重建归档索引")
    sp.add_argument("--root")
    sp.set_defaults(func=cmd_index)

    sp = sub.add_parser("note", help="记录任务要求/约束/决策")
    sp.add_argument("--root")
    sp.add_argument("--text")
    sp.add_argument("--kind", default="requirement")
    sp.add_argument("--project")
    sp.add_argument("--json", action="store_true")
    nsub = sp.add_subparsers(dest="note_command")
    lp = nsub.add_parser("list", help="列出任务笔记")
    lp.add_argument("--root")
    lp.add_argument("--project")
    lp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_note)

    return p


def main(argv: Iterable[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        return int(args.func(args))
    except SystemExit:
        raise
    except KeyboardInterrupt:
        eprint("\n已中断。已完成的移动可用 restore 回滚。")
        return 130
    except Exception as exc:
        eprint(f"❌ {type(exc).__name__}: {exc}")
        if os.environ.get("GUIDANG_DEBUG"):
            raise
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
