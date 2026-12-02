# -*- coding: utf-8 -*-
"""Generate and check the current Mod Spec atom inventory."""

from __future__ import annotations

import argparse
from itertools import combinations
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import mod_spec_v2 as spec
from tools import mod_atom_report

DEFAULT_OUT = ROOT / "docs" / "原子全量清单.md"
MODS_DIR = ROOT / "mods"

# These retired names are still called directly by the engine or its tests.
_PRIVATE_ATOMS = frozenset({
    "add_tag", "add_tag_to_zone", "copy_card_instance", "create_copies_to_deck_top",
    "give_card_to_hand", "status_add_named",
})
_PRIVATE_RUNTIME_STEPS = frozenset({"deck_catalog_pick_resume"})


def retired_atoms() -> dict[str, str | None]:
    return spec.REMOVED_ATOMIC_OPS | spec.RENAMED_ATOMIC_OPS


def render(report: dict) -> str:
    usage = report["op_usage"]
    engine_ops = spec.ENGINE_ATOM_OPS
    runtime_ops = spec.RUNTIME_STEP_OPS
    retired = retired_atoms()
    lines = [
        "# 原子全量清单",
        "",
        "由 `python tools/atom_full_inventory.py` 生成。用量为含该步骤的资源数，包含官方模组和内置状态。",
        "",
        "## 步骤",
        "",
        "| 名称 | 类型 | 实现 | 用量 |",
        "|---|---|---|---:|",
    ]
    groups = (
        ("公开原子", spec.PUBLIC_ATOMS),
        ("内部处理器", spec.INTERNAL_HANDLERS),
        ("宏", spec.ATOMIC_OP_MACROS),
    )
    for label, names in groups:
        for name in sorted(names):
            if name in spec.ATOMIC_OP_MACROS:
                target = spec.ATOMIC_OP_MACROS[name]
                implementation = f"`{target}`"
            elif name in engine_ops:
                implementation = "引擎"
            else:
                implementation = "运行时"
            lines.append(f"| `{name}` | {label} | {implementation} | {usage.get(name, {}).get('cards', 0)} |")

    lines.extend(("", "## 其他契约词表", ""))
    for group, names in spec.logic_op_groups(include_empty=False).items():
        remaining = names - engine_ops - runtime_ops - spec.ATOMIC_OP_MACROS.keys()
        if remaining:
            lines.append(f"- {group}（{len(remaining)}）："
                         + "、".join(f"`{name}`" for name in sorted(remaining)))
    lines.append("- 模组补丁操作：" + "、".join(f"`{name}`" for name in sorted(spec.VALID_PATCH_OPS)))
    lines.extend(("", "## 退役名称", "", "| 名称 | 状态 | 替代写法 |", "|---|---|---|"))
    for name, replacement in sorted(retired.items()):
        if name in _PRIVATE_ATOMS:
            status = "仅内部调用"
        elif name in spec.RENAMED_ATOMIC_OPS:
            status = "已改名"
        else:
            status = "已移除"
        hint = (replacement or "（无等价写法）").replace("|", r"\|")
        lines.append(f"| `{name}` | {status} | {hint} |")
    return "\n".join(lines) + "\n"


def check(report: dict, text: str, out_path: Path) -> int:
    problems = [f"{item['package']}: {item['error']}" for item in report["errors"]]
    engine_ops = spec.ENGINE_ATOM_OPS
    runtime_ops = spec.RUNTIME_STEP_OPS
    retired = retired_atoms().keys()
    layers = (set(spec.PUBLIC_ATOMS), set(spec.INTERNAL_HANDLERS), set(spec.ATOMIC_OP_MACROS))
    for left, right in combinations(layers, 2):
        if overlap := left & right:
            problems.append(f"步骤分类重叠：{sorted(overlap)}")
    missing = (engine_ops | runtime_ops) - set.union(*layers)
    if missing:
        problems.append(f"未分类步骤：{sorted(missing)}")
    if engine_ops & retired != _PRIVATE_ATOMS or spec.INTERNAL_HANDLERS != _PRIVATE_ATOMS | _PRIVATE_RUNTIME_STEPS:
        problems.append("退役步骤的私有处理器与允许的名单不一致")
    if unexpected_public := spec.PUBLIC_ATOMS & retired:
        problems.append(f"公开原子包含退役名称：{sorted(unexpected_public)}")
    if retired_refs := report["op_usage"].keys() & (retired | spec.INTERNAL_HANDLERS):
        problems.append(f"卡数据引用了退役或内部步骤：{sorted(retired_refs)}")
    if unknown := report["op_usage"].keys() - spec.VALID_LOGIC_OPS - retired - spec.INTERNAL_HANDLERS:
        problems.append(f"卡数据引用了未登记的步骤：{sorted(unknown)}")
    if out_path.is_file() and out_path.read_text(encoding="utf-8") != text:
        problems.append(f"{out_path.name} 与当前清单不一致")
    for problem in problems:
        print(f"[check] {problem}", file=sys.stderr)
    return int(bool(problems))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="生成《原子全量清单》")
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--stdout", action="store_true")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    report = mod_atom_report.collect(MODS_DIR)
    text = render(report)
    out_path = Path(args.out)
    if args.stdout:
        print(text, end="")
    elif args.check:
        return check(report, text, out_path)
    else:
        out_path.write_text(text, encoding="utf-8", newline="\n")
        print(f"written: {out_path} ({out_path.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
