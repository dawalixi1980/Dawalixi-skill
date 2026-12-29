#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""canvas_tool.py — Obsidian .canvas 的创建、校验、巡检与增量更新。

只依赖 Python 标准库。所有写入均为原子写，并在修改前自动备份。

子命令：
  inspect  <canvas>                         输出分组/节点/连线/告警
  validate <canvas>                         校验结构，错误时退出码 1
  create   --spec <spec.json> [--output x]  按结构化 spec 生成 canvas（自动布局）
  append   --canvas <canvas> --text ...     追加“新增要求与约束”节点并连线

spec 格式见 references/canvas-spec.md。
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import sys
import tempfile
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

try:  # Windows 管道/控制台统一 UTF-8，避免中文乱码
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

SIDES = {"left", "right", "top", "bottom"}
COLORS = {"1", "2", "3", "4", "5", "6"}
NODE_TYPES = {"text", "file", "link", "group"}
REQUIRED_HEADINGS = ("# 新增要求与约束", "# 新增要求", "# 全局约束", "# 约束与要求")


# --------------------------------------------------------------------------
# 基础工具
# --------------------------------------------------------------------------
def now_stamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S_%f")


def wp(path: str | os.PathLike[str]) -> str:
    p = os.path.abspath(str(path))
    if os.name != "nt" or len(p) < 240 or p.startswith("\\\\?\\"):
        return p
    if p.startswith("\\\\"):
        return "\\\\?\\UNC\\" + p[2:]
    return "\\\\?\\" + p


def today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def eprint(*args: Any) -> None:
    print(*args, file=sys.stderr)


def read_json(path: str | os.PathLike[str]) -> Any:
    with open(path, "r", encoding="utf-8-sig") as f:
        return json.load(f)


def atomic_write_json(path: str | os.PathLike[str], data: Any) -> None:
    path = os.path.abspath(str(path))
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".canvas_", suffix=".tmp", dir=os.path.dirname(path) or ".")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def load_canvas(path: str | os.PathLike[str]) -> dict[str, Any]:
    raw = read_json(path)
    if not isinstance(raw, dict):
        raise ValueError("canvas 顶层必须是 JSON 对象")
    raw.setdefault("nodes", [])
    raw.setdefault("edges", [])
    if not isinstance(raw["nodes"], list) or not isinstance(raw["edges"], list):
        raise ValueError("canvas 的 nodes/edges 必须是数组")
    return raw


def is_wide(ch: str) -> bool:
    return unicodedata.east_asian_width(ch) in ("W", "F")


def text_units(text: str) -> int:
    return sum(2 if is_wide(ch) else 1 for ch in text)


def estimate_height(text: str, width: int) -> int:
    """按 14px 字号估算文本节点高度，避免生成后文字被截断。"""
    usable_px = max(60, int(width) - 28)
    capacity = max(8, usable_px / 7.0)  # 半角字符约 7px
    lines = 0
    for raw in str(text).split("\n"):
        if not raw.strip():
            lines += 1
            continue
        lines += max(1, math.ceil(text_units(raw) / capacity))
    return max(84, min(1400, int(lines * 21 + 32)))


def sanitize_id(value: str, fallback: str = "node") -> str:
    value = re.sub(r"[^\w\u4e00-\u9fff.-]+", "_", str(value), flags=re.UNICODE).strip("._-")
    return value or fallback


def find_state_root(start: str | os.PathLike[str]) -> str:
    """从 canvas 所在目录向上找 .guidang/.obsidian/.git/归档目录，用于放备份。"""
    origin = os.path.abspath(str(start))
    if os.path.isfile(origin):
        origin = os.path.dirname(origin)
    cur = origin
    while True:
        if (
            os.path.isdir(os.path.join(cur, ".guidang"))
            or os.path.isdir(os.path.join(cur, ".obsidian"))
            or os.path.isdir(os.path.join(cur, ".git"))
            or any(
                os.path.isdir(os.path.join(cur, name))
                for name in ("归档文件夹", "归档", "成果归档", "投标成果归档", "Archive")
            )
        ):
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            # 到盘符根还没有工作区标记：备份放在 canvas 自己所在目录，避免污染磁盘根
            return origin
        cur = parent


def backup_canvas(path: str) -> str:
    root = find_state_root(path)
    backup_dir = os.path.join(root, ".guidang", "canvas_backup")
    os.makedirs(wp(backup_dir), exist_ok=True)
    dest = os.path.join(backup_dir, f"{now_stamp()}_{os.path.basename(path)}")
    shutil.copy2(wp(path), wp(dest))
    return dest


# --------------------------------------------------------------------------
# 校验
# --------------------------------------------------------------------------
def validate_canvas(data: dict[str, Any], base_dir: str | None = None) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []

    nodes = data.get("nodes")
    edges = data.get("edges")
    if not isinstance(nodes, list):
        errors.append("nodes 必须是数组")
        nodes = []
    if not isinstance(edges, list):
        errors.append("edges 必须是数组")
        edges = []

    ids: set[str] = set()
    text_nodes: list[dict[str, Any]] = []
    for i, node in enumerate(nodes):
        where = f"nodes[{i}]"
        if not isinstance(node, dict):
            errors.append(f"{where} 不是对象")
            continue
        nid = node.get("id")
        if not isinstance(nid, str) or not nid.strip():
            errors.append(f"{where}.id 缺失或不是字符串")
            continue
        if nid in ids:
            errors.append(f"节点 id 重复：{nid}")
        ids.add(nid)
        ntype = node.get("type")
        if ntype not in NODE_TYPES:
            errors.append(f"{nid}: type 必须是 text/file/link/group 之一，当前={ntype!r}")
        if ntype == "text":
            if not isinstance(node.get("text"), str):
                errors.append(f"{nid}: text 节点缺少 text 字符串")
            text_nodes.append(node)
        elif ntype == "group":
            if not isinstance(node.get("label"), str):
                errors.append(f"{nid}: group 节点缺少 label")
        elif ntype == "file":
            f = node.get("file")
            if not isinstance(f, str) or not f:
                errors.append(f"{nid}: file 节点缺少 file")
            elif base_dir and not os.path.exists(os.path.join(base_dir, f)):
                warnings.append(f"{nid}: file 指向的文件不存在 -> {f}")
        elif ntype == "link":
            if not isinstance(node.get("url"), str) or not node.get("url"):
                errors.append(f"{nid}: link 节点缺少 url")

        for key in ("x", "y", "width", "height"):
            val = node.get(key)
            if not isinstance(val, (int, float)):
                errors.append(f"{nid}: {key} 必须是数字")
            elif key in ("width", "height") and val <= 0:
                errors.append(f"{nid}: {key} 必须大于 0")
        color = node.get("color")
        if color is not None and str(color) not in COLORS:
            warnings.append(f"{nid}: color={color!r} 不是 1-6，Obsidian 可能忽略")

    edge_ids: set[str] = set()
    edge_pairs: set[tuple[str, str]] = set()
    for i, edge in enumerate(edges):
        where = f"edges[{i}]"
        if not isinstance(edge, dict):
            errors.append(f"{where} 不是对象")
            continue
        eid = edge.get("id")
        if eid is not None and (not isinstance(eid, str) or not eid.strip()):
            errors.append(f"{where}.id 必须是非空字符串")
        elif isinstance(eid, str):
            if eid in edge_ids:
                errors.append(f"连线 id 重复：{eid}")
            edge_ids.add(eid)
        frm, to = edge.get("fromNode"), edge.get("toNode")
        if frm not in ids:
            errors.append(f"{where}: fromNode 不存在 -> {frm!r}")
        if to not in ids:
            errors.append(f"{where}: toNode 不存在 -> {to!r}")
        if isinstance(frm, str) and isinstance(to, str):
            if (frm, to) in edge_pairs:
                warnings.append(f"重复连线：{frm} -> {to}")
            edge_pairs.add((frm, to))
        for side_key in ("fromSide", "toSide"):
            side = edge.get(side_key)
            if side is not None and side not in SIDES:
                errors.append(f"{where}: {side_key} 必须是 left/right/top/bottom，当前={side!r}")
        if not isinstance(edge.get("label", ""), str):
            errors.append(f"{where}: label 必须是字符串")

    # 环检测（仅提示，不阻断）
    adj: dict[str, list[str]] = {n["id"]: [] for n in nodes if isinstance(n, dict) and isinstance(n.get("id"), str)}
    indeg = {n: 0 for n in adj}
    for edge in edges:
        if not isinstance(edge, dict):
            continue
        a, b = edge.get("fromNode"), edge.get("toNode")
        if a in adj and b in adj and a != b:
            adj[a].append(b)
            indeg[b] += 1
    queue = [n for n, d in indeg.items() if d == 0]
    seen = 0
    while queue:
        cur = queue.pop()
        seen += 1
        for nxt in adj[cur]:
            indeg[nxt] -= 1
            if indeg[nxt] == 0:
                queue.append(nxt)
    if seen < len(adj):
        warnings.append(f"存在环或自环，涉及 {len(adj) - seen} 个节点；canvas-skill 拓扑执行序会告警")

    # 重叠检测（仅 text 节点，重叠比例 > 35% 提示）
    for i in range(len(text_nodes)):
        a = text_nodes[i]
        for j in range(i + 1, len(text_nodes)):
            b = text_nodes[j]
            ratio = _overlap_ratio(a, b)
            if ratio > 0.35:
                warnings.append(f"节点重叠 {ratio:.0%}：{a.get('id')} 与 {b.get('id')}")

    return errors, warnings


def _overlap_ratio(a: dict[str, Any], b: dict[str, Any]) -> float:
    try:
        ax, ay, aw, ah = float(a["x"]), float(a["y"]), float(a["width"]), float(a["height"])
        bx, by, bw, bh = float(b["x"]), float(b["y"]), float(b["width"]), float(b["height"])
    except (KeyError, TypeError, ValueError):
        return 0.0
    ix = max(0.0, min(ax + aw, bx + bw) - max(ax, bx))
    iy = max(0.0, min(ay + ah, by + bh) - max(ay, by))
    inter = ix * iy
    if inter <= 0:
        return 0.0
    return inter / max(1.0, min(aw * ah, bw * bh))


# --------------------------------------------------------------------------
# 自动布局
# --------------------------------------------------------------------------
def _topo_depth(ids: list[str], edges: list[dict[str, Any]], order: dict[str, int]) -> dict[str, int]:
    adj: dict[str, list[str]] = {i: [] for i in ids}
    indeg: dict[str, int] = {i: 0 for i in ids}
    for edge in edges:
        a, b = edge.get("fromNode"), edge.get("toNode")
        if a in adj and b in adj and a != b:
            adj[a].append(b)
            indeg[b] += 1
    depth = {i: 0 for i in ids}
    queue = sorted([i for i in ids if indeg[i] == 0], key=lambda x: order.get(x, 0))
    while queue:
        cur = queue.pop(0)
        for nxt in sorted(adj[cur], key=lambda x: order.get(x, 0)):
            depth[nxt] = max(depth[nxt], depth[cur] + 1)
            indeg[nxt] -= 1
            if indeg[nxt] == 0:
                queue.append(nxt)
    # 环内节点：放到最右列，保持可见
    remaining = [i for i in ids if indeg[i] > 0]
    if remaining:
        base = max(depth.values(), default=0) + 1
        for i in remaining:
            depth[i] = max(depth[i], base)
    return depth


def _auto_side(a: dict[str, Any], b: dict[str, Any]) -> tuple[str, str]:
    ax, ay, aw, ah = float(a["x"]), float(a["y"]), float(a["width"]), float(a["height"])
    bx, by, bw, bh = float(b["x"]), float(b["y"]), float(b["width"]), float(b["height"])
    if bx >= ax + aw * 0.6:
        return "right", "left"
    if bx + bw <= ax + aw * 0.4:
        return "left", "right"
    if by >= ay + ah * 0.5:
        return "bottom", "top"
    if by + bh <= ay + ah * 0.5:
        return "top", "bottom"
    return "right", "left"


def layout_canvas(data: dict[str, Any]) -> dict[str, Any]:
    """给没有坐标的节点自动排版；已有的显式坐标保留。"""
    nodes: list[dict[str, Any]] = [n for n in data.get("nodes", []) if isinstance(n, dict)]
    edges: list[dict[str, Any]] = [e for e in data.get("edges", []) if isinstance(e, dict)]
    groups_raw = data.get("groups")
    if isinstance(groups_raw, list):
        group_defs = [g for g in groups_raw if isinstance(g, dict)]
    elif isinstance(groups_raw, dict):
        group_defs = [{"id": k, **v} for k, v in groups_raw.items() if isinstance(v, dict)]
    else:
        group_defs = []

    # 分组：id/label 双索引
    group_by_key: dict[str, dict[str, Any]] = {}
    for g in group_defs:
        gid = str(g.get("id") or g.get("label") or "").strip()
        if not gid:
            continue
        g = dict(g)
        g["id"] = gid
        g.setdefault("label", gid)
        group_by_key[gid] = g
        group_by_key[str(g["label"])] = g
        group_by_key[sanitize_id(str(g["label"]))] = g

    text_nodes: list[dict[str, Any]] = []
    other_nodes: list[dict[str, Any]] = []
    order: dict[str, int] = {}
    for idx, n in enumerate(nodes):
        nid = str(n.get("id") or f"node_{idx + 1}")
        n["id"] = nid
        order[nid] = idx
        if n.get("type") == "group":
            continue
        if n.get("type") == "text":
            text_nodes.append(n)
        else:
            other_nodes.append(n)
        if "width" not in n:
            n["width"] = 420
        n["width"] = max(220, min(820, int(n.get("width") or 420)))
        if n.get("type") == "text":
            n["height"] = max(84, int(n.get("height") or estimate_height(str(n.get("text", "")), int(n["width"]))))

    ids = [str(n["id"]) for n in text_nodes if n.get("type") == "text"]
    dep = _topo_depth(ids, edges, order)

    # 先按“分组列”排版：每组一列，组内按拓扑深度/文本顺序纵向排列。
    # 这样不会出现不同分组的节点被塞进同一列、分组框互相覆盖的问题。
    group_order: list[str] = []
    for g in group_defs:
        gid = str(g.get("id") or g.get("label") or "").strip()
        if gid and gid not in group_order:
            group_order.append(gid)
    group_by_id: dict[str, dict[str, Any]] = {}
    for g in group_defs:
        gid = str(g.get("id") or g.get("label") or "").strip()
        if gid:
            group_by_id[gid] = g

    buckets: dict[str, list[dict[str, Any]]] = {}
    ungrouped: list[dict[str, Any]] = []
    for n in text_nodes:
        raw_group = n.get("group")
        if not raw_group:
            ungrouped.append(n)
            continue
        g = group_by_key.get(str(raw_group)) or group_by_key.get(sanitize_id(str(raw_group)))
        if not g:
            gid = sanitize_id(str(raw_group))
            g = {"id": gid, "label": str(raw_group)}
            group_by_key[str(raw_group)] = g
            group_by_key[gid] = g
            group_by_id[gid] = g
            group_order.append(gid)
        n["_group_id"] = g["id"]
        buckets.setdefault(g["id"], []).append(n)

    def group_avg_depth(gid: str) -> float:
        members = buckets.get(gid) or []
        if not members:
            return 10_000.0
        values = [dep.get(n["id"], 0) for n in members]
        return sum(values) / len(values)

    def group_sort_key(gid: str) -> tuple[float, int]:
        label = str((group_by_id.get(gid) or {}).get("label", ""))
        if any(k in label for k in ("全局", "约束", "规则")):
            return (-1.0, group_order.index(gid))
        return (group_avg_depth(gid), group_order.index(gid))

    # 组顺序：全局约束固定最左；其余按平均拓扑深度，其次 spec 声明顺序
    ordered_groups = [
        gid
        for gid in sorted(group_order, key=group_sort_key)
        if buckets.get(gid)
    ]

    group_nodes: list[dict[str, Any]] = []
    col_x = 0.0
    for gid in ordered_groups:
        members = buckets[gid]
        members.sort(key=lambda n: order.get(n["id"], 0))
        col_w = max(float(n["width"]) for n in members) + 56
        y = 0.0
        for n in members:
            if not all(isinstance(n.get(k), (int, float)) for k in ("x", "y")):
                n["x"] = col_x + 28
                n["y"] = y
                y += float(n["height"]) + 44
            else:
                y = max(y, float(n["y"]) + float(n["height"]) + 44)
        g = group_by_id.get(gid) or {"id": gid, "label": gid}
        min_x = min(float(n["x"]) for n in members) - 28
        min_y = min(float(n["y"]) for n in members) - 58
        max_x = max(float(n["x"]) + float(n["width"]) for n in members) + 28
        max_y = max(float(n["y"]) + float(n["height"]) for n in members) + 28
        group_nodes.append(
            {
                "id": f"group_{sanitize_id(gid)}",
                "type": "group",
                "label": str(g.get("label", gid)),
                "x": min_x,
                "y": min_y,
                "width": max_x - min_x,
                "height": max_y - min_y,
                **({"color": str(g["color"])} if g.get("color") is not None else {}),
            }
        )
        col_x += max(col_w, max_x - min_x) + 90

    # 未分组节点单独一列
    if ungrouped:
        ungrouped.sort(key=lambda n: (dep.get(n["id"], 0), order.get(n["id"], 0)))
        y = 0.0
        for n in ungrouped:
            if not all(isinstance(n.get(k), (int, float)) for k in ("x", "y")):
                n["x"] = col_x + 28
                n["y"] = y
                y += float(n["height"]) + 44
            else:
                y = max(y, float(n["y"]) + float(n["height"]) + 44)

    # 显式传入的 group 节点（无成员）保留
    generated_group_ids = {g["id"] for g in group_nodes}
    for n in nodes:
        if n.get("type") == "group" and n.get("id") not in generated_group_ids:
            group_nodes.append(n)

    # 清理临时字段
    for n in text_nodes:
        n.pop("_group_id", None)

    # 连线端点/ID/方向
    used_edge_ids: set[str] = set()
    final_edges: list[dict[str, Any]] = []
    node_map = {str(n["id"]): n for n in text_nodes + other_nodes}
    for idx, e in enumerate(edges):
        a, b = e.get("fromNode"), e.get("toNode")
        if a not in node_map or b not in node_map:
            final_edges.append(e)
            continue
        e = dict(e)
        base = f"e_{sanitize_id(str(a))}_{sanitize_id(str(b))}"
        eid = str(e.get("id") or base)
        if eid in used_edge_ids:
            k = 2
            while f"{eid}_{k}" in used_edge_ids:
                k += 1
            eid = f"{eid}_{k}"
        used_edge_ids.add(eid)
        e["id"] = eid
        if not e.get("fromSide") or not e.get("toSide"):
            fs, ts = _auto_side(node_map[a], node_map[b])
            e.setdefault("fromSide", fs)
            e.setdefault("toSide", ts)
        e["fromNode"], e["toNode"] = a, b
        final_edges.append(e)

    data["nodes"] = group_nodes + text_nodes + other_nodes
    data["edges"] = final_edges
    data.pop("groups", None)
    data.pop("title", None)
    return data


# --------------------------------------------------------------------------
# 子命令
# --------------------------------------------------------------------------
def cmd_validate(args: argparse.Namespace) -> int:
    try:
        data = load_canvas(args.canvas)
    except Exception as exc:
        eprint(f"读取失败：{exc}")
        return 2
    errors, warnings = validate_canvas(data, base_dir=os.path.dirname(os.path.abspath(args.canvas)))
    if args.json:
        print(json.dumps({"ok": not errors, "errors": errors, "warnings": warnings}, ensure_ascii=False, indent=2))
    else:
        print(f"文件：{os.path.abspath(args.canvas)}")
        print(f"节点：{len(data.get('nodes', []))}  连线：{len(data.get('edges', []))}")
        if errors:
            print(f"\n❌ 错误 {len(errors)} 项：")
            for e in errors:
                print(f"  - {e}")
        if warnings:
            print(f"\n⚠️ 告警 {len(warnings)} 项：")
            for w in warnings:
                print(f"  - {w}")
        if not errors:
            print("\n✅ 结构校验通过")
    return 1 if errors else 0


def cmd_inspect(args: argparse.Namespace) -> int:
    try:
        data = load_canvas(args.canvas)
    except Exception as exc:
        eprint(f"读取失败：{exc}")
        return 2
    errors, warnings = validate_canvas(data, base_dir=os.path.dirname(os.path.abspath(args.canvas)))
    nodes = data.get("nodes", [])
    edges = data.get("edges", [])
    groups = [n for n in nodes if n.get("type") == "group"]
    texts = [n for n in nodes if n.get("type") == "text"]

    if args.json:
        print(
            json.dumps(
                {
                    "file": os.path.abspath(args.canvas),
                    "stats": {"nodes": len(nodes), "texts": len(texts), "groups": len(groups), "edges": len(edges)},
                    "nodes": nodes,
                    "edges": edges,
                    "errors": errors,
                    "warnings": warnings,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 1 if errors else 0

    print(f"# Canvas 巡检：{os.path.basename(args.canvas)}")
    print(f"\n- 节点 {len(nodes)}（text {len(texts)} / group {len(groups)}）/ 连线 {len(edges)}")
    if groups:
        print("\n## 分组")
        for g in groups:
            inside = [
                n.get("id")
                for n in nodes
                if n.get("type") != "group"
                and isinstance(n.get("x"), (int, float))
                and isinstance(n.get("y"), (int, float))
                and n["x"] >= g.get("x", 0)
                and n["y"] >= g.get("y", 0)
                and n["x"] + n.get("width", 0) <= g.get("x", 0) + g.get("width", 0)
                and n["y"] + n.get("height", 0) <= g.get("y", 0) + g.get("height", 0)
            ]
            print(f"- **{g.get('label', '')}**（{len(inside)} 个）：{', '.join(map(str, inside)) or '空'}")
    print("\n## 节点")
    print("| id | 类型 | 首行 | 位置 | 尺寸 |")
    print("|---|---|---|---|---|")
    for n in nodes:
        text = str(n.get("text") or n.get("label") or n.get("file") or n.get("url") or "").split("\n")[0]
        print(
            f"| `{n.get('id')}` | {n.get('type')} | {text[:42]} | "
            f"{n.get('x', '?')},{n.get('y', '?')} | {n.get('width', '?')}×{n.get('height', '?')} |"
        )
    if edges:
        print("\n## 连线")
        print("| from | → | to | label |")
        print("|---|---|---|---|")
        for e in edges:
            print(f"| `{e.get('fromNode')}` | → | `{e.get('toNode')}` | {e.get('label', '')} |")
    if errors or warnings:
        print("\n## 告警")
        for e in errors:
            print(f"- ❌ {e}")
        for w in warnings:
            print(f"- ⚠️ {w}")
    else:
        print("\n✅ 无告警")
    return 1 if errors else 0


def cmd_create(args: argparse.Namespace) -> int:
    spec_path = os.path.abspath(args.spec)
    try:
        spec = read_json(spec_path)
    except Exception as exc:
        eprint(f"spec 读取失败：{exc}")
        return 2
    if not isinstance(spec, dict):
        eprint("spec 顶层必须是 JSON 对象")
        return 2

    raw_nodes = spec.get("nodes")
    if not isinstance(raw_nodes, list) or not raw_nodes:
        eprint("spec.nodes 必须是非空数组")
        return 2

    nodes: list[dict[str, Any]] = []
    used_ids: set[str] = set()
    raw_to_id: dict[str, str] = {}
    for idx, raw in enumerate(raw_nodes):
        if not isinstance(raw, dict):
            eprint(f"spec.nodes[{idx}] 不是对象")
            return 2
        text = raw.get("text")
        if not isinstance(text, str) or not text.strip():
            eprint(f"spec.nodes[{idx}] 缺少 text")
            return 2
        raw_id = str(raw.get("id") or f"node_{idx + 1}")
        nid = sanitize_id(raw_id, f"node_{idx + 1}")
        if nid in used_ids:
            nid = f"{nid}_{idx + 1}"
        used_ids.add(nid)
        raw_to_id[raw_id] = nid
        raw_to_id[nid] = nid
        width = max(220, min(820, int(raw.get("width") or 420)))
        node: dict[str, Any] = {
            "id": nid,
            "type": "text",
            "text": text,
            "width": width,
            "height": max(84, int(raw.get("height") or estimate_height(text, width))),
        }
        if raw.get("color") is not None:
            color = str(raw["color"])
            node["color"] = color if color in COLORS else "4"
        if raw.get("group"):
            node["group"] = str(raw["group"])
        if isinstance(raw.get("x"), (int, float)):
            node["x"] = raw["x"]
        if isinstance(raw.get("y"), (int, float)):
            node["y"] = raw["y"]
        nodes.append(node)

    raw_edges = spec.get("edges") or []
    if not isinstance(raw_edges, list):
        eprint("spec.edges 必须是数组")
        return 2
    edges: list[dict[str, Any]] = []
    for idx, raw in enumerate(raw_edges):
        if not isinstance(raw, dict):
            eprint(f"spec.edges[{idx}] 不是对象")
            return 2
        a, b = raw.get("from"), raw.get("to")
        if not a or not b:
            eprint(f"spec.edges[{idx}] 缺少 from/to")
            return 2
        a = raw_to_id.get(str(a), str(a))
        b = raw_to_id.get(str(b), str(b))
        edge: dict[str, Any] = {"fromNode": str(a), "toNode": str(b)}
        if raw.get("label"):
            edge["label"] = str(raw["label"])
        if raw.get("fromSide"):
            edge["fromSide"] = str(raw["fromSide"])
        if raw.get("toSide"):
            edge["toSide"] = str(raw["toSide"])
        if raw.get("color") is not None:
            edge["color"] = str(raw["color"])
        edges.append(edge)

    data: dict[str, Any] = {"nodes": nodes, "edges": edges}
    if spec.get("groups"):
        data["groups"] = spec["groups"]
    data = layout_canvas(data)

    errors, warnings = validate_canvas(data, base_dir=os.path.dirname(spec_path))
    if errors:
        eprint("生成结果校验失败：")
        for e in errors:
            eprint(f"  - {e}")
        return 2
    for w in warnings:
        eprint(f"⚠️ {w}")

    out = args.output or spec.get("output") or f"{spec.get('title') or os.path.splitext(os.path.basename(spec_path))[0]}.canvas"
    if not os.path.isabs(out):
        base = os.path.dirname(spec_path)
        out = os.path.join(base, out)
    if os.path.isfile(out):
        backup_canvas(out)
    atomic_write_json(out, data)
    if args.json:
        print(json.dumps({"ok": True, "output": os.path.abspath(out), "nodes": len(data["nodes"]), "edges": len(data["edges"])}, ensure_ascii=False, indent=2))
    else:
        print(f"✅ 已生成：{os.path.abspath(out)}")
        print(f"   节点 {len(data['nodes'])}（分组 {sum(1 for n in data['nodes'] if n.get('type') == 'group')}）/ 连线 {len(data['edges'])}")
    return 0


def _append_section(existing: str, date: str, bullets: list[str], title: str) -> tuple[str, list[str]]:
    existing_lines = {line.strip() for line in existing.splitlines() if line.strip()}
    new_lines = [f"- {b.strip().lstrip('- ').strip()}" for b in bullets if b.strip()]
    new_lines = [line for line in new_lines if line not in existing_lines]
    if not new_lines:
        return existing, []
    section = f"## {date}\n" + "\n".join(new_lines)
    if not existing.strip():
        return f"{title}\n\n{section}", new_lines
    return existing.rstrip() + "\n\n" + section, new_lines


def cmd_append(args: argparse.Namespace) -> int:
    canvas_path = os.path.abspath(args.canvas)
    if not os.path.isfile(canvas_path):
        eprint(f"canvas 不存在：{canvas_path}")
        return 2
    try:
        data = load_canvas(canvas_path)
    except Exception as exc:
        eprint(f"canvas 读取失败（不会覆盖原文件）：{exc}")
        return 2

    if args.text_file:
        try:
            with open(args.text_file, "r", encoding="utf-8-sig") as f:
                text = f.read()
        except Exception as exc:
            eprint(f"文本读取失败：{exc}")
            return 2
    else:
        text = args.text or ""
    bullets = [line.strip() for line in text.splitlines() if line.strip()]
    if not bullets:
        eprint("没有可追加的内容（--text 或 --text-file）")
        return 2

    date = args.date or today()
    title = args.title or "# 新增要求与约束"
    nodes = data.get("nodes", [])
    node = None
    if args.node_id:
        node = next((n for n in nodes if n.get("id") == args.node_id), None)
    if node is None:
        node = next(
            (n for n in nodes if n.get("type") == "text" and str(n.get("text", "")).strip().startswith(REQUIRED_HEADINGS)),
            None,
        )
    if node is not None and node.get("type") != "text":
        node = None

    backup = backup_canvas(canvas_path)

    if node is None:
        width = 440
        min_x = min((float(n.get("x", 0)) for n in nodes if isinstance(n.get("x"), (int, float))), default=0)
        max_y = max(
            (float(n.get("y", 0)) + float(n.get("height", 0)) for n in nodes if isinstance(n.get("y"), (int, float))),
            default=0,
        )
        new_text, added = _append_section("", date, bullets, title)
        x = min_x - 500 if min_x >= 500 else 0
        y = 0 if min_x >= 500 else max_y + 90
        want_id = args.node_id or "requirements"
        existing_ids = {n.get("id") for n in nodes}
        new_id = want_id
        k = 2
        while new_id in existing_ids:
            new_id = f"{want_id}_{k}"
            k += 1
        node = {
            "id": new_id,
            "type": "text",
            "text": new_text,
            "x": x,
            "y": y,
            "width": width,
            "height": estimate_height(new_text, width),
            "color": "2",
        }
        nodes.insert(0, node)
        data["nodes"] = nodes
    else:
        old_text = str(node.get("text", ""))
        new_text, added = _append_section(old_text, date, bullets, title)
        if not added:
            print("✅ 内容已存在，未重复追加。")
            print(f"   canvas：{canvas_path}")
            return 0
        node["text"] = new_text
        node["height"] = max(84, estimate_height(new_text, int(node.get("width") or 440)))

    # 连线：新增要求 -> 受影响节点
    if args.link_to:
        targets = [x.strip() for x in re.split(r"[,，;\s]+", args.link_to) if x.strip()]
        ids = {n.get("id") for n in nodes}
        existing_pairs = {(e.get("fromNode"), e.get("toNode")) for e in data.get("edges", []) if isinstance(e, dict)}
        for t in targets:
            if t not in ids:
                eprint(f"⚠️ 目标节点不存在，跳过连线：{t}")
                continue
            if (node["id"], t) in existing_pairs:
                continue
            base_eid = f"e_{node['id']}_{t}"
            eid = base_eid
            existing_ids = {e.get("id") for e in data.get("edges", []) if isinstance(e, dict)}
            k = 2
            while eid in existing_ids:
                eid = f"{base_eid}_{k}"
                k += 1
            data.setdefault("edges", []).append(
                {"id": eid, "fromNode": node["id"], "toNode": t, "label": "约束/要求"}
            )

    errors, warnings = validate_canvas(data, base_dir=os.path.dirname(canvas_path))
    if errors:
        eprint("追加后校验失败，已保留原文件与备份：")
        for e in errors:
            eprint(f"  - {e}")
        eprint(f"备份：{backup}")
        return 2
    for w in warnings:
        eprint(f"⚠️ {w}")

    atomic_write_json(canvas_path, data)
    if args.json:
        print(
            json.dumps(
                {"ok": True, "canvas": canvas_path, "node": node["id"], "added": added, "backup": backup},
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        print(f"✅ 已追加 {len(added)} 条要求 -> {node['id']}")
        print(f"   canvas：{canvas_path}")
        print(f"   备份：{backup}")
    return 0


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Obsidian canvas 创建/校验/增量更新工具")
    sub = p.add_subparsers(dest="command", required=True)

    sp = sub.add_parser("inspect", help="巡检 canvas")
    sp.add_argument("canvas")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_inspect)

    sp = sub.add_parser("validate", help="校验 canvas 结构")
    sp.add_argument("canvas")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_validate)

    sp = sub.add_parser("create", help="按 spec 生成 canvas")
    sp.add_argument("--spec", required=True)
    sp.add_argument("--output")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_create)

    sp = sub.add_parser("append", help="追加新增要求/约束节点")
    sp.add_argument("--canvas", required=True)
    sp.add_argument("--text")
    sp.add_argument("--text-file")
    sp.add_argument("--date")
    sp.add_argument("--title")
    sp.add_argument("--node-id", default="requirements")
    sp.add_argument("--link-to", help="受影响节点 id，逗号分隔")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_append)

    return p


def main(argv: Iterable[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
