import copy
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set

from mod_spec_v2 import (
    AUTO_PLAY_CARD_ONLY_FIELDS,
    AUTO_PLAY_COST_PROPERTIES,
    AUTO_PLAY_MODES,
    AUTO_PLAY_SOURCE_ZONES,
    API_VERSION,
    CARD_POOL_FIELDS,
    CARD_QUERY_FILTERS,
    CARD_TYPES,
    CARD_ZONES,
    CONDITION_OPS,
    COPY_CARD_BASES,
    COPY_CARD_FIELDS,
    COPY_SCALE_PROPERTIES,
    CREATE_CARD_DUPLICATE_POLICIES,
    CREATE_CARD_FIELDS,
    CREATE_CARD_PROPERTIES,
    DAMAGE_CARD_ZONES,
    DAMAGE_PRE_EVENT,
    DAMAGE_PRE_EVENT_FIELDS,
    DAMAGE_PRE_STAGES,
    DAMAGE_TAKEN_EQUIPMENT_SCOPES,
    DAMAGE_TAKEN_STAGES,
    DAMAGE_TYPES,
    DRAW_LOG_AMOUNTS,
    EQUIPMENT_ATTACK_DAMAGE_EVENT,
    EQUIPMENT_CARD_EXILED_EVENT,
    EQUIPMENT_CARD_USED_EVENT,
    EQUIPMENT_COMBINE_COPIES,
    DAMAGE_TAKEN_EVENT,
    EQUIPMENT_DESTROY_FILTERS,
    EQUIPMENT_DESTROY_SCOPES,
    EQUIPMENT_DISPOSAL_PICKS,
    EQUIPMENT_DRAW_DAMAGE_FIELDS,
    EQUIPMENT_LIMIT_EVENTS,
    EQUIPMENT_OP_MODES,
    EQUIPMENT_OP_RETIRED_FIELDS,
    EQUIPMENT_STATUS_ARMOR_FIELDS,
    EQUIPMENT_TURN_START_CHOICE_EVENT,
    EQUIPMENT_TURN_START_EVENT,
    EQUIPMENT_TURN_START_TIMINGS,
    EVENT_LIMIT_MODES,
    EVENT_LIMIT_RESETS,
    EVENT_LIMIT_SCOPES,
    EVENT_HOOK_OPS,
    EXILE_REASONS,
    EXPRESSION_OPS,
    FIRST_DRAFT_OFFER,
    FORMAT_VERSION,
    FOR_EACH_BINDINGS,
    FOR_EACH_FIELDS,
    GAIN_PRE_EVENT,
    GAIN_PRE_EVENT_FIELDS,
    GAIN_PRE_RESOURCES,
    HAND_OVERFLOW,
    INPUT_VALUE_TYPES,
    MOVE_CARD_DESTINATION_FIELDS,
    MOVE_CARD_FIELDS,
    MOVE_CARD_ZONES,
    OPENING_EVENT_FIELDS,
    OPENING_EVENT_PHASES,
    OPENING_PAYMENT_BONUS_FIELDS,
    OPENING_PAYMENT_RESOURCES,
    PILE_POSITIONS,
    PILE_ZONES,
    PLAYER_VAR_RESETS,
    PROMPT_STEP_OPS,
    QUEUED_COPY_FIELDS,
    REQUEST_UI_ON_INVALID_VALUES,
    RESERVED_NAMESPACES,
    RESOURCE_AMOUNT_FIELDS,
    RESOURCE_TRANSFER_FIELDS,
    RESPONSE_AUTOMATIC,
    RESPONSE_REQUIRES_LETHAL,
    RETIRED_EQUIPMENT_TURN_START_EVENTS,
    SCHEDULE_EVENTS,
    SCHEDULE_MAX_OCCURRENCES,
    SELECTION_PRICE_RESOURCES,
    SNAPSHOT_ACTIONS,
    STATUS_ACTIONS,
    STATUS_MERGE_STACKS,
    STATUS_OP_RETIRED_FIELDS,
    STEP_BODY_FIELDS,
    STEP_BODY_WHEN_LIST,
    SYNCHRONOUS_OPENING_PHASES,
    TAG_OP_ACTIONS,
    TAG_OP_RETIRED_FIELDS,
    TAG_TURN_START_AUTO_PLAY,
    TEXT_INPUT_HARD_MAX_LENGTH,
    TEXT_INPUT_MODERATIONS,
    TEXT_INPUT_NORMALIZES,
    TURN_START_CHOICE_CONTROLS,
    TURN_START_HAND_PICKER,
    VALID_CAPABILITIES,
    VALID_EVENT_HOOKS,
    VALID_PATCH_OPS,
    VALID_REGISTRY_KEYS,
    TURN_CONTROL_MODES,
    TURN_EXCLUSION_FIELDS,
    TURN_EXCLUSION_SELECTORS,
    VALID_STEP_OPS,
    VALUE_STEP_FIELDS,
    VALUE_STEP_MODES,
    VALID_UI_CONTROL_TYPES,
    VALID_UI_COMPONENT_TYPES,
    WHILE_EQUIPPED_FIELDS,
    damage_pipeline_warnings,
    inline_card_references,
    is_namespace,
    is_namespaced_id,
    normalize_resource_id,
    retired_step_body_fields,
    retired_step_message,
    sha256_json,
    split_resource_id,
    tag_op_scope,
)
from gtn.content.mod_i18n import locale_validation_warnings, normalize_locales, placeholder_mismatches
from gtn.rules import official_statuses
from gtn.rules.damage_types import DAMAGE_TYPE_MAGIC, DAMAGE_TYPE_PHYSICAL


MAX_CARDS = 300
MAX_STATUSES = 200
MAX_OPENING_EVENTS = 100
MAX_UI_COMPONENTS = 100
MAX_TAGS = 300
MAX_LOGIC_DEPTH = 20
MAX_EVENT_STEPS = 200

REGISTRY_LIMITS = {
    "cards": MAX_CARDS,
    "tags": MAX_TAGS,
    "statuses": MAX_STATUSES,
    "opening_events": MAX_OPENING_EVENTS,
    "ui_components": MAX_UI_COMPONENTS,
}

RESOURCE_REGISTRY_KEYS = ("cards", "tags", "statuses", "opening_events", "ui_components")


@dataclass
class ValidationResult:
    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    normalized: Dict[str, Any] = field(default_factory=dict)
    content_hash: str = ""
    format_version: Optional[int] = FORMAT_VERSION

    @property
    def ok(self) -> bool:
        return not self.errors


def validate_mod_v2(data: Any, source: str = "", *, allow_reserved_namespaces: bool = False) -> ValidationResult:
    if not isinstance(data, dict):
        return ValidationResult(errors=["v2 模组根节点必须是对象"])
    return validate_owned_mod_v2(
        copy.deepcopy(data), allow_reserved_namespaces=allow_reserved_namespaces,
    )


def validate_owned_mod_v2(
    normalized: Dict[str, Any], *, allow_reserved_namespaces: bool = False,
) -> ValidationResult:
    """Normalize a privately owned mod document in place during validation."""
    errors: List[str] = []
    warnings: List[str] = []
    if normalized.get("format_version") != FORMAT_VERSION:
        errors.append(f"format_version 必须为 {FORMAT_VERSION}")
        normalized["format_version"] = FORMAT_VERSION

    if _has_scripts_field(normalized):
        errors.append("GTN Mod Spec v2 不允许 scripts 字段；社区模组只能使用声明式 DSL 和受控 UI schema")

    manifest = _validate_manifest(
        normalized.get("manifest"),
        errors,
        warnings,
        allow_reserved_namespaces=allow_reserved_namespaces,
    )
    normalized["manifest"] = manifest
    mod_id = manifest.get("id", "")
    resource_namespace = manifest.get("resource_namespace", mod_id)

    registries = _validate_registries(
        normalized.get("registries"),
        resource_namespace,
        errors,
        warnings,
        allow_reserved_namespaces,
    )
    normalized["registries"] = registries

    normalized["patches"] = _validate_patches(normalized.get("patches"), mod_id, errors, warnings)
    normalized["compatibility"] = _validate_compatibility(normalized.get("compatibility"), mod_id, errors, warnings)
    normalized["event_hooks"] = _validate_event_hooks(normalized.get("event_hooks"), errors, warnings)
    normalized["locales"] = normalize_locales(normalized.get("locales"))
    for key in ("registries", "patches", "compatibility", "event_hooks", "locales"):
        _validate_card_queries(normalized[key], key, errors)
    warnings.extend(locale_validation_warnings(normalized))
    warnings.extend(placeholder_mismatches(normalized))
    # Round 28（方案 A）：伤害族"参数写错管线"的友好提示。**只提示**，
    # 不报错、不改数据：deal_damage 里的 damage_type/damage_tag、
    # direct_damage 里的 force_crit/is_precision 等写出来会被伤害管线
    # 忽略，过去只能靠人肉对源码，现在由词汇表统一给出。
    warnings.extend(damage_pipeline_warnings(normalized))

    # Round 108 / 批次 DF：状态 id 的发布期提示（官方 17 条状态已内置，见 official_statuses.py）。
    # 只提示、不拦投稿：命名空间写在官方那几个包里的状态 id，如果内置表里没有，
    # 基本就是拼错——运行时会当自定义状态处理、**静默无效**（历史"幽灵钩子"的同一类毛病）。
    warnings.extend(status_reference_warnings(normalized, registries))

    for key in list(normalized.keys()):
        if key not in {
            "format_version",
            "manifest",
            "registries",
            "patches",
            "compatibility",
            "event_hooks",
            "workspace_json",
            "editor",
            "metadata",
            "locales",
        }:
            warnings.append(f"未知顶层字段 {key} 已保留但不会在第一阶段执行")

    content_hash = sha256_json(normalized) if isinstance(normalized, dict) else ""
    return ValidationResult(
        errors=errors,
        warnings=warnings,
        normalized=normalized,
        content_hash=content_hash,
        format_version=FORMAT_VERSION,
    )


def _validate_manifest(value: Any, errors: List[str], warnings: List[str], *, allow_reserved_namespaces: bool) -> Dict[str, Any]:
    if not isinstance(value, dict):
        errors.append("v2 模组必须包含 manifest 对象")
        value = {}
    manifest = copy.deepcopy(value)

    mod_id = str(manifest.get("id") or "").strip()
    if not mod_id:
        errors.append("manifest.id 必须存在")
    elif not is_namespace(mod_id):
        errors.append("manifest.id 只能包含小写字母、数字、下划线")
    elif mod_id in RESERVED_NAMESPACES and not allow_reserved_namespaces:
        errors.append(f"社区 v2 模组不能使用保留命名空间 {mod_id}")
    manifest["id"] = mod_id

    resource_namespace_declared = "resource_namespace" in manifest
    resource_namespace = str(manifest.get("resource_namespace") or mod_id).strip()
    if not is_namespace(resource_namespace):
        errors.append("manifest.resource_namespace 必须是合法模组命名空间")
        resource_namespace = mod_id
    elif resource_namespace != mod_id and not allow_reserved_namespaces:
        errors.append("社区模组的 manifest.resource_namespace 必须与 manifest.id 相同")
        resource_namespace = mod_id
    elif resource_namespace in RESERVED_NAMESPACES and not allow_reserved_namespaces:
        errors.append(f"社区 v2 模组不能使用保留资源命名空间 {resource_namespace}")
        resource_namespace = mod_id
    if resource_namespace_declared:
        manifest["resource_namespace"] = resource_namespace

    for key in ("name", "version"):
        if not isinstance(manifest.get(key), str) or not manifest.get(key).strip():
            errors.append(f"manifest.{key} 必须存在且必须是非空字符串")
        else:
            manifest[key] = manifest[key].strip()

    api_version = str(manifest.get("api_version") or "").strip()
    if not api_version:
        errors.append("manifest.api_version 必须存在")
    elif not api_version.startswith("2."):
        errors.append(f"manifest.api_version 必须兼容 2.x，当前为 {api_version}")
    manifest["api_version"] = api_version or API_VERSION

    category = str(manifest.get("category") or "official").strip().lower()
    if category not in {"official", "entertainment"}:
        warnings.append(f"未知 manifest.category: {category}，已按 official 处理")
        category = "official"
    manifest["category"] = category

    capabilities = manifest.get("capabilities", [])
    if capabilities is None:
        capabilities = []
    if not isinstance(capabilities, list):
        errors.append("manifest.capabilities 必须是数组")
        capabilities = []
    normalized_caps = []
    for cap in capabilities:
        if not isinstance(cap, str):
            errors.append("manifest.capabilities 中的能力必须是字符串")
            continue
        cap = cap.strip()
        if cap not in VALID_CAPABILITIES:
            errors.append(f"未知 capability: {cap}")
        else:
            normalized_caps.append(cap)
    manifest["capabilities"] = sorted(set(normalized_caps))

    for key in ("dependencies", "optional_dependencies"):
        manifest[key] = _normalize_dependency_list(manifest.get(key, []), f"manifest.{key}", errors)
    manifest["conflicts"] = _normalize_conflicts(manifest.get("conflicts", []), errors)
    manifest["load_after"] = _normalize_mod_id_list(manifest.get("load_after", []), "manifest.load_after", errors)
    manifest["load_before"] = _normalize_mod_id_list(manifest.get("load_before", []), "manifest.load_before", errors)
    return manifest


def _normalize_dependency_list(value: Any, label: str, errors: List[str]) -> List[Dict[str, str]]:
    if value is None:
        return []
    if not isinstance(value, list):
        errors.append(f"{label} 必须是数组")
        return []
    out: List[Dict[str, str]] = []
    for i, item in enumerate(value):
        if isinstance(item, str):
            dep_id = item.strip()
            version = ""
        elif isinstance(item, dict):
            dep_id = str(item.get("id") or "").strip()
            version = str(item.get("version") or item.get("version_range") or "").strip()
        else:
            errors.append(f"{label}[{i}] 必须是字符串或对象")
            continue
        if not is_namespace(dep_id):
            errors.append(f"{label}[{i}].id 必须是合法模组命名空间")
            continue
        if version and not _valid_version_range(version):
            errors.append(f"{label}[{i}].version 只支持 >=x.y.z、<=x.y.z、==x.y.z 或 x.y.z")
        out.append({"id": dep_id, "version": version})
    return out


def _normalize_conflicts(value: Any, errors: List[str]) -> List[Dict[str, str]]:
    if value is None:
        return []
    if not isinstance(value, list):
        errors.append("manifest.conflicts 必须是数组")
        return []
    out: List[Dict[str, str]] = []
    for i, item in enumerate(value):
        if isinstance(item, str):
            mod_id, version, reason = item.strip(), "", ""
        elif isinstance(item, dict):
            mod_id = str(item.get("id") or "").strip()
            version = str(item.get("version") or item.get("version_range") or "").strip()
            reason = str(item.get("reason") or "").strip()
        else:
            errors.append(f"manifest.conflicts[{i}] 必须是字符串或对象")
            continue
        if not is_namespace(mod_id):
            errors.append(f"manifest.conflicts[{i}].id 必须是合法模组命名空间")
            continue
        if version and not _valid_version_range(version):
            errors.append(f"manifest.conflicts[{i}].version 只支持简单版本范围")
        out.append({"id": mod_id, "version": version, "reason": reason})
    return out


def _normalize_mod_id_list(value: Any, label: str, errors: List[str]) -> List[str]:
    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        errors.append(f"{label} 必须是字符串或数组")
        return []
    out = []
    for i, item in enumerate(value):
        mod_id = str(item or "").strip()
        if not is_namespace(mod_id):
            errors.append(f"{label}[{i}] 必须是合法模组命名空间")
        else:
            out.append(mod_id)
    return sorted(set(out))


def _valid_version_range(value: str) -> bool:
    import re
    return bool(re.fullmatch(r"(>=|<=|==)?\d+\.\d+\.\d+", value.strip()))


def _validate_registries(value: Any, resource_namespace: str, errors: List[str], warnings: List[str],
                         allow_reserved_namespaces: bool) -> Dict[str, List[Dict[str, Any]]]:
    if value is None:
        value = {}
    if not isinstance(value, dict):
        errors.append("registries 必须是对象")
        value = {}
    registries: Dict[str, List[Dict[str, Any]]] = {}
    seen_ids: Dict[str, str] = {}

    for key in VALID_REGISTRY_KEYS:
        items = value.get(key, [])
        if items is None:
            items = []
        if not isinstance(items, list):
            errors.append(f"registries.{key} 必须是数组")
            items = []
        limit = REGISTRY_LIMITS.get(key)
        if limit is not None and len(items) > limit:
            errors.append(f"registries.{key} 数量超过上限 {limit}")
        normalized_items = []
        for idx, item in enumerate(items):
            if not isinstance(item, dict):
                errors.append(f"registries.{key}[{idx}] 必须是对象")
                continue
            resource = copy.deepcopy(item)
            raw_id = resource.get("id")
            try:
                rid = normalize_resource_id(resource_namespace, raw_id)
            except ValueError as exc:
                errors.append(f"registries.{key}[{idx}].id 错误: {exc}")
                continue
            namespace, _ = split_resource_id(rid)
            if namespace in RESERVED_NAMESPACES and not allow_reserved_namespaces:
                errors.append(f"registries.{key}[{idx}] 不能定义保留命名空间资源 {rid}")
            if namespace != resource_namespace:
                errors.append(f"registries.{key}[{idx}] 只能定义本模组命名空间资源，当前为 {rid}")
            if rid in seen_ids:
                errors.append(f"资源 ID 重复: {rid} 同时出现在 {seen_ids[rid]} 和 registries.{key}[{idx}]")
            seen_ids[rid] = f"registries.{key}[{idx}]"
            resource["id"] = rid
            _validate_resource_shape(key, resource, f"registries.{key}[{idx}]", errors, warnings)
            normalized_items.append(resource)
        registries[key] = normalized_items

    for key in value.keys():
        if key not in VALID_REGISTRY_KEYS:
            warnings.append(f"未知 registry {key} 已忽略")
    return registries


def _ui_text_warnings(component: Dict[str, Any], label: str, warnings: Optional[List[str]]) -> List[str]:
    """Round 80 / 批次 BZ：``request_ui`` 窗口的**中文文案**检查（中文优先）。

    缺中文只记 **warning**：英文窗口不算写错，但按项目口径（卡面中文是第一语言）
    应该补上。检查面与 ``tools/mod_atom_report.ui_text_consistency`` 一致——
    标题 / 控件标签或文本 / 选项标签 / 按钮文案。
    """

    bucket = warnings if isinstance(warnings, list) else []
    if not isinstance(component, dict):
        return bucket
    if not (component.get("title_cn") or component.get("title")):
        bucket.append(f"{label} 的窗口没有中文标题（title_cn）")
    for index, control in enumerate(component.get("controls") or []):
        if not isinstance(control, dict):
            continue
        cid = str(control.get("id") or f"#{index}")
        ctype = str(control.get("type") or "text")
        has_cn = bool(control.get("label_cn") or control.get("text_cn")
                      or control.get("label") or control.get("text"))
        if not has_cn:
            bucket.append(f"{label}.controls[{index}]（{cid}/{ctype}）没有中文文案")
        for option_index, option in enumerate(control.get("options") or []):
            if isinstance(option, dict) and not (option.get("label_cn") or option.get("label")):
                bucket.append(f"{label}.controls[{index}].options[{option_index}] 没有中文标签")
    for index, button in enumerate(component.get("buttons") or []):
        if not isinstance(button, dict):
            continue
        if not (button.get("text_cn") or button.get("label_cn")
                or button.get("text") or button.get("label")):
            bucket.append(f"{label}.buttons[{index}]（{button.get('id')}）没有中文文案")
    return bucket


def _ui_control_param_checks(control: Dict[str, Any], label: str,
                             errors: List[str], warnings: List[str]) -> None:
    """Round 94 / 批次 CQ：新 UI 控件的**发布期**参数校验。

    以前发布期只看控件类型，``input.value_type`` / ``text_input.normalize`` /
    ``text_input.moderation`` / ``pattern`` 这些是**运行时**才炸
    （``mod_runtime_v2._sanitize_ui_control`` 显式 raise）——写错的包能正常导入，
    要等玩家真的打开那个窗口才报错。这里把同一套词表提前到导入/投稿时。

    口径与运行时一致：

    * 运行时**会拒绝**的（词表写错、正则编不过）→ 发布期 error；
    * 运行时**静默忽略/截断**的（``default_from`` 形状、``visible_if`` 不是对象、
      ``min_select > max_select``、越界长度）→ 发布期 warning，不拦投稿。
    """

    ctype = control.get("type")
    if ctype == "input":
        value_type = str(control.get("value_type") or "text").strip().lower()
        if value_type not in INPUT_VALUE_TYPES:
            errors.append(
                f"{label}.value_type 不在受控词表：{control.get('value_type')!r}"
                f"（只认 {' / '.join(INPUT_VALUE_TYPES)}）"
            )
    if ctype == "text_input":
        normalize = str(control.get("normalize") or "trim").strip().lower()
        if normalize not in TEXT_INPUT_NORMALIZES:
            errors.append(
                f"{label}.normalize 不在受控词表：{control.get('normalize')!r}"
                f"（只认 {' / '.join(TEXT_INPUT_NORMALIZES)}）"
            )
        moderation = str(control.get("moderation") or "mask").strip().lower()
        if moderation not in TEXT_INPUT_MODERATIONS:
            errors.append(
                f"{label}.moderation 不在受控词表：{control.get('moderation')!r}"
                f"（只认 {' / '.join(TEXT_INPUT_MODERATIONS)}）"
            )
        pattern = str(control.get("pattern") or "").strip()
        if pattern:
            try:
                re.compile(pattern)
            except re.error as exc:
                errors.append(f"{label}.pattern 不是合法正则：{exc}")
        max_length = control.get("max_length")
        if max_length is not None:
            if isinstance(max_length, bool) or not isinstance(max_length, (int, float)):
                warnings.append(f"{label}.max_length 不是数字（运行时按默认 64 处理）：{max_length!r}")
            elif max_length <= 0 or max_length > TEXT_INPUT_HARD_MAX_LENGTH:
                warnings.append(
                    f"{label}.max_length 超出 1..{TEXT_INPUT_HARD_MAX_LENGTH}"
                    f"（运行时按硬上限/默认值处理）：{max_length!r}"
                )
    default_from = control.get("default_from")
    if default_from not in (None, {}):
        known_keys = ("player_var", "card_var", "var")
        if not isinstance(default_from, dict) or not any(key in default_from for key in known_keys):
            warnings.append(
                f"{label}.default_from 认不出来（只认 {' / '.join(known_keys)}），"
                f"运行时会忽略并回落到 default：{default_from!r}"
            )
    for key in ("visible_if", "disabled_if"):
        rule = control.get(key)
        if rule is not None and not isinstance(rule, dict):
            warnings.append(f"{label}.{key} 必须是对象（条件算子或兄弟控件规则），当前会被忽略：{rule!r}")
    min_select = control.get("min_select")
    max_select = control.get("max_select")
    if isinstance(min_select, (int, float)) and isinstance(max_select, (int, float)):
        if min_select > max_select:
            warnings.append(
                f"{label}.min_select({min_select}) 大于 max_select({max_select})，"
                "运行时会把上限抬到下限"
            )


def _request_ui_param_checks(step: Dict[str, Any], label: str,
                             errors: List[str], warnings: List[str]) -> None:
    """Round 94 / 批次 CQ：``request_ui`` **步骤参数**的发布期校验。

    ``on_invalid`` 写错时运行时会显式报错（``_request_ui_on_invalid``），
    ``timeout_ms`` / ``on_cancel`` 是静默兜底（0 / 忽略），所以前者 error、后者 warning。
    """

    if "on_invalid" in step:
        on_invalid = str(step.get("on_invalid") or "close").strip().lower()
        if on_invalid not in REQUEST_UI_ON_INVALID_VALUES:
            errors.append(
                f"{label}.on_invalid 不在受控词表：{step.get('on_invalid')!r}"
                f"（只认 {' / '.join(REQUEST_UI_ON_INVALID_VALUES)}）"
            )
    timeout = step.get("timeout_ms")
    if timeout is not None:
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float, dict, list)):
            warnings.append(f"{label}.timeout_ms 不是数字也不是取值表达式（运行时按 0 = 不限时）：{timeout!r}")
        elif isinstance(timeout, (int, float)) and timeout < 0:
            warnings.append(f"{label}.timeout_ms 是负数（运行时按 0 = 不限时）：{timeout!r}")
    if "on_cancel" in step and not isinstance(step.get("on_cancel"), list):
        warnings.append(f"{label}.on_cancel 必须是数组（运行时忽略非数组）：{step.get('on_cancel')!r}")


def _ui_button_checks(component: Dict[str, Any], label: str, warnings: List[str]) -> None:
    """Round 96 / 批次 CS：窗口按钮的发布期检查（都是 warning——运行时是"丢弃/回落"）。

    ``_sanitize_ui_component`` 对按钮的处理是：只取**前 6 个**、没有 ``id`` 的直接丢、
    一个都不剩就补「确认 / 取消」。也就是说这些写法不会炸，只会让作者的按钮**悄悄消失**，
    所以发布期用 warning 提醒，不拦投稿（编辑器里已经能改按钮，见批次 CR）。
    """

    buttons = component.get("buttons")
    if buttons is None:
        return
    if not isinstance(buttons, list):
        warnings.append(f"{label}.buttons 必须是数组（运行时会补默认按钮）：{buttons!r}")
        return
    if len(buttons) > 6:
        warnings.append(f"{label}.buttons 有 {len(buttons)} 个，运行时只认前 6 个")
    for index, button in enumerate(buttons):
        if not isinstance(button, dict):
            warnings.append(f"{label}.buttons[{index}] 必须是对象（运行时丢弃）")
            continue
        if not str(button.get("id") or "").strip():
            warnings.append(f"{label}.buttons[{index}] 没有 id（运行时丢弃，不会被渲染）")
        if "role" in button and not isinstance(button.get("role"), str):
            warnings.append(f"{label}.buttons[{index}].role 必须是字符串（运行时按 confirm 处理）")


def _validate_resource_shape(registry: str, resource: Dict[str, Any], label: str,
                             errors: List[str], warnings: List[str]) -> None:
    if "legacy_id" in resource:
        errors.append(f"{label}.legacy_id 已移除，请使用完整资源 id")
    if "payment_bonus" in resource:
        path = f"{label}.payment_bonus"
        if registry == "opening_events":
            _validate_opening_payment_bonus(resource["payment_bonus"], path, errors)
        else:
            errors.append(f"{path} 只能用于开局事件")
    if TAG_TURN_START_AUTO_PLAY in resource:
        path = f"{label}.{TAG_TURN_START_AUTO_PLAY}"
        if registry != "tags":
            errors.append(f"{path} 只能用于标签")
        elif not isinstance(resource[TAG_TURN_START_AUTO_PLAY], bool):
            errors.append(f"{path} 必须是布尔值")
    if registry == "ui_components":
        comp_type = resource.get("type")
        if comp_type not in VALID_UI_COMPONENT_TYPES:
            errors.append(f"{label}.type 必须是受控 UI 类型")
        controls = resource.get("controls", [])
        if controls is not None and not isinstance(controls, list):
            errors.append(f"{label}.controls 必须是数组")
        if isinstance(controls, list):
            for i, ctrl in enumerate(controls):
                if not isinstance(ctrl, dict):
                    errors.append(f"{label}.controls[{i}] 必须是对象")
                    continue
                ctrl_type = ctrl.get("type")
                if ctrl_type not in VALID_UI_CONTROL_TYPES:
                    errors.append(f"{label}.controls[{i}].type 必须是受控 UI 控件类型")
                _ui_control_param_checks(ctrl, f"{label}.controls[{i}]", errors, warnings)
        _ui_button_checks(resource, label, warnings)
        _ui_text_warnings(resource, label, warnings)
    if registry in ("cards", "statuses", "opening_events"):
        events = resource.get("events", {})
        if events is not None and not isinstance(events, dict):
            errors.append(f"{label}.events 必须是对象")
        elif isinstance(events, dict):
            for event_name, event_def in events.items():
                event_path = f"{label}.events.{event_name}"
                if event_name == "on_void_exile":
                    errors.append(f"{event_path} 已移除，请使用 on_exile.require.exile_reason = void")
                    continue
                if registry == "cards" and event_name in RETIRED_EQUIPMENT_TURN_START_EVENTS:
                    errors.append(f"{event_path} 已移除，请使用 {EQUIPMENT_TURN_START_EVENT} 和 timing")
                    continue
                if not isinstance(event_def, dict):
                    errors.append(f"{event_path} 必须是对象，请把结算步骤写入 steps")
                    continue
                synchronous_opening = registry == "opening_events" and event_name in SYNCHRONOUS_OPENING_PHASES
                if registry == "opening_events":
                    if event_name not in OPENING_EVENT_PHASES:
                        errors.append(f"{event_path} 必须是 {' / '.join(OPENING_EVENT_PHASES)}")
                        continue
                    for field in sorted(event_def.keys() - set(OPENING_EVENT_FIELDS)):
                        errors.append(f"{event_path}.{field} 不是 {event_name} 参数")
                    if "condition" in event_def and not _is_condition(event_def["condition"]):
                        errors.append(f"{event_path}.condition 必须是布尔值或条件表达式")
                if "effects" in event_def:
                    errors.append(f"{event_path}.effects 已移除，请使用 steps")
                if event_name == EQUIPMENT_TURN_START_CHOICE_EVENT:
                    if registry == "cards":
                        _validate_turn_start_choice(event_def, event_path, errors)
                    else:
                        errors.append(f"{event_path} 只能用于卡牌")
                if registry != "cards" and event_name == EQUIPMENT_CARD_EXILED_EVENT:
                    errors.append(f"{event_path} 只能用于卡牌")
                if event_name == "on_hand_damage_pre":
                    errors.append(f"{event_path} 已移除，请使用 {DAMAGE_PRE_EVENT} 和 zone")
                if event_name in ("on_heal_pre", "gain_pre"):
                    errors.append(f"{event_path} 已移除，请使用 {GAIN_PRE_EVENT} 和 resource")
                if event_name == DAMAGE_PRE_EVENT:
                    _validate_damage_pre_event(event_def, registry, event_path, errors)
                if event_name == GAIN_PRE_EVENT:
                    _validate_gain_pre_event(event_def, registry, event_path, errors)
                synchronous_damage = False
                if registry == "cards" and event_name == DAMAGE_TAKEN_EVENT:
                    zone = event_def.get("zone", "equipment")
                    if zone not in DAMAGE_CARD_ZONES:
                        errors.append(f"{event_path}.zone 必须是 {' / '.join(DAMAGE_CARD_ZONES)}")
                    elif "stage" in event_def and event_def["stage"] not in DAMAGE_TAKEN_STAGES[zone]:
                        errors.append(f"{event_path}.stage 必须是 {' / '.join(DAMAGE_TAKEN_STAGES[zone])}")
                    if "scope" in event_def and (zone != "equipment" or event_def["scope"] not in DAMAGE_TAKEN_EQUIPMENT_SCOPES):
                        errors.append(f"{event_path}.scope 只用于装备，可选 {' / '.join(DAMAGE_TAKEN_EQUIPMENT_SCOPES)}")
                    synchronous_damage = zone == "hand" or event_def.get("stage") == "settled"
                elif event_name == DAMAGE_TAKEN_EVENT and {"zone", "stage", "scope"} & event_def.keys():
                    errors.append(f"{event_path}.zone、stage 和 scope 只用于卡牌")
                requirement = event_def.get("require")
                if isinstance(requirement, dict) and "exile_reason" in requirement:
                    path = f"{event_path}.require.exile_reason"
                    if registry != "cards" or event_name not in ("on_exile", EQUIPMENT_CARD_EXILED_EVENT):
                        errors.append(f"{path} 只能用于卡牌的 on_exile / {EQUIPMENT_CARD_EXILED_EVENT}")
                    else:
                        _validate_exile_reasons(requirement["exile_reason"], path, errors)
                for field in (RESPONSE_REQUIRES_LETHAL, RESPONSE_AUTOMATIC):
                    if field not in event_def:
                        continue
                    field_path = f"{event_path}.{field}"
                    if registry != "cards" or event_name != "on_response":
                        errors.append(f"{field_path} 只能用于卡牌的 on_response")
                    elif not isinstance(event_def[field], bool):
                        errors.append(f"{field_path} 必须是布尔值")
                if EQUIPMENT_COMBINE_COPIES in event_def:
                    field_path = f"{event_path}.{EQUIPMENT_COMBINE_COPIES}"
                    if registry != "cards" or event_name not in (EQUIPMENT_ATTACK_DAMAGE_EVENT, GAIN_PRE_EVENT):
                        errors.append(f"{field_path} 只能用于卡牌的 {EQUIPMENT_ATTACK_DAMAGE_EVENT} / {GAIN_PRE_EVENT}")
                    elif not isinstance(event_def[EQUIPMENT_COMBINE_COPIES], bool):
                        errors.append(f"{field_path} 必须是布尔值")
                if registry == "cards" and event_name == EQUIPMENT_TURN_START_EVENT:
                    timing = event_def.get("timing", "normal")
                    if timing not in EQUIPMENT_TURN_START_TIMINGS:
                        errors.append(f"{event_path}.timing 必须是 {' / '.join(EQUIPMENT_TURN_START_TIMINGS)}")
                    if "priority" in event_def and (timing == "normal" or type(event_def["priority"]) is not int):
                        errors.append(f"{event_path}.priority 必须是提前阶段的整数顺序")
                    if "defer_after_draw_choice" in event_def and (
                        timing != "normal" or type(event_def["defer_after_draw_choice"]) is not bool
                    ):
                        errors.append(f"{event_path}.defer_after_draw_choice 必须是常规阶段的布尔值")
                else:
                    for field in ("timing", "defer_after_draw_choice"):
                        if field in event_def:
                            errors.append(f"{event_path}.{field} 只能用于卡牌的 {EQUIPMENT_TURN_START_EVENT}")
                if registry == "cards" and event_name == EQUIPMENT_CARD_USED_EVENT:
                    if type(event_def.get("priority", 0)) is not int:
                        errors.append(f"{event_path}.priority 必须是整数")
                    if "filter" in event_def:
                        _validate_card_filter(event_def["filter"], f"{event_path}.filter", errors)
                if "once_per_target_turn" in event_def:
                    errors.append(f"{event_path}.once_per_target_turn 已移除，请使用 limit")
                if "limit" in event_def:
                    if registry == "cards" and event_name in EQUIPMENT_LIMIT_EVENTS:
                        _validate_event_limit(event_def["limit"], f"{event_path}.limit", errors)
                    else:
                        errors.append(f"{event_path}.limit 只能用于 {' / '.join(EQUIPMENT_LIMIT_EVENTS)}")
                steps = event_def.get("steps", [])
                total = _validate_steps(steps, f"{event_path}.steps", errors, warnings, depth=0,
                                        synchronous=(event_name in (DAMAGE_PRE_EVENT, GAIN_PRE_EVENT)
                                                     or synchronous_damage or synchronous_opening))
                if total > MAX_EVENT_STEPS:
                    errors.append(f"{event_path} 递归步骤总数超过上限 {MAX_EVENT_STEPS}")
                if "selection_price" in event_def:
                    if registry == "cards" and event_name == "on_play":
                        _validate_selection_price(event_def["selection_price"], steps, event_path, errors)
                    else:
                        errors.append(f"{event_path}.selection_price 只能用于卡牌的 on_play")
                if "draw_damage" in event_def:
                    if registry == "cards" and event_name == "on_equipment_projection":
                        _validate_equipment_draw_damage(event_def["draw_damage"], f"{event_path}.draw_damage", errors)
                    else:
                        errors.append(f"{event_path}.draw_damage 只能用于卡牌的 on_equipment_projection")
                if registry == "cards" and event_name == "on_equipment_projection":
                    if "outgoing_damage" in event_def:
                        _validate_outgoing_damage(event_def["outgoing_damage"], f"{event_path}.outgoing_damage", errors)
                    if "while_equipped" in event_def:
                        _validate_while_equipped(event_def["while_equipped"], f"{event_path}.while_equipped", errors)
    if registry == "cards":
        if FIRST_DRAFT_OFFER in resource and not isinstance(resource[FIRST_DRAFT_OFFER], bool):
            errors.append(f"{label}.{FIRST_DRAFT_OFFER} 必须是布尔值")
        if "effects" in resource:
            errors.append(f"{label}.effects 已移除，请在 events 中声明结算规则")
        if "engine_effect" in resource:
            errors.append(f"{label}.engine_effect 已移除，请在 events 中声明结算规则")
        for field in ("def_id", "runtime_id"):
            if field in resource:
                errors.append(f"{label}.{field} 已移除，请使用完整卡牌 id")
        if isinstance(events, dict) and "on_fatal_set_health_exile" in events:
            errors.append(f"{label}.events.on_fatal_set_health_exile 已移除，请用 on_fatal")
        if "play_requires" in resource:
            _validate_play_requirements(resource["play_requires"], f"{label}.play_requires", errors)
        if "play_choice_request" in resource:
            _validate_play_choice_request(resource["play_choice_request"], f"{label}.play_choice_request", errors, warnings)
        if "reset_variables" in resource:
            names = resource["reset_variables"]
            if not isinstance(names, list) or not all(isinstance(name, str) and name.strip() for name in names):
                errors.append(f"{label}.reset_variables 必须是非空变量名的数组")
        tags = resource.get("tags", [])
        if tags is not None:
            if not isinstance(tags, list):
                errors.append(f"{label}.tags 必须是数组")
            else:
                normalized_tags = []
                for i, tag in enumerate(tags):
                    if not isinstance(tag, str):
                        errors.append(f"{label}.tags[{i}] 必须是字符串")
                        continue
                    try:
                        normalized_tags.append(normalize_resource_id(_resource_namespace(resource.get("id")), tag))
                    except ValueError as exc:
                        errors.append(f"{label}.tags[{i}] 错误: {exc}")
                resource["tags"] = normalized_tags
    if registry == "statuses":
        stacking = resource.get("stacking", "stack")
        if stacking not in ("stack", "duration", "unique"):
            errors.append(f"{label}.stacking 必须是 stack、duration 或 unique")
        tags = resource.get("tags")
        if tags is not None:
            if not isinstance(tags, list):
                errors.append(f"{label}.tags 必须是数组")
            else:
                normalized_tags = []
                for i, tag in enumerate(tags):
                    if not isinstance(tag, str) or not tag.strip():
                        errors.append(f"{label}.tags[{i}] 必须是非空字符串")
                        continue
                    normalized_tags.append(tag.strip())
                resource["tags"] = normalized_tags


def _validate_while_equipped(value: Any, path: str, errors: list[str]) -> None:
    if not isinstance(value, dict):
        errors.append(f"{path} 必须是对象")
        return
    for field, setting in value.items():
        kind = WHILE_EQUIPPED_FIELDS.get(field)
        if kind is None:
            errors.append(f"{path}.{field} 不是装备持续效果参数")
        elif kind == "nonnegative_integer" and (type(setting) is not int or setting < 0):
            errors.append(f"{path}.{field} 必须是非负整数")
        elif kind == "status_armor":
            _validate_equipment_status_armor(setting, f"{path}.{field}", errors)
        elif kind == "card_filter":
            _validate_card_filter(setting, f"{path}.{field}", errors)


def _validate_damage_pre_event(event: dict, registry: str, path: str, errors: list[str]) -> None:
    fields = DAMAGE_PRE_EVENT_FIELDS.get(registry)
    if fields is None:
        errors.append(f"{path} 只能用于卡牌和状态")
        return
    if registry == "cards":
        zone = event.get("zone")
        if zone not in DAMAGE_CARD_ZONES:
            errors.append(f"{path}.zone 必须是 {' / '.join(DAMAGE_CARD_ZONES)}")
        if "stage" in event and (zone != "equipment" or event["stage"] not in DAMAGE_PRE_STAGES):
            errors.append(f"{path}.stage 只用于装备，可选 {' / '.join(DAMAGE_PRE_STAGES)}")
        if "group" in event and not is_namespaced_id(event["group"]):
            errors.append(f"{path}.group 必须使用完整资源 ID 的格式")
    for field in sorted(event.keys() - set(fields)):
        errors.append(f"{path}.{field} 不是 {DAMAGE_PRE_EVENT} 参数")
    _validate_event_order_and_condition(event, path, errors)


def _validate_gain_pre_event(event: dict, registry: str, path: str, errors: list[str]) -> None:
    fields = GAIN_PRE_EVENT_FIELDS.get(registry)
    if fields is None:
        errors.append(f"{path} 只能用于卡牌和状态")
        return
    for field in sorted(event.keys() - set(fields)):
        errors.append(f"{path}.{field} 不是 {GAIN_PRE_EVENT} 参数")
    if event.get("resource") not in GAIN_PRE_RESOURCES:
        errors.append(f"{path}.resource 必须是 {' / '.join(GAIN_PRE_RESOURCES)}")
    _validate_event_order_and_condition(event, path, errors)


def _validate_event_order_and_condition(event: dict, path: str, errors: list[str]) -> None:
    if type(event.get("priority", 0)) is not int:
        errors.append(f"{path}.priority 必须是整数")
    if "condition" in event and not _is_condition(event["condition"]):
        errors.append(f"{path}.condition 必须是布尔值或条件表达式")


def _is_condition(value: Any) -> bool:
    return isinstance(value, bool) or (
        isinstance(value, dict) and isinstance(value.get("op"), str) and value["op"] in CONDITION_OPS
    )


def _validate_opening_payment_bonus(value: Any, path: str, errors: list[str]) -> None:
    if not isinstance(value, dict):
        errors.append(f"{path} 必须是对象")
        return
    for field in sorted(value.keys() - set(OPENING_PAYMENT_BONUS_FIELDS)):
        errors.append(f"{path}.{field} 不是出牌奖励参数")
    if value.get("resource") not in OPENING_PAYMENT_RESOURCES:
        errors.append(f"{path}.resource 必须是 {' / '.join(OPENING_PAYMENT_RESOURCES)}")
    for field, default in (("amount", None), ("first", 1), ("every", 1)):
        number = value.get(field, default)
        if type(number) is not int or number < 1:
            errors.append(f"{path}.{field} 必须是正整数")
    if "condition" in value and not _is_condition(value["condition"]):
        errors.append(f"{path}.condition 必须是布尔值或条件表达式")
    if "log" in value and not isinstance(value["log"], str):
        errors.append(f"{path}.log 必须是字符串")


def _validate_equipment_status_armor(value: Any, path: str, errors: list[str]) -> None:
    if not isinstance(value, dict):
        errors.append(f"{path} 必须是对象")
        return
    for field in sorted(value.keys() - EQUIPMENT_STATUS_ARMOR_FIELDS):
        errors.append(f"{path}.{field} 不是按状态提供护甲的参数")
    if not is_namespaced_id(value.get("status")):
        errors.append(f"{path}.status 必须是完整状态 ID")
    for field, amount in (("present", value.get("present")), ("absent", value.get("absent", 0))):
        if type(amount) is not int or amount < 0:
            errors.append(f"{path}.{field} 必须是非负整数")


def _validate_equipment_draw_damage(value: Any, path: str, errors: list[str]) -> None:
    if not isinstance(value, dict):
        errors.append(f"{path} 必须是对象")
        return
    for field in sorted(value.keys() - EQUIPMENT_DRAW_DAMAGE_FIELDS):
        errors.append(f"{path}.{field} 不是抽牌伤害参数")
    amount = value.get("amount")
    if type(amount) is not int or amount <= 0:
        errors.append(f"{path}.amount 必须是正整数")
    if not is_namespaced_id(value.get("damage_tag")):
        errors.append(f"{path}.damage_tag 必须是完整伤害标签 ID")
    if "damage_type" in value and value["damage_type"] not in DAMAGE_TYPES:
        errors.append(f"{path}.damage_type 必须是 {' / '.join(DAMAGE_TYPES)}")
    if "source_text" in value and (not isinstance(value["source_text"], str) or not value["source_text"].strip()):
        errors.append(f"{path}.source_text 必须是非空文本")


def _validate_outgoing_damage(modifier: Any, path: str, errors: list[str]) -> None:
    if not isinstance(modifier, dict) or not modifier.keys() & {"percent", "flat"}:
        errors.append(f"{path} 必须是包含 percent 或 flat 的对象")
        return
    for field in sorted(modifier.keys() - {"percent", "flat", "damage_type", "damage_tag", "status_damage"}):
        errors.append(f"{path}.{field} 不是出伤加成参数")
    for field in ("percent", "flat"):
        if field in modifier and type(modifier[field]) is not int:
            errors.append(f"{path}.{field} 必须是整数")
    if "damage_type" in modifier and modifier["damage_type"] not in (DAMAGE_TYPE_PHYSICAL, DAMAGE_TYPE_MAGIC):
        errors.append(f"{path}.damage_type 必须是 physical 或 magic")
    if "damage_tag" in modifier and not is_namespaced_id(modifier["damage_tag"]):
        errors.append(f"{path}.damage_tag 必须是完整伤害标签 id")
    if "status_damage" in modifier and type(modifier["status_damage"]) is not bool:
        errors.append(f"{path}.status_damage 必须是布尔值")


def _validate_play_requirements(value: Any, label: str, errors: list[str]) -> None:
    if not isinstance(value, (dict, list)):
        errors.append(f"{label} 必须是对象或对象数组")
        return
    rows = value if isinstance(value, list) else [value]
    for index, rule in enumerate(rows):
        path = f"{label}[{index}]" if isinstance(value, list) else label
        if not isinstance(rule, dict):
            errors.append(f"{path} 必须是对象")
            continue
        filters = rule.get("filter")
        if "filter" in rule and not isinstance(filters, dict):
            errors.append(f"{path}.filter 必须是对象")
        if "group_by" in rule and (rule["group_by"] != "def_id" or not isinstance(filters, dict)):
            errors.append(f"{path}.group_by 使用 def_id 时必须设置 filter")
        if "target" in rule and (not isinstance(filters, dict) or "owner" in filters):
            errors.append(f"{path}.target 需要 filter，牌区所有者写在 target")
        minimum = rule.get("min", 1)
        if type(minimum) is not int or minimum < 1:
            errors.append(f"{path}.min 必须是正整数")


def _resource_namespace(resource_id: Any) -> str:
    if not isinstance(resource_id, str) or not is_namespaced_id(resource_id):
        return ""
    namespace, _ = split_resource_id(resource_id)
    return namespace


def _validate_selection_price(price: Any, steps: Any, path: str, errors: list[str]) -> None:
    path += ".selection_price"
    if not isinstance(price, dict) or not price or price.keys() - set(SELECTION_PRICE_RESOURCES):
        errors.append(f"{path} 必须指定 elixir 或 magic 表达式")
        return
    requests = [step for step in steps or () if isinstance(step, dict) and step.get("op") == "request"] if isinstance(steps, list) else []
    if len(requests) != 1 or any(
        requests[0].get(field) != value for field, value in {"type": "card", "target": "self", "zone": "hand"}.items()
    ) or requests[0].get("multi") or requests[0].get("choice_type") == "choose_cards_from_hand":
        errors.append(f"{path} 需要一次从自己手牌中选择一张牌的请求")
    for resource, expr in price.items():
        _validate_selection_cost_expr(expr, f"{path}.{resource}", errors)


def _validate_selection_cost_expr(expr: Any, path: str, errors: list[str], depth: int = 0) -> None:
    if type(expr) is int:
        return
    op = expr.get("op") if isinstance(expr, dict) else None
    if depth < MAX_LOGIC_DEPTH and op in ("add", "sub", "mul", "div", "max", "min"):
        operands = expr.get("values", [expr.get("a", 0), expr.get("b", 0)])
        if isinstance(operands, list) and operands:
            for index, operand in enumerate(operands):
                _validate_selection_cost_expr(operand, f"{path}[{index}]", errors, depth + 1)
            return
    if op == "card_property_sum" and "card" not in expr:
        return  # The common expression validator checks the properties and their floors.
    if op == "card_prop" and "card" not in expr:
        prop = expr.get("property")
        if isinstance(prop, str) and prop in CREATE_CARD_PROPERTIES | COPY_SCALE_PROPERTIES:
            return
    errors.append(f"{path} 只允许整数、算术和所选牌的数值属性")


def _validate_patches(value: Any, mod_id: str, errors: List[str], warnings: List[str],
                      *, path: str = "patches") -> List[Dict[str, Any]]:
    if value is None:
        return []
    if not isinstance(value, list):
        errors.append(f"{path} 必须是数组")
        return []
    normalized = []
    for i, patch in enumerate(value):
        label = f"{path}[{i}]"
        if not isinstance(patch, dict):
            errors.append(f"{label} 必须是对象")
            continue
        item = copy.deepcopy(patch)
        for key in ("target", "target_type", "op"):
            if not isinstance(item.get(key), str) or not item.get(key).strip():
                errors.append(f"{label}.{key} 必须是非空字符串")
        if isinstance(item.get("op"), str) and item["op"] not in VALID_PATCH_OPS:
            errors.append(f"{label}.op 不在 patch 白名单中: {item['op']}")
        if isinstance(item.get("target"), str):
            try:
                item["target"] = normalize_resource_id(mod_id, item["target"])
            except ValueError as exc:
                errors.append(f"{label}.target 错误: {exc}")
        if isinstance(item.get("value"), str) and item.get("op") in {"add_tag", "remove_tag"}:
            try:
                item["value"] = normalize_resource_id(mod_id, item["value"])
            except ValueError as exc:
                errors.append(f"{label}.value 错误: {exc}")
        if item.get("op") in ("append_event_steps", "prepend_event_steps"):
            if "value" in item:
                errors.append(f"{label}.value 已移除，请把补丁步骤写入 steps")
            if "event_name" in item:
                errors.append(f"{label}.event_name 已移除，请使用 event")
            event = item.get("event", "on_play")
            if not isinstance(event, str) or not event.strip():
                errors.append(f"{label}.event 必须是非空字符串")
            else:
                event = event.strip()
                if event in RETIRED_EQUIPMENT_TURN_START_EVENTS:
                    errors.append(f"{label}.event 的 {event} 已移除，请使用 {EQUIPMENT_TURN_START_EVENT}")
            opening_patch = str(item.get("target_type") or "").strip() in ("opening_event", "opening_events", "event")
            if opening_patch and event not in OPENING_EVENT_PHASES:
                errors.append(f"{label}.event 必须是 {' / '.join(OPENING_EVENT_PHASES)}")
            synchronous = event in (DAMAGE_PRE_EVENT, GAIN_PRE_EVENT) or (
                opening_patch and event in SYNCHRONOUS_OPENING_PHASES
            )
            steps = item.get("steps")
            if not isinstance(steps, list) or not steps:
                errors.append(f"{label}.steps 必须是非空步骤数组")
            elif _validate_steps(steps, f"{label}.steps", errors, warnings, depth=0,
                                 synchronous=synchronous) > MAX_EVENT_STEPS:
                errors.append(f"{label}.steps 递归步骤总数超过上限 {MAX_EVENT_STEPS}")
            if event in (DAMAGE_PRE_EVENT, GAIN_PRE_EVENT) and item.get("target_type") not in ("card", "cards", "status", "statuses"):
                errors.append(f"{label}.event 的 {event} 只能用于卡牌和状态")
            if event in ("on_heal_pre", "gain_pre"):
                errors.append(f"{label}.event 已移除，请使用 {GAIN_PRE_EVENT}")
        normalized.append(item)
    return normalized


def _validate_compatibility(value: Any, current_mod_id: str, errors: List[str], warnings: List[str]) -> List[Dict[str, Any]]:
    if value is None:
        return []
    if isinstance(value, dict):
        value = [value]
    if not isinstance(value, list):
        errors.append("compatibility 必须是对象或数组")
        return []
    normalized = []
    for i, item in enumerate(value):
        if not isinstance(item, dict):
            errors.append(f"compatibility[{i}] 必须是对象")
            continue
        row = copy.deepcopy(item)
        target_mod_id = str(row.get("if_mod_loaded") or "").strip()
        if not is_namespace(target_mod_id):
            errors.append(f"compatibility[{i}].if_mod_loaded 必须是合法模组命名空间")
        row["if_mod_loaded"] = target_mod_id
        row["patches"] = _validate_patches(
            row.get("patches", []), current_mod_id, errors, warnings, path=f"compatibility[{i}].patches",
        )
        normalized.append(row)
    return normalized


def _validate_event_hooks(value: Any, errors: List[str], warnings: List[str]) -> List[Dict[str, Any]]:
    if value is None:
        return []
    if not isinstance(value, list):
        errors.append("event_hooks 必须是数组")
        return []
    normalized = []
    for i, hook in enumerate(value):
        if not isinstance(hook, dict):
            errors.append(f"event_hooks[{i}] 必须是对象")
            continue
        row = copy.deepcopy(hook)
        hook_name = row.get("hook")
        if hook_name not in VALID_EVENT_HOOKS:
            errors.append(f"event_hooks[{i}].hook 不在白名单中: {hook_name}")
        filter_spec = row.get("filter")
        if isinstance(filter_spec, dict) and "exile_reason" in filter_spec:
            path = f"event_hooks[{i}].filter.exile_reason"
            if hook_name != "on_card_exiled":
                errors.append(f"{path} 只能用于 on_card_exiled")
            else:
                _validate_exile_reasons(filter_spec["exile_reason"], path, errors)
        if isinstance(filter_spec, dict) and "card_id" in filter_spec and not is_namespaced_id(filter_spec["card_id"]):
            errors.append(f"event_hooks[{i}].filter.card_id 必须是完整卡牌 ID")
        if isinstance(filter_spec, dict) and "card_var" in filter_spec:
            name = filter_spec["card_var"]
            if not isinstance(name, str) or not name.strip():
                errors.append(f"event_hooks[{i}].filter.card_var 必须是非空的牌内变量名")
        priority = row.get("priority", 0)
        if not isinstance(priority, int):
            errors.append(f"event_hooks[{i}].priority 必须是整数")
            row["priority"] = 0
        total = _validate_steps(row.get("steps", []), f"event_hooks[{i}].steps", errors, warnings, depth=0,
                                synchronous=hook_name == DAMAGE_PRE_EVENT)
        if total > MAX_EVENT_STEPS:
            errors.append(f"event_hooks[{i}].steps 递归步骤总数超过上限 {MAX_EVENT_STEPS}")
        normalized.append(row)
    return normalized


"""状态 id 的发布期提示（Round 108 / 批次 DF）。

官方 17 条状态已经从包里搬进引擎内置表（见 ``official_statuses.py``）：

* 包内再声明同 id 的状态没有意义（会被内置表盖住）→ 给一条"可以删掉"的提示；
* 官方那几个命名空间里写了内置表没有的状态 id → 基本是拼错。运行时把不认识的名字
  当**自定义状态**处理，拼错就静默无效（和"幽灵钩子"同一类毛病），所以这里至少提示。

只提示、不报错：社区包可以引用第三方命名空间的状态（不在我们的词表里），
这里只对"官方命名空间"下结论。
"""

OFFICIAL_STATUS_NAMESPACES = frozenset(
    str(item["id"]).split(":", 1)[0].lower() for item in official_statuses.OFFICIAL_STATUSES
)
_STATUS_STEP_KEYS = ("status", "statuses")
_STATUS_VALUE_SKIP = frozenset({"all", "buffs", "debuffs"})


def _status_words(data: Any) -> set:
    """本包认得的状态词：内置官方表 + 本包自己声明的 id / 别名 / 名字。"""

    payload = data if isinstance(data, dict) else {}
    words = set(official_statuses.status_words())
    for item in (payload.get("registries") or {}).get("statuses") or []:
        if not isinstance(item, dict):
            continue
        for key in ("id", "name", "name_cn", "name_en"):
            value = item.get(key)
            if isinstance(value, str) and value.strip():
                words.add(value.strip().lower())
        for alias in item.get("aliases") or []:
            if isinstance(alias, str) and alias.strip():
                words.add(alias.strip().lower())
    return words


def _iter_status_references(node: Any, path: str = ""):
    """产出 ``(状态名, 位置)``：步骤里 ``status`` / ``statuses`` 两个键的字符串值。"""

    if isinstance(node, dict):
        for key in _STATUS_STEP_KEYS:
            value = node.get(key)
            if isinstance(value, str):
                yield value.strip(), f"{path}.{key}"
            elif isinstance(value, list):
                for index, item in enumerate(value):
                    if isinstance(item, str):
                        yield item.strip(), f"{path}.{key}[{index}]"
                    elif isinstance(item, dict):
                        inner = item.get("id") or item.get("status")
                        if isinstance(inner, str):
                            yield inner.strip(), f"{path}.{key}[{index}]"
        for key, value in node.items():
            if isinstance(value, (dict, list)):
                yield from _iter_status_references(value, f"{path}.{key}")
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from _iter_status_references(value, f"{path}[{index}]")


def status_reference_warnings(data: Any, registries: Any = None) -> List[str]:
    """官方命名空间里的未知状态 id / 重复声明内置状态 → 提示列表。"""

    payload = data if isinstance(data, dict) else {}
    if isinstance(registries, dict):
        payload = dict(payload)
        payload["registries"] = registries
    known = _status_words(payload)
    out: List[str] = []
    seen = set()
    for value, label in _iter_status_references(payload):
        text = str(value or "").strip()
        if not text or text.lower() in _STATUS_VALUE_SKIP or text.lower() in known:
            continue
        if ":" not in text:
            continue
        namespace = text.split(":", 1)[0].strip().lower()
        if namespace not in OFFICIAL_STATUS_NAMESPACES or text in seen:
            continue
        seen.add(text)
        out.append(
            f"{label} 用了官方命名空间里的未知状态 id {text}（内置状态见 /api/mod-studio/schema "
            f"的 officialStatuses）；写错时运行时会当自定义状态、静默无效"
        )
    for index, item in enumerate((payload.get("registries") or {}).get("statuses") or []):
        if not isinstance(item, dict):
            continue
        status_id = str(item.get("id") or "").strip()
        if not status_id:
            continue
        builtin = official_statuses.get_status(status_id)
        if builtin and str(builtin["id"]) == status_id:
            out.append(
                f"registries.statuses[{index}] 声明的是官方内置状态 {status_id}："
                f"引擎与客户端自带定义，包内这份会被忽略，可以删掉"
            )
            continue
        short = status_id.split(":")[-1].strip().lower()
        builtin = official_statuses.get_status(short) if short else None
        if builtin and str(builtin["id"]) != status_id:
            out.append(
                f"registries.statuses[{index}] 的短名 {short} 与官方内置状态 {builtin['id']} 同名："
                f"客户端按短名找状态时会先命中内置那条，建议换一个短名（完整 id 使用不受影响）"
            )
    return out


def _validate_play_choice_request(value: Any, label: str, errors: List[str], warnings: List[str]) -> None:
    if not isinstance(value, dict):
        errors.append(f"{label} 必须是对象")
        return
    key = value.get("choice_key")
    if not isinstance(key, str) or not key.strip():
        errors.append(f"{label}.choice_key 必须是非空字符串")
    for field in ("params", "options"):
        if field in value:
            errors.append(f"{label}.{field} 已移除，请把确认参数写入 request")
    request = value.get("request")
    if not isinstance(request, dict) or request.get("op") != "request" or request.get("type") != "confirm":
        errors.append(f"{label}.request 必须是 op 为 request、type 为 confirm 的步骤")
        return
    _validate_step(request, f"{label}.request", errors, warnings, depth=1)


def _validate_equipment_op(step: dict, label: str, errors: list[str]) -> None:
    mode = step.get("mode")
    if mode not in EQUIPMENT_OP_MODES:
        errors.append(f"{label}.mode 必须是 {' / '.join(EQUIPMENT_OP_MODES)}")
    for field in sorted(step.keys() & EQUIPMENT_OP_RETIRED_FIELDS.keys()):
        errors.append(f"{label}.{field} 已移除，请使用 {EQUIPMENT_OP_RETIRED_FIELDS[field]}")
    if mode in ("destroy", "exile"):
        if step.get("pick", "choice") not in EQUIPMENT_DISPOSAL_PICKS:
            errors.append(f"{label}.pick 必须是 {' / '.join(EQUIPMENT_DISPOSAL_PICKS)}")
        if "card" in step:
            errors.append(f"{label}.card 已移除，请使用 equipment")
    elif "pick" in step:
        errors.append(f"{label}.pick 只用于 destroy 或 exile")
    if mode == "destroy":
        if step.get("scope", "target") not in EQUIPMENT_DESTROY_SCOPES:
            errors.append(f"{label}.scope 必须是 {' / '.join(EQUIPMENT_DESTROY_SCOPES)}")
        if step.get("filter", "all") not in EQUIPMENT_DESTROY_FILTERS:
            errors.append(f"{label}.filter 必须是 {' / '.join(EQUIPMENT_DESTROY_FILTERS)}")


def _validate_steps(value: Any, label: str, errors: List[str], warnings: Optional[List[str]] = None,
                    *, depth: int, synchronous: bool = False) -> int:
    if value is None:
        return 0
    if not isinstance(value, list):
        errors.append(f"{label} 必须是数组")
        return 0
    if len(value) > MAX_EVENT_STEPS:
        errors.append(f"{label} 步骤数量超过上限 {MAX_EVENT_STEPS}")
    count = 0
    for i, step in enumerate(value):
        count += _validate_step(step, f"{label}[{i}]", errors, warnings, depth=depth + 1, synchronous=synchronous)
    return count


def _validate_step(step: Any, label: str, errors: List[str], warnings: Optional[List[str]] = None,
                   *, depth: int, synchronous: bool = False) -> int:
    if depth > MAX_LOGIC_DEPTH:
        errors.append(f"{label} 嵌套深度超过上限 {MAX_LOGIC_DEPTH}")
        return 1
    if not isinstance(step, dict):
        errors.append(f"{label} 必须是对象")
        return 1
    if "params" in step:
        errors.append(f"{label}.params 已移除，请把参数直接写在步骤对象内")
    for field, replacement in retired_step_body_fields(step):
        errors.append(f"{label}.{field} 已移除，请把子步骤写入 {replacement}")
    op = step.get("op")
    if not isinstance(op, str) or not op:
        errors.append(f"{label}.op 必须是步骤名")
        return 1
    if op not in VALID_STEP_OPS:
        if retired := retired_step_message(op):
            errors.append(f"{label}.op {retired}")
        elif op in EXPRESSION_OPS:
            errors.append(f"{label}.op 是取值表达式算子，不能当步骤写: {op}（写在数值/文本参数位）")
        elif op in CONDITION_OPS:
            errors.append(f"{label}.op 是条件算子，不能当步骤写: {op}（写在 condition/run_if/unless 位置）")
        elif op in EVENT_HOOK_OPS:
            errors.append(f"{label}.op 是事件名，不能当步骤写: {op}")
        else:
            errors.append(f"{label}.op 不在 DSL 白名单中: {op}")
    count = 1
    if synchronous and op in PROMPT_STEP_OPS:
        errors.append(f"{label}.op 当前事件必须同步结算，不能请求选择")
    # Round 80 / 批次 BZ：``request_ui`` 的内联窗口文案检查（中文优先，见用户规则）。
    # 只是**警告**：英文窗口不算写错，但按项目口径应该补中文。
    if op == "request_ui" and isinstance(step.get("component"), dict):
        _ui_text_warnings(step["component"], f"{label}.component", warnings)
    # Round 94 / 批次 CQ：``request_ui`` 步骤参数（on_invalid / timeout_ms / on_cancel）
    # 的发布期校验——以前是运行时才炸 / 静默兜底。
    if op == "request_ui":
        _request_ui_param_checks(step, label, errors, warnings if isinstance(warnings, list) else [])
    if op == "create_card":
        _validate_create_card(step, label, errors)
    if op == "copy_card":
        fields = COPY_CARD_FIELDS | {"op", "log", "condition", "run_if", "unless"}
        _validate_copy_card(step, label, errors, fields=fields)
    if op == "auto_play":
        _validate_auto_play(step, label, errors)
    if op in ("deal_damage", "direct_damage") and "record_result" in step and not _is_condition(step["record_result"]):
        errors.append(f"{label}.record_result 必须是布尔值或条件表达式")
    if op == "direct_damage":
        if "reason" in step and not is_namespaced_id(step["reason"]):
            errors.append(f"{label}.reason 必须使用完整资源 ID 的格式")
    if op == "schedule":
        _validate_schedule(step, label, errors)
    if op == "for_each":
        _validate_for_each(step, label, errors)
    if op == "on_event":
        if step.get("trigger") in ("equipment_trigger", "on_equipment_trigger"):
            errors.append(f"{label}.trigger 已移除，请在 events.on_equipment_trigger.steps 中声明触发效果")
        if "exclude_card_ids" in step:
            ids = step["exclude_card_ids"]
            if not isinstance(ids, list) or not all(is_namespaced_id(item) for item in ids):
                errors.append(f"{label}.exclude_card_ids 必须是完整卡牌 ID 的数组")
    if op in VALUE_STEP_FIELDS:
        _validate_value_step(op, step, label, errors)
    if op == "turn_control":
        mode = step.get("mode", "end")
        if mode not in TURN_CONTROL_MODES:
            errors.append(f"{label}.mode 必须是 {' / '.join(TURN_CONTROL_MODES)}")
        elif mode == "exclude_targets":
            _validate_turn_exclusions(step, label, errors)
    if op == "status_op":
        if step.get("action", "add") not in STATUS_ACTIONS:
            errors.append(f"{label}.action 必须是 {' / '.join(STATUS_ACTIONS)}")
        if STATUS_MERGE_STACKS in step and not isinstance(step[STATUS_MERGE_STACKS], bool):
            errors.append(f"{label}.{STATUS_MERGE_STACKS} 必须是布尔值")
        for field in sorted(step.keys() & STATUS_OP_RETIRED_FIELDS):
            replacement = "action" if field == "mode" else "amount"
            errors.append(f"{label}.{field} 已移除，请使用 {replacement}")
    if op == "tag_op":
        actions = TAG_OP_ACTIONS[tag_op_scope(step)]
        if step.get("action", "add") not in actions:
            errors.append(f"{label}.action 必须是 {' / '.join(actions)}")
        for field in sorted(step.keys() & TAG_OP_RETIRED_FIELDS.keys()):
            errors.append(f"{label}.{field} 已移除，请使用 {TAG_OP_RETIRED_FIELDS[field]}")
    if op == "equipment_op":
        _validate_equipment_op(step, label, errors)
    if op == "move_card":
        _validate_move_card(step, label, errors)
    if op == "request" and step.get("type") == "discount_copy":
        errors.append(f"{label}.type 已移除，请用 request 选牌后复制该实例")
    for key in (*STEP_BODY_FIELDS, *STEP_BODY_WHEN_LIST):
        child = step.get(key)
        if isinstance(child, list):
            count += _validate_steps(child, f"{label}.{key}", errors, warnings, depth=depth,
                                     synchronous=synchronous and op != "schedule")
        elif child is not None and key in STEP_BODY_FIELDS:
            errors.append(f"{label}.{key} 必须是数组")
    return count


def _validate_for_each(step: dict, label: str, errors: list[str]) -> None:
    for field in sorted(step.keys() - FOR_EACH_FIELDS):
        errors.append(f"{label}.{field} 不是 for_each 参数，请用 source、as、bind 和 body 声明循环")
    binding = step.get("bind", "var")
    if binding not in FOR_EACH_BINDINGS:
        errors.append(f"{label}.bind 必须是 {' / '.join(FOR_EACH_BINDINGS)}")
    if binding == "selected_card":
        if "source" in step:
            errors.append(f"{label}.source 请省略，selected_card 从当前选择结果取牌")
    elif step.get("source") is None or step.get("source") == "":
        errors.append(f"{label}.source 必须指定循环的集合")
    if "as" in step and (not isinstance(step["as"], str) or not step["as"].strip()):
        errors.append(f"{label}.as 必须是非空变量名")


def _validate_turn_exclusions(step: dict, label: str, errors: list[str]) -> None:
    for field in sorted(step.keys() - TURN_EXCLUSION_FIELDS):
        errors.append(f"{label}.{field} 不是回合目标限制参数")
    for field in TURN_EXCLUSION_SELECTORS:
        value = step.get(field)
        selectors = value if isinstance(value, list) else [value]
        if not selectors or not all(_player_selector(selector) for selector in selectors):
            errors.append(f"{label}.{field} 必须是玩家选择器或选择器数组")


def _player_selector(value: Any) -> bool:
    return bool(type(value) is int and value >= 0 or isinstance(value, str) and value.strip()
                or isinstance(value, dict) and value)


def _validate_value_step(op: str, step: dict, label: str, errors: list[str]) -> None:
    fields = VALUE_STEP_FIELDS[op]
    mode = step.get("mode", "gain")
    modes = VALUE_STEP_MODES.get(op)
    if op == "resource_op":
        modes = tuple(RESOURCE_AMOUNT_FIELDS)
        if mode == "transfer":
            fields = RESOURCE_TRANSFER_FIELDS
            _validate_resource_transfer(step, label, errors)
        else:
            value_field = RESOURCE_AMOUNT_FIELDS.get(mode) if isinstance(mode, str) else None
            if value_field:
                fields = fields | {value_field}
        if step.get("resource", None if mode == "transfer" else "e") not in ("e", "m"):
            errors.append(f"{label}.resource 必须是 e 或 m")
    if modes and "mode" in step and mode not in modes:
        errors.append(f"{label}.mode 必须是 {' / '.join(modes)}")
    for field in sorted(step.keys() - fields):
        errors.append(f"{label}.{field} 不是 {op} 参数")
    if op == "card_prop_change" and "tag" in step and (
        not isinstance(step["tag"], str) or not step["tag"].strip()
    ):
        errors.append(f"{label}.tag 必须是非空标签")
    if op == "player_var_change" and "reset" in step:
        if step["reset"] not in PLAYER_VAR_RESETS:
            errors.append(f"{label}.reset 必须是 {' / '.join(PLAYER_VAR_RESETS)}")
        if step.get("target") in ("global", "team"):
            errors.append(f"{label}.reset 只能用于玩家变量")
    if op == "snapshot":
        action = step.get("action", "save")
        if action not in SNAPSHOT_ACTIONS:
            errors.append(f"{label}.action 必须是 {' / '.join(SNAPSHOT_ACTIONS)}")
        elif action == "save" and step.get("mode", "card_props") != "card_props":
            errors.append(f"{label}.action 必须用 load 才能取回回合或对局快照")
    if op == "draw" and step.get("log_amount", "drawn") not in DRAW_LOG_AMOUNTS:
        errors.append(f"{label}.log_amount 必须是 {' / '.join(DRAW_LOG_AMOUNTS)}")


def _validate_resource_transfer(step: dict, label: str, errors: list[str]) -> None:
    for field in ("source", "target"):
        value = step.get(field)
        if not _player_selector(value):
            errors.append(f"{label}.{field} 必须是玩家选择器")
    for field, value in (("amount", step.get("amount")), ("receive", step.get("receive", 1))):
        if not (type(value) is int and value > 0 or isinstance(value, dict) and value):
            errors.append(f"{label}.{field} 必须是正整数或数值表达式")


def _validate_create_card(step: dict, label: str, errors: list[str]) -> None:
    fields = CREATE_CARD_FIELDS | {"op", "log", "condition", "run_if", "unless"}
    for field in sorted(step.keys() - fields):
        errors.append(f"{label}.{field} 不是 create_card 参数")
    _validate_card_definition_reference(step.get("card"), f"{label}.card", errors)
    amount = step.get("amount", 1)
    if not (type(amount) is int and amount >= 0 or isinstance(amount, dict)):
        errors.append(f"{label}.amount 必须是非负整数或数值表达式")
    _validate_card_destination(step, label, errors, zone=step.get("zone"))


def _validate_turn_start_choice(value: dict, path: str, errors: list[str]) -> None:
    control = value.get("control")
    if not isinstance(control, dict):
        errors.append(f"{path}.control 必须是对象")
        return
    kind = control.get("type", "select")
    if kind not in TURN_START_CHOICE_CONTROLS:
        errors.append(f"{path}.control.type 必须是 {' / '.join(TURN_START_CHOICE_CONTROLS)}")
    if "filter" in control:
        if kind == TURN_START_HAND_PICKER:
            _validate_card_filter(control["filter"], f"{path}.control.filter", errors)
        else:
            errors.append(f"{path}.control.filter 只能用于 {TURN_START_HAND_PICKER}")
    if kind == TURN_START_HAND_PICKER and "choices" in value:
        errors.append(f"{path}.choices 请改用 steps 读取已选的牌")
    if "cancellable" in value and type(value["cancellable"]) is not bool:
        errors.append(f"{path}.cancellable 必须是布尔值")


def _validate_exile_reasons(value: Any, path: str, errors: list[str]) -> None:
    reasons = value if isinstance(value, list) else [value]
    if not reasons or any(reason not in EXILE_REASONS for reason in reasons):
        errors.append(f"{path} 必须是以下原因之一或非空数组 {' / '.join(EXILE_REASONS)}")


def _validate_event_limit(limit: Any, path: str, errors: list[str]) -> None:
    if not isinstance(limit, dict):
        errors.append(f"{path} 必须是对象")
        return
    for field in limit.keys() - {"key", "scope", "count", "reset"}:
        errors.append(f"{path}.{field} 不是次数限制参数")
    if not is_namespaced_id(limit.get("key")):
        errors.append(f"{path}.key 必须使用完整资源 ID")
    if limit.get("scope") not in EVENT_LIMIT_SCOPES:
        errors.append(f"{path}.scope 必须是 {' / '.join(EVENT_LIMIT_SCOPES)}")
    count = limit.get("count")
    if type(count) is not int or count < 1:
        errors.append(f"{path}.count 必须是正整数")
    reset = limit.get("reset")
    if isinstance(reset, dict) and reset.keys() != set(EVENT_LIMIT_MODES):
        errors.append(f"{path}.reset 必须为 {' / '.join(EVENT_LIMIT_MODES)} 各声明重置时点")
        return
    resets = reset.items() if isinstance(reset, dict) else (("", reset),)
    for mode, events in resets:
        if (not isinstance(events, list) or not events or any(event not in EVENT_LIMIT_RESETS for event in events)
                or len(events) != len(set(events))):
            prefix = f"{path}.reset.{mode}" if mode else f"{path}.reset"
            errors.append(f"{prefix} 必须是非空且无重复的时点数组，可选 {' / '.join(EVENT_LIMIT_RESETS)}")


def _is_value_expression(value: Any) -> bool:
    return isinstance(value, dict) and bool(value.get("op") or value.get("ref"))


def _validate_card_definition_reference(reference: Any, path: str, errors: list[str]) -> None:
    if not is_namespaced_id(reference) and not _is_value_expression(reference):
        errors.append(f"{path} 必须是完整卡牌 ID 或返回 ID 的表达式")


def _validate_copy_card(step: Any, label: str, errors: list[str], *, fields: frozenset[str]) -> None:
    if not isinstance(step, dict):
        errors.append(f"{label} 必须是复制参数对象")
        return
    for field in sorted(step.keys() - fields):
        errors.append(f"{label}.{field} 不是 copy_card 参数")
    if step.get("basis", "live") not in COPY_CARD_BASES:
        errors.append(f"{label}.basis 必须是 {' / '.join(COPY_CARD_BASES)}")
    if "card" in step and not isinstance(step["card"], dict):
        errors.append(f"{label}.card 必须是牌实例引用")
    if "reset_after_play" in step and not isinstance(step["reset_after_play"], bool):
        errors.append(f"{label}.reset_after_play 必须是布尔值")
    modifiers = step.get("setup_modifiers", [])
    if not isinstance(modifiers, list) or not all(isinstance(item, str) for item in modifiers):
        errors.append(f"{label}.setup_modifiers 必须是字符串数组")
    if "filter" in step:
        _validate_card_filter(step["filter"], f"{label}.filter", errors)
    if "scale" in step:
        _validate_copy_scale(step["scale"], f"{label}.scale", errors)
    if "pay_selection" in step and (step["pay_selection"] is not True or step.get("card") != {"ref": "selected_card"}):
        errors.append(f"{label}.pay_selection 只能用于复制已选牌，值为 true")
    _validate_card_destination(step, label, errors, zone=step.get("zone", "hand"))


def _validate_auto_play(step: dict, label: str, errors: list[str]) -> None:
    mode = step.get("mode", "card")
    if mode not in AUTO_PLAY_MODES:
        errors.append(f"{label}.mode 必须是 {' / '.join(AUTO_PLAY_MODES)}")
    if mode != "card":
        for field in sorted(step.keys() & AUTO_PLAY_CARD_ONLY_FIELDS):
            errors.append(f"{label}.{field} 只用于 card 模式")
        if mode == "copy":
            _validate_copy_card(step.get("copy"), f"{label}.copy", errors, fields=QUEUED_COPY_FIELDS)
        return
    for field in ("defer", "default_target"):
        if field in step and type(step[field]) is not bool:
            errors.append(f"{label}.{field} 必须是布尔值")
    if "as" in step and (not isinstance(step["as"], str) or not step["as"].strip()):
        errors.append(f"{label}.as 必须是非空变量名")
    if "source_zone" in step and step["source_zone"] not in AUTO_PLAY_SOURCE_ZONES:
        errors.append(f"{label}.source_zone 必须是 {' / '.join(AUTO_PLAY_SOURCE_ZONES)}")
    if "add_properties" in step:
        properties = step["add_properties"]
        if ("source_zone" not in step or not isinstance(properties, dict) or not properties
                or properties.keys() - AUTO_PLAY_COST_PROPERTIES
                or any(type(value) is not int and not _is_value_expression(value) for value in properties.values())):
            errors.append(f"{label}.add_properties 须随 source_zone 指定临时费用属性及其整数增量")


def _validate_copy_scale(scale: Any, label: str, errors: list[str]) -> None:
    if not isinstance(scale, dict) or scale.keys() - {"properties", "multiply", "divide", "printed_layers"}:
        errors.append(f"{label} 必须指定 properties，可附带 multiply、divide 和 printed_layers")
        return
    properties = scale.get("properties")
    if (not isinstance(properties, list) or not properties
            or any(not isinstance(prop, str) or prop not in COPY_SCALE_PROPERTIES for prop in properties)):
        errors.append(f"{label}.properties 必须是可缩放牌属性的非空数组")
    for key, minimum in (("multiply", 0), ("divide", 1)):
        value = scale.get(key, 1)
        if type(value) is not int or value < minimum:
            errors.append(f"{label}.{key} 必须是大于等于 {minimum} 的整数")
    if "printed_layers" in scale and type(scale["printed_layers"]) is not bool:
        errors.append(f"{label}.printed_layers 必须是布尔值")


def _validate_card_position(position: Any, label: str, errors: list[str]) -> None:
    if not (
        position in PILE_POSITIONS or type(position) is int and position >= 1
        or isinstance(position, dict) and len(position) == 1
        and ("before" in position or "after" in position)
    ):
        errors.append(f"{label}.position 必须是合法位置、从 1 开始的序号或相对于一张牌的位置")


def _validate_move_card(step: dict, label: str, errors: list[str]) -> None:
    mode = step.get("mode", "move")
    if not isinstance(mode, str) or mode not in MOVE_CARD_FIELDS:
        errors.append(f"{label}.mode 必须是 {' / '.join(MOVE_CARD_FIELDS)}")
        return
    for field in sorted(step.keys() - MOVE_CARD_FIELDS[mode]):
        errors.append(f"{label}.{field} 不是 move_card 的 {mode} 参数")
    if mode == "transform":
        _validate_card_definition_reference(step.get("into"), f"{label}.into", errors)
    if "card" in step and not isinstance(step["card"], dict):
        errors.append(f"{label}.card 必须是牌实例引用")
    if "cards" in step:
        cards = step["cards"]
        if not (isinstance(cards, dict) or isinstance(cards, list) and all(isinstance(item, dict) for item in cards)):
            errors.append(f"{label}.cards 必须是牌组引用或牌实例引用数组")
    for field in ("run_equip_effects", "count_as_active_discard", "preserve_instance_id"):
        if field in step and not isinstance(step[field], bool):
            errors.append(f"{label}.{field} 必须是布尔值")
    zone = step.get("zone")
    if mode in MOVE_CARD_ZONES and zone not in MOVE_CARD_ZONES[mode]:
        errors.append(f"{label}.zone 必须是 {' / '.join(MOVE_CARD_ZONES[mode])}")
    for field, destination in MOVE_CARD_DESTINATION_FIELDS.items():
        if field in step and zone != destination:
            errors.append(f"{label}.{field} 只适用于 {destination} 牌区")
    if "overflow" in step and step["overflow"] not in HAND_OVERFLOW:
        errors.append(f"{label}.overflow 必须是 {' / '.join(HAND_OVERFLOW)}")
    if "position" in step:
        if mode == "move":
            _validate_card_position(step["position"], label, errors)
        elif mode == "batch" and (zone != "deck" or step["position"] not in PILE_POSITIONS):
            errors.append(f"{label}.position 只能指定批量移入抽牌堆的位置")
    if "amount" in step:
        amount = step["amount"]
        if not (type(amount) is int and amount >= 0 or _is_value_expression(amount)):
            errors.append(f"{label}.amount 必须是非负整数或数值表达式")
    if "filter" in step:
        _validate_card_filter(step["filter"], f"{label}.filter", errors)
    if mode == "random":
        zones = step.get("source_zone")
        zones = zones if isinstance(zones, list) else [zones]
        if not zones or any(source not in PILE_ZONES for source in zones):
            errors.append(f"{label}.source_zone 必须指定至少一个来源牌区")
        tags = step.get("tags", [])
        if not isinstance(tags, list) or not all(is_namespaced_id(tag) for tag in tags):
            errors.append(f"{label}.tags 必须是完整标签 ID 的数组")
    if mode == "batch" and "source_zone" in step:
        if zone == "deck" or step["source_zone"] not in PILE_ZONES:
            errors.append(f"{label}.source_zone 适用于按牌区批量弃牌或放逐")
        if "cards" in step:
            errors.append(f"{label}.cards 与 source_zone 只能使用一个")
    elif mode == "batch" and "filter" in step:
        errors.append(f"{label}.filter 请写入 cards 选择器或使用 source_zone")


def _validate_card_destination(step: dict, label: str, errors: list[str], *, zone: Any) -> None:
    if zone not in CARD_ZONES:
        errors.append(f"{label}.zone 必须是 {' / '.join(CARD_ZONES)}")
    if "effect_target" in step and zone != "equipment":
        errors.append(f"{label}.effect_target 只适用于装备栏")
    _validate_card_position(step.get("position", "top"), label, errors)
    if step.get("overflow", "skip") not in HAND_OVERFLOW or (
        "overflow" in step and zone != "hand"
    ):
        errors.append(f"{label}.overflow 只适用于手牌，取值为 {' / '.join(HAND_OVERFLOW)}")
    if step.get("on_duplicate", "skip") not in CREATE_CARD_DUPLICATE_POLICIES:
        errors.append(f"{label}.on_duplicate 必须是 {' / '.join(CREATE_CARD_DUPLICATE_POLICIES)}")
    tags = step.get("tags", [])
    if not isinstance(tags, list) or not all(is_namespaced_id(tag) for tag in tags):
        errors.append(f"{label}.tags 必须是完整标签 ID 的数组")
    properties = step.get("properties", {})
    if not isinstance(properties, dict):
        errors.append(f"{label}.properties 必须是对象")
        return
    for field, value in properties.items():
        if field not in CREATE_CARD_PROPERTIES:
            errors.append(f"{label}.properties.{field} 不是可初始化的牌属性")
        elif type(value) is not int and not isinstance(value, dict):
            errors.append(f"{label}.properties.{field} 必须是整数或数值表达式")


def _validate_schedule(step: dict, label: str, errors: list[str]) -> None:
    fields = {"op", "event", "target", "after", "repeat", "body", "when", "run_if", "unless"}
    for field in sorted(step.keys() - fields):
        errors.append(f"{label}.{field} 不是 schedule 参数")
    if not isinstance(step.get("event"), str) or step["event"] not in SCHEDULE_EVENTS:
        errors.append(f"{label}.event 必须是 {' / '.join(sorted(SCHEDULE_EVENTS))}")
    for field in ("after", "repeat"):
        value = step.get(field, 1)
        if not (type(value) is int and 1 <= value <= SCHEDULE_MAX_OCCURRENCES or isinstance(value, dict)):
            errors.append(f"{label}.{field} 必须是 1–{SCHEDULE_MAX_OCCURRENCES} 的整数或数值表达式")
    if not isinstance(step.get("body"), list) or not step["body"]:
        errors.append(f"{label}.body 必须是非空步骤数组")


def _validate_card_queries(value: Any, path: str, errors: list[str]) -> None:
    if isinstance(value, str):
        for reference in inline_card_references(value):
            if not is_namespaced_id(reference):
                errors.append(f"{path} 的卡牌引用必须使用完整 ID: [[card:{reference}]]")
        return
    if isinstance(value, list):
        for index, child in enumerate(value):
            _validate_card_queries(child, f"{path}[{index}]", errors)
        return
    if not isinstance(value, dict):
        return
    op = value.get("op") or value.get("ref")
    if op in ("hand_count", "deck_count", "discard_count", "exile_count", "equipment_count"):
        errors.append(f"{path} 请用 zone_count 指定牌区")
    if op == "zone_count":
        for field in sorted(value.keys() - {"op", "ref", "zone", "target", "filter"}):
            errors.append(f"{path}.{field} 不是 zone_count 参数，筛选条件写在 filter")
        if value.get("zone") not in CARD_ZONES:
            errors.append(f"{path}.zone 必须是 {' / '.join(CARD_ZONES)}")
        _validate_card_filter(value.get("filter", {}), f"{path}.filter", errors)
    if op == "card_property_sum":
        above = value.get("above")
        if (not isinstance(above, dict) or not above or above.keys() - COPY_SCALE_PROPERTIES
                or any(type(floor) is not int for floor in above.values())):
            errors.append(f"{path}.above 必须设置至少一个可缩放牌属性及其整数下限")
    if op in ("random_card", "card_pool"):
        fields = CARD_POOL_FIELDS if op == "card_pool" else {"card_type", "exclude"}
        for field in sorted(value.keys() - fields - {"op", "ref"}):
            errors.append(f"{path}.{field} 不是 {op} 参数")
        card_type = value.get("card_type")
        if card_type is not None and card_type not in CARD_TYPES and not _is_value_expression(card_type):
            errors.append(f"{path}.card_type 必须是 {' / '.join(CARD_TYPES)} 或返回牌型的表达式")
        exclude = value.get("exclude", [])
        if isinstance(exclude, list):
            for index, reference in enumerate(exclude):
                _validate_card_definition_reference(reference, f"{path}.exclude[{index}]", errors)
        elif not _is_value_expression(exclude):
            errors.append(f"{path}.exclude 必须是数组或返回数组的表达式")
        if op == "card_pool" and "base_cost_e" in value:
            cost = value["base_cost_e"]
            if not (type(cost) is int and cost >= 0 or _is_value_expression(cost)):
                errors.append(f"{path}.base_cost_e 必须是非负整数或数值表达式")
    if op in ("weighted_card", "random_card_id"):
        errors.append(f"{path} 请使用 random_card")
    for key, child in value.items():
        if isinstance(child, (dict, list, str)):
            _validate_card_queries(child, f"{path}.{key}", errors)


def _validate_card_filter(filters: Any, path: str, errors: list[str]) -> None:
    if not isinstance(filters, dict):
        errors.append(f"{path} 必须是对象")
        return
    for field in sorted(filters.keys() - CARD_QUERY_FILTERS):
        errors.append(f"{path}.{field} 不是牌区筛选条件")
    if "max_paid_e" in filters:
        value = filters["max_paid_e"]
        if not (type(value) is int and value >= 0 or isinstance(value, dict) and value):
            errors.append(f"{path}.max_paid_e 必须是非负整数或数值表达式")
    if "card_type" in filters:
        types = filters["card_type"]
        types = types if isinstance(types, list) else [types]
        if not types or any(item not in CARD_TYPES for item in types):
            errors.append(f"{path}.card_type 必须是 {' / '.join(CARD_TYPES)}")
    if "def_id" in filters:
        ids = filters["def_id"]
        ids = ids if isinstance(ids, list) else [ids]
        if not ids or not all(is_namespaced_id(item) for item in ids):
            errors.append(f"{path}.def_id 必须使用完整卡牌 ID")


def _has_scripts_field(value: Any) -> bool:
    if isinstance(value, dict):
        for key, child in value.items():
            if key == "scripts":
                return True
            if _has_scripts_field(child):
                return True
    elif isinstance(value, list):
        return any(_has_scripts_field(item) for item in value)
    return False
