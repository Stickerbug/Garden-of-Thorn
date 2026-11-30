"""Format and compact the battle journal in place, without owning game state."""

from __future__ import annotations

import re
from typing import Protocol


class _BattleLogPort(Protocol):
    """Borrow the engine's live rows and keep dispatch through its journal hooks."""

    log: list[str]
    _log_compaction_floor: int

    def _can_merge_last_log(self) -> bool: ...
    def _is_response_detail_log(self, text: str, /) -> bool: ...
    def _strip_card_log_markers(self, text: str, /) -> str: ...
    def _clean_log_card_name(self, text: str, /) -> str: ...
    def _normalize_damage_log_text(self, text: str, /) -> str: ...
    def _parse_damage_taken_log(self, text: str, /) -> dict | None: ...
    def _format_damage_parts(self, parts: list[int], /) -> str: ...
    def _format_damage_units(self, units: list[dict], /) -> str: ...


def is_log_compaction_boundary(text: str) -> bool:
    if not text:
        return False
    return bool(
        re.fullmatch(r'=+\s*第\d+回合\s*=+', text)
        or '游戏开始' in text
        or '配装' in text and ('选择' in text or '公开' in text)
        or '开始选牌' in text
        or '抽牌阶段' in text
        or '事件选择' in text
        or '获胜' in text
        or '平局' in text
    )


def is_response_detail_log(journal: _BattleLogPort, text: str) -> bool:
    clean = journal._strip_card_log_markers(text)
    return bool(
        re.fullmatch(r'.+使用泡泡(?:进行反制！?|，.*)', clean)
        or re.fullmatch(r'.+精准牌被闪避反制.*', clean)
        or clean == '精准牌被闪避反制，伤害减半！'
    )


def move_use_log_before_response_detail(journal: _BattleLogPort, text: str) -> bool:
    if not re.fullmatch(r'.+使用了.+', text) or not journal._can_merge_last_log():
        return False
    floor = int(getattr(journal, '_log_compaction_floor', 0) or 0)
    insert_at = len(journal.log)
    while insert_at > floor and journal._is_response_detail_log(journal.log[insert_at - 1]):
        insert_at -= 1
    if insert_at == len(journal.log):
        return False
    journal.log.insert(insert_at, text)
    return True


def normalize_log_text(journal: _BattleLogPort, text: str) -> str:
    text = text.strip()
    if not text:
        return ''
    text = journal._normalize_damage_log_text(text)
    m = re.fullmatch(r'(.+)触发(.+)！(.+)', text)
    if m:
        return f'{m.group(1)}触发{m.group(2)}，{m.group(3)}'
    m = re.fullmatch(r'(.+)的([^：]+)效果：\+(\d+)([HME])', text)
    if m:
        return f'{m.group(2)}：{m.group(1)} +{m.group(3)}{m.group(4)}'
    m = re.fullmatch(r'(.+)效果：(.+)\+(\d+)([HME])', text)
    if m:
        return f'{m.group(1)}：{m.group(2)} +{m.group(3)}{m.group(4)}'
    m = re.fullmatch(r'(.+)的([^：]+)效果：多抽(\d+)张牌', text)
    if m:
        return f'{m.group(2)}：{m.group(1)} 多抽{m.group(3)}张'
    m = re.fullmatch(r'(.+)效果：(.+)多抽(\d+)张牌', text)
    if m:
        return f'{m.group(1)}：{m.group(2)} 多抽{m.group(3)}张'
    return text


def merge_log_text(journal: _BattleLogPort, text: str) -> bool:
    if not journal._can_merge_last_log():
        return False
    last = journal.log[-1]
    last_clean = journal._strip_card_log_markers(last)

    if _merge_repeated_use_before_damage(journal, text):
        return True
    if _merge_post_use_detail(journal, text, last):
        return True

    m = re.fullmatch(r'(.+)的电池效果：对(.+)造成(\d+)(?:D|电伤|点电击魔法伤害)', text)
    if m:
        owner, target, damage = m.group(1), m.group(2), int(m.group(3))
        taken = re.fullmatch(rf'{re.escape(target)}受到(\d+)点电池(?:电击)?伤害（H=(.+)）', last)
        if taken:
            journal.log[-1] = f'{owner}的电池反伤{target}：{damage}电伤（H={taken.group(2)}）'
            return True

    m = re.fullmatch(r'(.+)闪避了攻击！?', text)
    if m:
        responder = m.group(1)
        if re.fullmatch(rf'{re.escape(responder)}使用泡泡进行反制！?', last_clean):
            journal.log[-1] = f'{responder}使用泡泡，闪避了攻击'
            return True

    if text == '精准牌被闪避反制，伤害减半！':
        m = re.fullmatch(r'(.+)使用泡泡进行反制！?', last_clean)
        if m:
            journal.log[-1] = f'{m.group(1)}使用泡泡，精准攻击伤害减半'
            return True
    m = re.fullmatch(r'(.+)的精准牌被闪避反制，伤害减半！?', text)
    if m:
        bubble = re.fullmatch(r'(.+)使用泡泡进行反制！?', last_clean)
        if bubble:
            journal.log[-1] = f'{bubble.group(1)}使用泡泡，{m.group(1)}的精准攻击伤害减半'
            return True

    m = re.fullmatch(r'(.+)装备了(.+)', text)
    if m:
        owner, card_name = m.group(1), m.group(2)
        simple_use = re.fullmatch(r'(.+)使用了(.+)', last)
        if simple_use and journal._clean_log_card_name(simple_use.group(2)) == card_name:
            actor = simple_use.group(1)
            journal.log[-1] = (
                f'{actor}使用并装备了{card_name}'
                if actor == owner
                else f'{actor}使用并给{owner}装备了{card_name}'
            )
            return True
        combined_use = re.fullmatch(rf'(.+)使用{re.escape(card_name)}，(.+)', last)
        if combined_use:
            actor, detail = combined_use.group(1), combined_use.group(2)
            journal.log[-1] = (
                f'{actor}使用并装备了{card_name}，{detail}'
                if actor == owner
                else f'{actor}使用并给{owner}装备了{card_name}，{detail}'
            )
            return True
        combined_equipped = re.fullmatch(rf'(.+)使用并装备了{re.escape(card_name)}，(.+)', last)
        if combined_equipped and combined_equipped.group(1) == owner:
            detail = combined_equipped.group(2)
            journal.log[-1] = f'{owner}使用并装备了{card_name}，{detail}'
            return True
        marker = f'使用{card_name}，'
        if last.startswith(f'{owner}{marker}'):
            detail = last[len(owner + marker):]
            journal.log[-1] = f'{owner}使用并装备了{card_name}，{detail}'
            return True

    if _merge_chinese_use_equipment(journal, text, last):
        return True
    if _merge_chinese_use_destination(journal, text, last):
        return True
    if _merge_simple_use_detail(journal, text, last):
        return True
    if _merge_legacy_use_damage_log(journal, text, last):
        return True
    if _merge_damage_taken_log(journal, text, last):
        return True
    return _merge_counted_log(journal, text, last)


def _parse_plain_use_count_log(journal: _BattleLogPort, text: str) -> dict | None:
    m = re.fullmatch(r'(.+)使用了?([^，]+?)(?:\s*×(\d+))?', text)
    if not m:
        return None
    return {
        'actor': m.group(1),
        'card': journal._clean_log_card_name(m.group(2)),
        'card_raw': m.group(2),
        'count': int(m.group(3) or 1),
    }


def _format_plain_use_count_log(actor: str, card: str, count: int) -> str:
    return f'{actor}使用了{card}' + (f'×{count}' if int(count or 1) > 1 else '')


def strip_card_log_markers(text: str) -> str:
    return re.sub(r'\u2063CARD:[A-Za-z0-9_-]+\u2063', '', str(text or ''))


def _parse_post_use_detail_count_log(text: str) -> dict | None:
    patterns = [
        r'(.+)的唯一牌(.+?)多余副本被放逐(?: ×(\d+))?',
        r'(.+)的(.+?)(因回转回到手中|立即回到手中|因虚无被放逐|因队伍独一被放逐|因漂浮洗入抽牌堆|被放逐|移入弃牌堆)(?: ×(\d+))?',
        r'(.+?)(被放逐|移入弃牌堆)(?: ×(\d+))?',
        r'(.+)放逐了(.+?)(?: ×(\d+))?',
    ]
    m = re.fullmatch(patterns[0], text)
    if m:
        return {
            'actor': m.group(1),
            'card': m.group(2),
            'action': '唯一牌多余副本被放逐',
            'count': int(m.group(3) or 1),
        }
    m = re.fullmatch(patterns[1], text)
    if m:
        return {
            'actor': m.group(1),
            'card': m.group(2),
            'action': m.group(3),
            'count': int(m.group(4) or 1),
        }
    m = re.fullmatch(patterns[2], text)
    if m:
        return {
            'actor': '',
            'card': m.group(1),
            'action': m.group(2),
            'count': int(m.group(3) or 1),
        }
    m = re.fullmatch(patterns[3], text)
    if m:
        return {
            'actor': m.group(1),
            'card': m.group(2),
            'action': '放逐了',
            'count': int(m.group(3) or 1),
        }
    return None


def _format_post_use_detail_count_log(detail: dict) -> str:
    actor = detail.get('actor') or ''
    card = detail.get('card') or ''
    action = detail.get('action') or ''
    count = int(detail.get('count') or 1)
    if action == '唯一牌多余副本被放逐':
        text = f'{actor}的唯一牌{card}多余副本被放逐'
        return text + (f' ×{count}' if count > 1 else '')
    if action == '放逐了':
        text = f'{actor}放逐了{card}'
        return text + (f' ×{count}' if count > 1 else '')
    prefix = f'{actor}的' if actor else ''
    return f'{prefix}{card}{action}' + (f' ×{count}' if count > 1 else '')


def _merge_post_use_detail(journal: _BattleLogPort, text: str, last: str) -> bool:
    current = _parse_post_use_detail_count_log(text)
    previous = _parse_post_use_detail_count_log(last)
    if not current or not previous:
        return False
    same_actor = (not current['actor'] or not previous['actor'] or current['actor'] == previous['actor'])
    if not same_actor or current['card'] != previous['card'] or current['action'] != previous['action']:
        return False
    previous['actor'] = previous['actor'] or current['actor']
    previous['count'] += current['count']
    journal.log[-1] = _format_post_use_detail_count_log(previous)
    return True


def _merge_repeated_use_before_damage(journal: _BattleLogPort, text: str) -> bool:
    current = _parse_plain_use_count_log(journal, text)
    if not current:
        return False
    if len(journal.log) >= 1:
        last_use = _parse_plain_use_count_log(journal, journal.log[-1])
        if last_use and last_use['actor'] == current['actor'] and last_use['card'] == current['card']:
            count = last_use['count'] + current['count']
            journal.log[-1] = f"{current['actor']}使用了{last_use.get('card_raw') or current.get('card_raw') or current['card']}×{count}"
            return True
    return False


def _parse_chinese_use_log(journal: _BattleLogPort, text: str) -> dict | None:
    m = re.fullmatch(r'(.+)使用(?!并)(?:了)?([^，！!:：]+)(?:，(.+))?', text)
    if not m:
        return None
    return {
        'actor': m.group(1),
        'card': journal._clean_log_card_name(m.group(2)),
        'card_raw': m.group(2),
        'detail': m.group(3) or '',
    }


def _merge_chinese_use_equipment(journal: _BattleLogPort, text: str, last: str) -> bool:
    m = re.fullmatch(r'(.+)装备了(.+)', text)
    if not m:
        return False
    owner, card_name = m.group(1), m.group(2)
    used = _parse_chinese_use_log(journal, last)
    if not used or used['card'] != card_name:
        return False
    actor = used['actor']
    card_raw = used.get('card_raw') or card_name
    detail = f'，{used["detail"]}' if used['detail'] else ''
    if actor == owner:
        journal.log[-1] = f'{actor}使用并装备了{card_raw}{detail}'
    else:
        journal.log[-1] = f'{actor}使用并给{owner}装备了{card_raw}{detail}'
    return True


def _merge_chinese_use_destination(journal: _BattleLogPort, text: str, last: str) -> bool:
    used = _parse_chinese_use_log(journal, last)
    if not used:
        return False
    actor = used['actor']
    card_name = used['card']
    escaped_actor = re.escape(actor)
    escaped_card = re.escape(card_name)
    destination = None
    if re.fullmatch(rf'{escaped_actor}的{escaped_card}被放逐', text) or re.fullmatch(rf'{escaped_card}被放逐', text):
        destination = f'{card_name}被放逐'
    elif re.fullmatch(rf'{escaped_actor}的{escaped_card}移入弃牌堆', text) or re.fullmatch(rf'{escaped_card}移入弃牌堆', text):
        destination = f'{card_name}移入弃牌堆'
    elif re.fullmatch(rf'{escaped_actor}的{escaped_card}被魔法泡泡反制，失效！?', text):
        destination = f'{card_name}被魔法泡泡反制，失效'
    if not destination:
        return False
    journal.log[-1] = f'{last}，{destination}'
    return True


def _merge_damage_taken_log(journal: _BattleLogPort, text: str, last: str) -> bool:
    current = journal._parse_damage_taken_log(text)
    previous = journal._parse_damage_taken_log(last)
    # The legacy look-behind can cross the floor by one row.
    if current and not previous and _parse_post_use_detail_count_log(last) and len(journal.log) >= 2:
        previous = journal._parse_damage_taken_log(journal.log[-2])
        if previous and _merge_damage_taken_log_at_index(journal, -2, previous, current):
            return True
    if not current or not previous:
        return False
    return _merge_damage_taken_log_at_index(journal, -1, previous, current)


def _merge_damage_taken_log_at_index(journal: _BattleLogPort, index: int, previous: dict, current: dict) -> bool:
    if current['target'] != previous['target']:
        return False
    start_hp = previous['start_hp']
    if not start_hp:
        return False
    hp_chain = previous.get('hp_chain') or [previous['start_hp'], previous['end_hp']]
    current_chain = current.get('hp_chain') or [current['start_hp'], current['end_hp']]
    if hp_chain and current_chain and hp_chain[-1] == current_chain[0]:
        hp_chain = hp_chain + current_chain[1:]
    else:
        hp_chain = hp_chain + [current['end_hp']]
    units = (previous.get('units') or [{'expr': journal._format_damage_parts(previous['parts']), 'parts': previous['parts']}]) + (
        current.get('units') or [{'expr': journal._format_damage_parts(current['parts']), 'parts': current['parts']}]
    )
    journal.log[index] = (
        f"{previous['prefix']}{previous['target']}受到"
        f"{journal._format_damage_units(units)}"
        f"（H={'→'.join(hp_chain)}）"
    )
    return True


def _merge_legacy_use_damage_log(journal: _BattleLogPort, text: str, last: str) -> bool:
    if not journal._parse_damage_taken_log(text):
        return False
    m = re.fullmatch(r'(.+)使用(.+)！(?:对.+)?造成.+伤害', last)
    if not m:
        return False
    journal.log[-1] = f'{m.group(1)}使用{m.group(2)}，{text}'
    return True


def _merge_simple_use_detail(journal: _BattleLogPort, text: str, last: str) -> bool:
    m = re.fullmatch(r'(.+)使用了(.+)', last)
    if not m:
        return False
    actor, card_name = m.group(1), m.group(2)
    detail = ''
    no_heal = bool(re.fullmatch(r'.+未回复生命', text))
    if text.startswith(actor):
        detail = text[len(actor):]
    allowed_starts = (
        '对', '回复', '获得', '抽', '+', '聚变', '裂变', '血量',
        '无法', '仅可', '消耗', '每回合', '丢弃', '窥探',
        '查看', '摧毁', '从',
    )
    if not detail.startswith(allowed_starts):
        if journal._parse_damage_taken_log(text):
            return False
        result_patterns = (
            r'.+回复\d+[HE]',
            r'.+获得\d+(E|M|护甲|闪避)',
            r'.+\+\d+(中毒|灼烧|淬毒|易伤)',
            r'.+抽\d+张牌',
            r'.+消耗\d+[EM]',
            r'.+每回合.+[+-]\d+',
            r'.+未回复生命',
        )
        if not any(re.fullmatch(pattern, text) for pattern in result_patterns):
            return False
        detail = text
    connector = '，但' if no_heal else '，'
    journal.log[-1] = f'{actor}使用{card_name}{connector}{detail}'
    return True


def _merge_counted_log(journal: _BattleLogPort, text: str, last: str) -> bool:
    counted_patterns = [
        (r'^(.+)抽(\d+)张牌$', lambda g, total: f'{g[0]}抽{total}张牌'),
        (r'^(.+)抽(\d+)张至手牌满$', lambda g, total: f'{g[0]}抽{total}张至手牌满'),
        (r'^(.+)补充(\d+)张(.+)牌$', lambda g, total: f'{g[0]}补充{total}张{g[2]}牌'),
        (r'^(.+)获得(\d+)(E|M|护甲|闪避)$', lambda g, total: f'{g[0]}获得{total}{g[2]}'),
        (r'^(.+)回复(\d+)(E|H)$', lambda g, total: f'{g[0]}回复{total}{g[2]}'),
        (r'^(.+)\+(\d+)(中毒|灼烧|淬毒|易伤)$', lambda g, total: f'{g[0]}+{total}{g[2]}'),
    ]
    for pattern, formatter in counted_patterns:
        current = re.fullmatch(pattern, text)
        previous = re.fullmatch(pattern, last)
        if not current or not previous:
            continue
        current_groups = current.groups()
        previous_groups = previous.groups()
        if current_groups[0] != previous_groups[0] or current_groups[2:] != previous_groups[2:]:
            continue
        total = int(previous_groups[1]) + int(current_groups[1])
        journal.log[-1] = formatter(current_groups, total)
        return True
    return False


def _parse_use_for_action_block(journal: _BattleLogPort, text: str) -> dict | None:
    m = re.fullmatch(r'(.+)使用了([^，]+?)(?:\s*×(\d+))?', text)
    if not m:
        return None
    return {'actor': m.group(1), 'card': journal._clean_log_card_name(m.group(2)), 'count': int(m.group(3) or 1)}


def _parse_gain_for_action_block(text: str) -> dict | None:
    m = re.fullmatch(r'(.+)获得(\d+)(E|M|护甲|闪避)(?: ×(\d+))?', text)
    if not m:
        return None
    return {
        'target': m.group(1),
        'amount': int(m.group(2)),
        'kind': m.group(3),
        'count': int(m.group(4) or 1),
    }


def _format_use_action_block(uses: list[dict]) -> str:
    actor = uses[0]['actor']
    parts = []
    for use in uses:
        card = use['card']
        count = int(use.get('count') or 1)
        parts.append(f'{card}×{count}' if count > 1 else card)
    return f"{actor}使用了{'、'.join(parts)}"


def _format_gain_action_block(gain: dict) -> str:
    count = int(gain.get('count') or 1)
    text = f"{gain['target']}获得{gain['amount']}{gain.get('resource') or gain.get('kind')}"
    return text + (f' ×{count}' if count > 1 else '')


def _parse_repeatable_effect_log(journal: _BattleLogPort, text: str) -> dict | None:
    if not text:
        return None
    if _parse_use_for_action_block(journal, text) or journal._parse_damage_taken_log(text):
        return None
    if _parse_post_use_detail_count_log(text):
        return None
    m = re.fullmatch(r'(.+?)(?:\s*×(\d+))?', text)
    if not m:
        return None
    base = m.group(1).strip()
    if not base:
        return None
    if re.fullmatch(r'.+使用了?.+', base):
        return None
    return {'base': base, 'count': int(m.group(2) or 1)}


def _format_repeatable_effect_log(effect: dict) -> str:
    count = int(effect.get('count') or 1)
    text = str(effect.get('base') or '')
    return text + (f' ×{count}' if count > 1 else '')


def _parse_log_block_item(journal: _BattleLogPort, text: str) -> dict | None:
    use = _parse_use_for_action_block(journal, text)
    if use:
        return {'kind': 'use', **use}
    damage = journal._parse_damage_taken_log(text)
    if damage:
        return {'kind': 'damage', **damage}
    gain = _parse_gain_for_action_block(text)
    if gain:
        return {
            'kind': 'gain',
            'target': gain.get('target'),
            'amount': gain.get('amount'),
            'resource': gain.get('kind'),
            'count': gain.get('count', 1),
        }
    post = _parse_post_use_detail_count_log(text)
    if post:
        return {'kind': 'post', **post}
    repeat = _parse_repeatable_effect_log(journal, text)
    if repeat:
        return {'kind': 'repeat', **repeat}
    return None


def _are_log_block_items_compatible(previous: dict, current: dict) -> bool:
    if not previous or not current or previous.get('kind') != current.get('kind'):
        return False
    kind = previous.get('kind')
    if kind == 'use':
        return previous.get('actor') == current.get('actor') and previous.get('card') == current.get('card')
    if kind == 'damage':
        return previous.get('prefix') == current.get('prefix') and previous.get('target') == current.get('target')
    if kind == 'gain':
        return (
            previous.get('target') == current.get('target')
            and previous.get('amount') == current.get('amount')
            and previous.get('resource') == current.get('resource')
        )
    if kind == 'post':
        same_actor = (
            not previous.get('actor')
            or not current.get('actor')
            or previous.get('actor') == current.get('actor')
        )
        return same_actor and previous.get('card') == current.get('card') and previous.get('action') == current.get('action')
    if kind == 'repeat':
        return previous.get('base') == current.get('base')
    return False


def _merge_log_block_items(journal: _BattleLogPort, previous: dict, current: dict) -> dict:
    kind = previous.get('kind')
    merged = dict(previous)
    if kind in ('use', 'gain', 'post', 'repeat'):
        merged['count'] = int(previous.get('count') or 1) + int(current.get('count') or 1)
        if kind == 'post' and not merged.get('actor'):
            merged['actor'] = current.get('actor') or ''
        return merged
    if kind == 'damage':
        hp_chain = list(previous.get('hp_chain') or [previous.get('start_hp'), previous.get('end_hp')])
        hp_chain = [part for part in hp_chain if part not in (None, '')]
        current_chain = list(current.get('hp_chain') or [current.get('start_hp'), current.get('end_hp')])
        current_chain = [part for part in current_chain if part not in (None, '')]
        if not hp_chain:
            hp_chain = current_chain
        elif current_chain:
            hp_chain.extend(current_chain[1:] if hp_chain[-1] == current_chain[0] else current_chain)
        units = (previous.get('units') or [{'expr': journal._format_damage_parts(previous.get('parts', [])), 'parts': previous.get('parts', [])}])
        units += (current.get('units') or [{'expr': journal._format_damage_parts(current.get('parts', [])), 'parts': current.get('parts', [])}])
        merged['units'] = units
        merged['parts'] = [p for unit in units for p in unit.get('parts', [])]
        merged['hp_chain'] = hp_chain
        if hp_chain:
            merged['start_hp'] = hp_chain[0]
            merged['end_hp'] = hp_chain[-1]
        return merged
    return merged


def _format_log_block_item(journal: _BattleLogPort, item: dict) -> str:
    kind = item.get('kind')
    if kind == 'use':
        return _format_plain_use_count_log(item.get('actor') or '', item.get('card') or '', int(item.get('count') or 1))
    if kind == 'damage':
        return (
            f"{item.get('prefix') or ''}{item.get('target') or ''}受到"
            f"{journal._format_damage_units(item.get('units') or [])}"
            f"（H={'→'.join(item.get('hp_chain') or [])}）"
        )
    if kind == 'gain':
        return _format_gain_action_block(item)
    if kind == 'post':
        return _format_post_use_detail_count_log(item)
    if kind == 'repeat':
        return _format_repeatable_effect_log(item)
    return ''


def _compact_recent_repeated_generic_block(journal: _BattleLogPort) -> bool:
    if len(journal.log) < 4:
        return False
    floor = int(getattr(journal, '_log_compaction_floor', 0) or 0)
    end = len(journal.log)
    use_indices = [
        idx for idx in range(floor, end)
        if _parse_use_for_action_block(journal, journal.log[idx])
    ]
    if len(use_indices) < 2:
        return False
    last_start = use_indices[-1]
    prev_start = use_indices[-2]
    block_len = end - last_start
    if block_len < 2 or prev_start + block_len != last_start:
        return False
    prev_items = [_parse_log_block_item(journal, journal.log[idx]) for idx in range(prev_start, last_start)]
    curr_items = [_parse_log_block_item(journal, journal.log[idx]) for idx in range(last_start, end)]
    if any(item is None for item in prev_items + curr_items):
        return False
    for prev_item, curr_item in zip(prev_items, curr_items):
        if not _are_log_block_items_compatible(prev_item, curr_item):
            return False
    merged_items = [
        _merge_log_block_items(journal, prev_item, curr_item)
        for prev_item, curr_item in zip(prev_items, curr_items)
    ]
    formatted = [_format_log_block_item(journal, item) for item in merged_items]
    if not all(formatted):
        return False
    journal.log[prev_start:end] = formatted
    return True


def _compact_recent_repeated_use_effect_block(journal: _BattleLogPort) -> bool:
    """Compact repeated two-line blocks: use card + identical non-damage effect line."""
    if len(journal.log) < 4:
        return False
    floor = int(getattr(journal, '_log_compaction_floor', 0) or 0)
    end = len(journal.log)
    pairs = []
    idx = end - 2
    while idx >= floor and len(pairs) < 12:
        use = _parse_use_for_action_block(journal, journal.log[idx])
        effect = _parse_repeatable_effect_log(journal, journal.log[idx + 1]) if idx + 1 < end else None
        if not use or not effect:
            break
        pairs.append((idx, use, effect))
        idx -= 2
    if len(pairs) < 2:
        return False
    pairs.reverse()
    actor = pairs[0][1]['actor']
    card = pairs[0][1]['card']
    effect_base = pairs[0][2]['base']
    compatible = []
    for pair in pairs:
        _, use, effect = pair
        if use['actor'] != actor or use['card'] != card or effect['base'] != effect_base:
            break
        compatible.append(pair)
    if len(compatible) < 2:
        return False
    start = compatible[0][0]
    if compatible[-1][0] + 2 != end:
        return False
    total_use = sum(int(use.get('count') or 1) for _, use, _ in compatible)
    total_effect = sum(int(effect.get('count') or 1) for _, _, effect in compatible)
    journal.log[start:end] = [
        f'{actor}使用了{card}' + (f' ×{total_use}' if total_use > 1 else ''),
        _format_repeatable_effect_log({'base': effect_base, 'count': total_effect}),
    ]
    return True


def _compact_recent_repeated_effect_pair_block(journal: _BattleLogPort) -> bool:
    """Compact repeated effect pairs after one card use.

    Magic Coral, for example, emits damage + identical skip-turn text for
    each petal.  There is only one use line, so the normal repeated-use
    compactor cannot see it.  This keeps the timeline intact while merging
    the repeated tail into: damage×N / effect ×N.
    """
    if len(journal.log) < 4:
        return False
    floor = int(getattr(journal, '_log_compaction_floor', 0) or 0)
    end = len(journal.log)
    if end - 4 < floor:
        return False
    prev_first = _parse_log_block_item(journal, journal.log[end - 4])
    prev_second = _parse_log_block_item(journal, journal.log[end - 3])
    curr_first = _parse_log_block_item(journal, journal.log[end - 2])
    curr_second = _parse_log_block_item(journal, journal.log[end - 1])
    if not all([prev_first, prev_second, curr_first, curr_second]):
        return False
    if prev_first.get('kind') == 'use' or curr_first.get('kind') == 'use':
        return False
    if not _are_log_block_items_compatible(prev_first, curr_first):
        return False
    if not _are_log_block_items_compatible(prev_second, curr_second):
        return False
    merged_first = _merge_log_block_items(journal, prev_first, curr_first)
    merged_second = _merge_log_block_items(journal, prev_second, curr_second)
    formatted = [
        _format_log_block_item(journal, merged_first),
        _format_log_block_item(journal, merged_second),
    ]
    if not all(formatted):
        return False
    journal.log[end - 4:end] = formatted
    return True


def compact_recent_repeated_action_block(journal: _BattleLogPort) -> None:
    """Compact repeated card-use blocks even when identical side-effect lines sit between them.

    Example:
      A使用了骨头 / B受到12D / B获得1M repeated
    becomes:
      A使用了骨头×2 / B受到12D×2 / B获得1M ×2
    """
    if _compact_recent_repeated_generic_block(journal):
        return
    if _compact_recent_repeated_use_effect_block(journal):
        return
    if _compact_recent_repeated_effect_pair_block(journal):
        return
    if len(journal.log) < 6:
        return
    floor = int(getattr(journal, '_log_compaction_floor', 0) or 0)
    end = len(journal.log)
    triples = []
    idx = end - 3
    while idx >= floor and len(triples) < 8:
        use = _parse_use_for_action_block(journal, journal.log[idx])
        damage = journal._parse_damage_taken_log(journal.log[idx + 1]) if idx + 1 < end else None
        gain = _parse_gain_for_action_block(journal.log[idx + 2]) if idx + 2 < end else None
        if not use or not damage or not gain:
            break
        triples.append((idx, use, damage, gain))
        idx -= 3
    if len(triples) < 2:
        return
    triples.reverse()
    actor = triples[0][1]['actor']
    damage_target = triples[0][2]['target']
    damage_prefix = triples[0][2]['prefix']
    gain_target = triples[0][3]['target']
    gain_amount = triples[0][3]['amount']
    gain_kind = triples[0][3]['kind']
    compatible = []
    for triple in triples:
        _, use, damage, gain = triple
        if use['actor'] != actor:
            break
        if damage['target'] != damage_target or damage['prefix'] != damage_prefix:
            break
        if gain['target'] != gain_target or gain['amount'] != gain_amount or gain['kind'] != gain_kind:
            break
        hp_chain = damage.get('hp_chain') or []
        if compatible:
            prev_hp = compatible[-1][2].get('hp_chain') or []
            if prev_hp and hp_chain and prev_hp[-1] != hp_chain[0]:
                break
        compatible.append(triple)
    if len(compatible) < 2:
        return
    start = compatible[0][0]
    if compatible[-1][0] + 3 != end:
        return
    uses = []
    for _, use, _, _ in compatible:
        if uses and uses[-1]['card'] == use['card']:
            uses[-1]['count'] += int(use.get('count') or 1)
        else:
            uses.append(dict(use))
    units = []
    hp_chain = []
    for _, _, damage, _ in compatible:
        units.extend(damage.get('units') or [{'expr': journal._format_damage_parts(damage['parts']), 'parts': damage['parts']}])
        chain = damage.get('hp_chain') or [damage.get('start_hp'), damage.get('end_hp')]
        chain = [part for part in chain if part not in (None, '')]
        if not hp_chain:
            hp_chain = chain
        elif chain:
            hp_chain.extend(chain[1:] if hp_chain[-1] == chain[0] else chain)
    merged_gain = dict(compatible[0][3])
    merged_gain['count'] = sum(int(gain.get('count') or 1) for _, _, _, gain in compatible)
    damage_line = (
        f"{damage_prefix}{damage_target}受到"
        f"{journal._format_damage_units(units)}"
        f"（H={'→'.join(hp_chain)}）"
    )
    journal.log[start:end] = [
        _format_use_action_block(uses),
        damage_line,
        _format_gain_action_block(merged_gain),
    ]
