# -*- coding: utf-8 -*-
"""用运行时步骤词表生成编辑器的离线 op schema。

编辑器侧有一份 **op → 标签表**（``模组编辑器/src/generated/op-labels.json``：
块 id / 分类 / 中文标签 / 参数名与种类 / 文档），运行时侧有
``mod_spec_v2.VALID_LOGIC_OPS``（策展清单 ∪ 引擎 ``_atomic_*``）。
两边各有一份 op 知识，长期必然漂移。本脚本把两边取并集，产出
``模组编辑器/src/generated/op-schema.json``：

* 每个 op 的编辑器元数据（块 id、分类、句型、参数名与种类、文档）；
* 每个 op 是否存在于运行时；
* ``stepOps`` —— 校验器允许写在规则步骤位置的 op；
* ``runtimeOnly`` —— 运行时支持但编辑器还没有块的 op（编辑器的能力缺口）；
* ``needsReview`` —— 运行时白名单以外的编辑器标签及其代码引用。

    python tools/extract_op_schema.py

旧 Blockly 画布的标签迁移工具保留在 Git 历史中的
``a3d43a46964d185fe1c6ecc895e993ec5d052d01:tools/extract_op_schema.py``。
"""

from __future__ import annotations

import argparse
import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
EDITOR_SRC = ROOT.parent / "模组编辑器" / "src"
LABELS_JSON = EDITOR_SRC / "generated" / "op-labels.json"
DEFAULT_OUT = EDITOR_SRC / "generated" / "op-schema.json"


def load_labels(path: pathlib.Path) -> dict:
    """读取 JSON 标签表。"""

    if not path.is_file():
        raise SystemExit(
            f"找不到 op 标签表：{path}\n"
            "它给 schema 里的每个 op 提供块 id / 分类 / 中文标签 / 参数名与种类；"
            "用 --labels 指定别的路径，或从编辑器仓库把它恢复回来。"
        )
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SystemExit(f"标签表不是有效的 JSON（第 {exc.lineno} 行，第 {exc.colno} 列）：{path}") from exc
    ops = payload.get("ops") if isinstance(payload, dict) else None
    if not isinstance(ops, dict):
        raise SystemExit(f"标签表格式不对（应该是 {{\"ops\": {{op: …}}}}）：{path}")
    return {str(name): dict(entry) for name, entry in ops.items() if isinstance(entry, dict)}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="生成 op schema（编辑器 ∩ 运行时）。")
    parser.add_argument("--labels", default=str(LABELS_JSON),
                        help="op → 标签表（JSON；默认读编辑器仓库的 generated/op-labels.json）")
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    args = parser.parse_args(argv)

    import sys

    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    import mod_spec_v2
    from gtn.rules import official_statuses

    runtime_ops = set(mod_spec_v2.VALID_LOGIC_OPS)
    curated_ops = set(getattr(mod_spec_v2, "_CORE_LOGIC_OPS", set()) or set())
    engine_ops = mod_spec_v2.ENGINE_ATOM_OPS

    blocks = load_labels(pathlib.Path(args.labels))
    for op, entry in blocks.items():
        entry["inRuntime"] = op in runtime_ops
        entry["curated"] = op in curated_ops
        entry["engineAtom"] = op in engine_ops

    runtime_only = sorted(runtime_ops - set(blocks))

    # 编辑器有块、但不在步骤白名单里的 op：可能是表达式算子（由求值器处理），
    # 也可能是真的陈旧块。到运行时源码里找一下引用，把两类分开。
    source_files = [
        ROOT / "mod_runtime_v2.py",
        ROOT / "mod_spec_v2.py",
        ROOT / "game_engine.py",
        ROOT / "game_engine_2v2.py",
    ]
    sources = [(path, path.read_text(encoding="utf-8", errors="replace"))
               for path in source_files if path.is_file()]
    needs_review = {}
    for op in sorted(set(blocks) - runtime_ops):
        hit = ""
        quoted = f"'{op}'"
        for path, text in sources:
            offset = text.find(quoted)
            if offset >= 0:
                line = text.count("\n", 0, offset) + 1
                hit = f"{path.name}:{line}"
                break
        needs_review[op] = hit or "no reference"

    payload = {
        "runtimeOps": len(runtime_ops),
        "stepOps": sorted(mod_spec_v2.VALID_STEP_OPS),
        "stepBodyFields": list(mod_spec_v2.STEP_BODY_FIELDS),
        "stepBodiesWhenList": list(mod_spec_v2.STEP_BODY_WHEN_LIST),
        "retiredStepBodyFields": mod_spec_v2.RETIRED_STEP_BODY_FIELDS,
        "forEachFields": sorted(mod_spec_v2.FOR_EACH_FIELDS),
        "forEachBindings": list(mod_spec_v2.FOR_EACH_BINDINGS),
        "blockOps": len(blocks),
        "ops": dict(sorted(blocks.items())),
        "runtimeOnly": runtime_only,
        "needsReview": needs_review,
        # Round 108 / 批次 DF：官方状态内置表（`official_statuses.py`）。
        # 编辑器离线时也要有一份与引擎同源的官方状态清单：状态下拉、校验提示、
        # "这条状态已经是内置的，不用再声明" 都靠它，别再去读包里的 registries.statuses。
        "officialStatuses": [
            {
                "id": item["id"],
                "alias": item["alias"],
                "name_zh": item["name_i18n"]["zh"],
                "name_en": item["name_i18n"]["en"],
                "desc_zh": item["desc_i18n"]["zh"],
                "desc_en": item["desc_i18n"]["en"],
                "color": item["color"],
                "icon": item["icon"],
                "stacking": item["stacking"],
                "visible": item["visible"],
                "package": item["package"],
                "tags": list(item.get("tags") or ()),
            }
            for item in official_statuses.OFFICIAL_STATUSES
        ],
    }
    out = pathlib.Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print("runtime ops:", len(runtime_ops))
    print("block ops:", len(blocks), "| 其中运行时认识的:", sum(1 for e in blocks.values() if e["inRuntime"]))
    print("runtimeOnly (编辑器还没有块):", len(runtime_only))
    referenced = [op for op, hit in needs_review.items() if hit != "no reference"]
    stale = [op for op, hit in needs_review.items() if hit == "no reference"]
    print("不在步骤白名单的块 op:", len(needs_review),
          f"（{len(referenced)} 个在运行时源码里能找到引用，{len(stale)} 个找不到）")
    print("  找不到引用的:", stale)
    print(f"written: {out} ({out.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
