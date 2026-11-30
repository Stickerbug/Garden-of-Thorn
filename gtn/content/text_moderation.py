import json
import os
import re
import time
import unicodedata


BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DEFAULT_RULES_PATH = os.path.join(BASE_DIR, 'static', 'data', 'moderation_rules.json')
# 手工维护的高频违禁词（辱骂/色情/政治/广告/非法交易/隐私）。改这个文件即热加载，
# 不需要重新生成 moderation_rules.json，也不需要重启服务。
DEFAULT_MANUAL_PATH = os.path.join(BASE_DIR, 'static', 'data', 'moderation_manual.json')
# 繁体→简体字符映射（只覆盖词库里出现过的字，离线生成，运行期零依赖）。
DEFAULT_T2S_PATH = os.path.join(BASE_DIR, 'static', 'data', 'moderation_t2s.json')

REPORT_CATEGORIES = {
    'chat_message': {'abusive_language', 'sexual_content', 'spam', 'privacy_leak', 'harassment', 'other'},
    'player': {'cheating', 'smurfing', 'boosting', 'stalling', 'inappropriate_name', 'harassment', 'other'},
    'match': {'cheating', 'bug_abuse', 'boosting', 'stalling', 'abnormal_match', 'other'},
    'replay': {'cheating', 'bug_abuse', 'boosting', 'stalling', 'abnormal_match', 'other'},
    'mod': {'malicious_mod', 'stolen_content', 'offensive_content', 'bug_abuse', 'other'},
    'public_issue': {'abusive_language', 'sexual_content', 'spam', 'privacy_leak', 'harassment', 'misleading', 'duplicate', 'other'},
    'public_issue_comment': {'abusive_language', 'sexual_content', 'spam', 'privacy_leak', 'harassment', 'misleading', 'duplicate', 'other'},
}

VALID_REPORT_OBJECT_TYPES = set(REPORT_CATEGORIES)
VALID_REPORT_ACTIONS = {'accept', 'reject', 'abusive'}
VALID_MODERATION_ACTIONS = {'none', 'warn', 'mute', 'ban', 'invalidate_match'}

_RULE_CACHE = None
_RULE_CACHE_MTIME = None
_T2S_TRANSLATION = None
_T2S_CACHE_MTIME = None

ACTION_BY_LEVEL = {
    0: 'allow',
    1: 'allow_log',
    2: 'allow_flag',
    3: 'mask_flag',
    4: 'reject_mute',
}

NICKNAME_BLOCK_LEVEL = 3
GUEST_NICKNAME_BLOCK_LEVEL = 2
NICKNAME_ALWAYS_BLOCK_CATEGORIES = {'sexual', 'political', 'abusive'}

# 2026-10-14：stickerbug 应用户要求移出保留名（用户名本身仍受唯一性保护，
# 无法被注册冒用；仅昵称可使用该词）。phelren/netherdog/eric 仍为保留名。
_RESERVED_LONG_NICKNAMES = ('phelren', 'netherdog')
_RESERVED_NICKNAME_DISPLAY = {
    'phelren': 'Phelren',
    'stickerbug': 'Stickerbug',
    'netherdog': 'NetherDog',
    'eric': 'Eric',
}
_NICKNAME_CHAR_EQUIVALENTS = {
    '0': {'o'},
    '1': {'i', 'l'},
    '2': {'r'},
    '3': {'e'},
    '4': {'a', 'h'},
    '5': {'s'},
    '6': {'b', 'g'},
    '7': {'t'},
    '8': {'b'},
    '9': {'g'},
    'ρ': {'p'},
    'р': {'p'},
    'þ': {'p'},
    'һ': {'h'},
    'н': {'h'},
    'е': {'e'},
    'ε': {'e'},
    'ӏ': {'i', 'l'},
    'і': {'i', 'l'},
    'ι': {'i', 'l'},
    'ł': {'l'},
    'г': {'r'},
    'я': {'r'},
    'ո': {'n'},
    'η': {'n'},
    'п': {'n'},
    'ѕ': {'s'},
    'т': {'t'},
    'τ': {'t'},
    'с': {'c'},
    'κ': {'k'},
    'к': {'k'},
    'в': {'b'},
    'υ': {'u'},
    'ԍ': {'g'},
    'ց': {'g'},
    'ԁ': {'d'},
    'ο': {'o'},
    'о': {'o'},
    'а': {'a'},
    'у': {'y'},
    'х': {'x'},
    'ј': {'j'},
    'ν': {'v'},
    'α': {'a'},
    'ɡ': {'g'},
    'ѐ': {'e'},
    'ё': {'e'},
}
_HOMOGLYPH_TRANSLATION = {
    ord(source): sorted(targets)[0]
    for source, targets in _NICKNAME_CHAR_EQUIVALENTS.items()
    if targets
}
_ERIC_DECORATION_TOKENS = (
    'administrator', 'developer', 'official', 'oficial', 'admin', 'player', 'real',
    'the', 'its', 'iam', 'im', 'dev', 'gtn', 'mr', 'ai', 'bot', 'user',
    'true', 'x', 'v', '官方', '管理员', '管理', '开发者', '开发', '本人', '真的',
)

_CONTROL_RE = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]')
_REPEAT_RE = re.compile(r'(.)\1{2,}')


def _nickname_identity_text(text):
    value = unicodedata.normalize('NFKC', str(text or '')).casefold()
    value = unicodedata.normalize('NFKD', value)
    compact = []
    for ch in value:
        category = unicodedata.category(ch)
        if category.startswith('M') or not ch.isalnum():
            continue
        if compact and compact[-1] == ch:
            continue
        compact.append(ch)
    return ''.join(compact)


def _nickname_chars_equal(actual, expected):
    return actual == expected or expected in _NICKNAME_CHAR_EQUIVALENTS.get(actual, set())


def _nickname_edit_distance(actual, expected, limit=1):
    if abs(len(actual) - len(expected)) > limit:
        return limit + 1
    rows = [[0] * (len(expected) + 1) for _ in range(len(actual) + 1)]
    for i in range(len(actual) + 1):
        rows[i][0] = i
    for j in range(len(expected) + 1):
        rows[0][j] = j
    for i in range(1, len(actual) + 1):
        for j in range(1, len(expected) + 1):
            substitution = 0 if _nickname_chars_equal(actual[i - 1], expected[j - 1]) else 1
            rows[i][j] = min(
                rows[i - 1][j] + 1,
                rows[i][j - 1] + 1,
                rows[i - 1][j - 1] + substitution,
            )
            if (
                i > 1
                and j > 1
                and _nickname_chars_equal(actual[i - 1], expected[j - 2])
                and _nickname_chars_equal(actual[i - 2], expected[j - 1])
            ):
                rows[i][j] = min(rows[i][j], rows[i - 2][j - 2] + 1)
    return rows[-1][-1]


def _matches_long_reserved_nickname(compact, target):
    shortest = max(1, len(target) - 1)
    longest = len(target) + 1
    for start in range(len(compact)):
        for size in range(shortest, longest + 1):
            end = start + size
            if end > len(compact):
                continue
            if _nickname_edit_distance(compact[start:end], target, limit=1) <= 1:
                return True
    return False


def _is_eric_decoration(value):
    if not value:
        return True
    reachable = {0}
    for index in range(len(value) + 1):
        if index not in reachable:
            continue
        if index < len(value) and value[index].isdigit():
            reachable.add(index + 1)
        for token in _ERIC_DECORATION_TOKENS:
            if value.startswith(token, index):
                reachable.add(index + len(token))
    return len(value) in reachable


def _matches_reserved_eric(compact):
    target = 'eric'
    for start in range(max(0, len(compact) - len(target)) + 1):
        end = start + len(target)
        if end > len(compact):
            continue
        segment = compact[start:end]
        if not all(_nickname_chars_equal(ch, target[index]) for index, ch in enumerate(segment)):
            continue
        if _is_eric_decoration(compact[:start]) and _is_eric_decoration(compact[end:]):
            return True
    return False


def match_reserved_nickname(text):
    compact = _nickname_identity_text(text)
    if not compact:
        return None
    for target in _RESERVED_LONG_NICKNAMES:
        if _matches_long_reserved_nickname(compact, target):
            return _RESERVED_NICKNAME_DISPLAY[target]
    if _matches_reserved_eric(compact):
        return _RESERVED_NICKNAME_DISPLAY['eric']
    return None


def normalize_message(text):
    value = str(text or '')
    value = unicodedata.normalize('NFKC', value).casefold()
    value = _CONTROL_RE.sub('', value)
    t2s_table = _t2s_translation()
    if t2s_table:
        value = value.translate(t2s_table)
    if _HOMOGLYPH_TRANSLATION:
        value = value.translate(_HOMOGLYPH_TRANSLATION)
    kept = []
    for ch in value:
        category = unicodedata.category(ch)
        if category[0] in {'P', 'Z'}:
            continue
        kept.append(ch)
    value = ''.join(kept)
    value = _REPEAT_RE.sub(r'\1\1', value)
    return value.strip()


def _t2s_translation():
    """繁体→简体字符表（按 mtime 热加载，文件缺失时退化为不做转换）。"""
    global _T2S_TRANSLATION, _T2S_CACHE_MTIME
    path = os.environ.get('GTN_MODERATION_T2S_PATH', DEFAULT_T2S_PATH)
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        mtime = None
    if _T2S_TRANSLATION is not None and _T2S_CACHE_MTIME == mtime:
        return _T2S_TRANSLATION
    mapping = {}
    if mtime is not None:
        try:
            with open(path, 'r', encoding='utf-8') as handle:
                doc = json.load(handle)
            raw = doc.get('map') if isinstance(doc, dict) else None
            if isinstance(raw, dict):
                mapping = {
                    ord(str(source)): str(target)
                    for source, target in raw.items()
                    if source and target and str(source) != str(target)
                }
        except Exception:
            mapping = {}
    _T2S_TRANSLATION = mapping
    _T2S_CACHE_MTIME = mtime
    return mapping


def _default_rules():
    return {
        'schema_version': 1,
        'actions': ACTION_BY_LEVEL,
        'allowlist': [],
        'rules': [
            {'id': 'xss_tag', 'type': 'regex', 'target': 'raw', 'pattern': r'<\s*/?\s*(script|iframe|object|embed|svg)\b[^>]*>', 'level': 3, 'action': 'mask_flag'},
            {'id': 'xss_js_url', 'type': 'regex', 'target': 'raw', 'pattern': r'javascript\s*:', 'level': 3, 'action': 'mask_flag'},
            {'id': 'phone_privacy', 'type': 'regex', 'target': 'raw', 'pattern': r'(?<!\d)1[3-9]\d{9}(?!\d)', 'level': 3, 'action': 'mask_flag'},
            {'id': 'contact_privacy_hint', 'type': 'regex', 'target': 'raw', 'pattern': r'(qq|vx|微信|手机号)\s*[:：]?\s*[0-9A-Za-z_\-]{5,}', 'level': 2, 'action': 'allow_flag'},
            {'id': 'death_harassment_cn', 'type': 'contains', 'target': 'normalized', 'pattern': '去死', 'level': 3, 'action': 'mask_flag'},
            {'id': 'self_harm_cn', 'type': 'contains', 'target': 'normalized', 'pattern': '自杀', 'level': 2, 'action': 'allow_flag'},
            {'id': 'spam_url', 'type': 'regex', 'target': 'raw', 'pattern': r'(https?://|www\.)\S{8,}', 'level': 2, 'action': 'allow_flag'},
            {'id': 'repeated_chars', 'type': 'regex', 'target': 'raw', 'pattern': r'(.)(\1){9,}', 'level': 1, 'action': 'allow_log'},
        ],
        'reject_rules': [
            {'id': 'massive_mention_spam', 'type': 'regex', 'target': 'raw', 'pattern': r'(@\S+\s*){8,}', 'level': 4, 'action': 'reject_mute'},
        ],
    }


def _load_rules():
    global _RULE_CACHE, _RULE_CACHE_MTIME
    path = os.environ.get('GTN_MODERATION_RULES_PATH', DEFAULT_RULES_PATH)
    manual_path = os.environ.get('GTN_MODERATION_MANUAL_PATH', DEFAULT_MANUAL_PATH)
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        mtime = None
    try:
        manual_mtime = os.path.getmtime(manual_path)
    except OSError:
        manual_mtime = None
    cache_key = (mtime, manual_mtime)
    if _RULE_CACHE is not None and _RULE_CACHE_MTIME == cache_key:
        return _RULE_CACHE
    data = _default_rules()
    if mtime is not None:
        try:
            with open(path, 'r', encoding='utf-8') as handle:
                loaded = json.load(handle)
            if isinstance(loaded, dict):
                data['schema_version'] = loaded.get('schema_version') or data['schema_version']
                data['actions'] = loaded.get('actions') or data['actions']
                data['allowlist'] = list(loaded.get('allowlist') or data.get('allowlist') or [])
                data['rules'] = list(loaded.get('rules') or data['rules'])
                data['reject_rules'] = list(loaded.get('reject_rules') or data.get('reject_rules') or [])
        except Exception:
            pass
    manual_rules = _load_manual_rules(manual_path)
    if manual_rules:
        data['rules'] = list(data.get('rules') or []) + manual_rules
    data['_allowlist_normalized'] = {
        normalize_message(term)
        for term in data.get('allowlist') or []
        if normalize_message(term)
    }
    for rule in list(data.get('rules') or []) + list(data.get('reject_rules') or []):
        if not isinstance(rule, dict):
            continue
        terms = rule.get('terms')
        if isinstance(terms, list):
            rule['_normalized_terms'] = [
                normalize_message(term)
                for term in terms
                if isinstance(term, str) and normalize_message(term)
            ]
    _RULE_CACHE = data
    _RULE_CACHE_MTIME = cache_key
    return data


def _load_manual_rules(path):
    """把手工词表转换成规则（支持 terms 与 regex patterns），文件改了立即生效。"""
    if not path or not os.path.exists(path):
        return []
    try:
        with open(path, 'r', encoding='utf-8') as handle:
            doc = json.load(handle)
    except Exception:
        return []
    categories = doc.get('categories') if isinstance(doc, dict) else None
    if not isinstance(categories, dict):
        return []
    rules = []
    for key, spec in categories.items():
        if not isinstance(spec, dict):
            continue
        category = str(spec.get('category') or 'manual').strip().lower()[:80]
        try:
            level = max(0, min(int(spec.get('level', 3) or 3), 4))
        except (TypeError, ValueError):
            level = 3
        terms = [
            term for term in (spec.get('terms') or [])
            if isinstance(term, str) and term.strip()
        ]
        if terms:
            rules.append({
                'id': f'manual.{key}',
                'category': category,
                'type': 'term_list',
                'target': 'normalized',
                'level': level,
                'action': ACTION_BY_LEVEL.get(level, 'mask_flag'),
                'terms': terms,
                'source': 'GTN manual terms',
            })
        for index, pattern_spec in enumerate(list(spec.get('patterns') or [])):
            if not isinstance(pattern_spec, dict):
                continue
            pattern = str(pattern_spec.get('pattern') or '').strip()
            if not pattern:
                continue
            try:
                pattern_level = max(0, min(int(pattern_spec.get('level', level) or level), 4))
            except (TypeError, ValueError):
                pattern_level = level
            suffix = str(pattern_spec.get('id_suffix') or index).strip()[:40] or str(index)
            rules.append({
                'id': f'manual.{key}.{suffix}',
                'category': category,
                'type': 'regex',
                'target': str(pattern_spec.get('target') or 'raw'),
                'level': pattern_level,
                'action': ACTION_BY_LEVEL.get(pattern_level, 'mask_flag'),
                'pattern': pattern,
                'source': 'GTN manual patterns',
            })
    return rules


def _rule_level(rule):
    try:
        return max(0, min(int(rule.get('level', rule.get('risk', 1)) or 1), 4))
    except (TypeError, ValueError):
        return 1


def _rule_action(rule, level):
    action = str(rule.get('action') or '').strip()
    return action or ACTION_BY_LEVEL.get(level, 'allow_log')


def _rule_target_text(rule, raw_text, normalized_text):
    target = str(rule.get('target') or 'normalized').lower()
    if target in {'raw', 'raw_lower'}:
        return raw_text.casefold()
    return normalized_text


_ASCII_TERM_RE_CACHE = {}


def _is_ascii_term(term):
    """ASCII 词条（英文单词、拼音缩写）要整词匹配，否则会命中更长的英文单词。"""
    text = str(term or '')
    if not text or not text.isascii():
        return False
    return any(ch.isalpha() for ch in text)


def _ascii_term_pattern(term):
    text = str(term or '')
    cached = _ASCII_TERM_RE_CACHE.get(text)
    if cached is not None:
        return cached
    # 容忍常见复数后缀（-s/-es），其余位置不允许紧贴英文字母：
    # 「Stickerbug / superb」不会再命中 "rb"，「Scunthorpe」不会再命中 "cunt"。
    compiled = re.compile(
        r'(?<![A-Za-z])' + re.escape(text) + r'(?:e?s)?(?![A-Za-z])',
        re.IGNORECASE,
    )
    _ASCII_TERM_RE_CACHE[text] = compiled
    return compiled


def _term_in_text(term, text):
    if _is_ascii_term(term):
        return _ascii_term_pattern(term).search(text) is not None
    return bool(term) and term in text


def _rule_matches(rule, raw_text, normalized_text, allowlist):
    pattern = str(rule.get('pattern') or '')
    rtype = str(rule.get('type') or 'contains').lower()
    target_text = _rule_target_text(rule, raw_text, normalized_text)
    if rtype in {'term_list', 'terms'}:
        matched = []
        for term in rule.get('_normalized_terms') or []:
            if term in allowlist:
                continue
            if not _term_in_text(term, normalized_text):
                continue
            matched.append(term)
            if len(matched) >= 8:
                break
        return matched
    if rtype == 'domain_list':
        raw_lower = raw_text.casefold()
        matched = []
        for term in rule.get('terms') or []:
            term = str(term or '').strip().casefold()
            if len(term) >= 4 and term in raw_lower:
                matched.append(term)
                if len(matched) >= 8:
                    break
        return matched
    if not pattern:
        return []
    if rtype == 'regex':
        try:
            return [pattern] if re.search(pattern, target_text, flags=re.IGNORECASE) is not None else []
        except re.error:
            return []
    normalized_pattern = normalize_message(pattern)
    if normalized_pattern in allowlist:
        return []
    return [pattern] if _term_in_text(normalized_pattern, target_text) else []


def _mask_by_rule(text, rule, matched_terms=None):
    pattern = str(rule.get('pattern') or '')
    if str(rule.get('type') or 'contains').lower() == 'regex':
        if not pattern:
            return text
        try:
            return re.sub(pattern, '***', text, flags=re.IGNORECASE)
        except re.error:
            return text
    masked = text
    for term in list(matched_terms or []):
        term_text = str(term)
        if len(term_text) < 2:
            continue
        if _is_ascii_term(term_text):
            masked = _ascii_term_pattern(term_text).sub('***', masked)
            continue
        masked = re.sub(re.escape(term_text), '***', masked, flags=re.IGNORECASE)
    if pattern:
        masked = re.sub(re.escape(pattern), '***', masked, flags=re.IGNORECASE)
    return masked


def check_message_risk(text):
    raw_text = str(text or '')
    normalized = normalize_message(raw_text)
    risk_level = 0
    action = 'allow'
    matched = []
    sanitized = raw_text
    rules_data = _load_rules()
    allowlist = set(rules_data.get('_allowlist_normalized') or set())
    for rule in list(rules_data.get('rules') or []) + list(rules_data.get('reject_rules') or []):
        if not isinstance(rule, dict):
            continue
        matched_terms = _rule_matches(rule, raw_text, normalized, allowlist)
        if not matched_terms:
            continue
        level = _rule_level(rule)
        if level > risk_level:
            risk_level = level
            action = _rule_action(rule, level)
        matched.append({
            'id': str(rule.get('id') or rule.get('pattern') or 'rule')[:120],
            'category': str(rule.get('category') or '').strip().lower()[:80],
            'level': level,
            'action': _rule_action(rule, level),
            'matches': [str(term)[:80] for term in matched_terms[:5]],
        })
        if level >= 3 or rule.get('mask'):
            sanitized = _mask_by_rule(sanitized, rule, matched_terms)
    if risk_level >= 3 and sanitized == raw_text:
        # 繁体/同形字/拼音变体命中的词在原文里找不到对应字形（例如「賤人」对「贱人」），
        # 直接整条打码，避免"标记了却照样发出去"。
        sanitized = '***'
    return {
        'risk_level': risk_level,
        'action': action,
        'matched_rules': matched,
        'sanitized_text': sanitized,
        'normalized_message': normalized,
        'checked_at': int(time.time()),
    }


def check_nickname_risk(text, guest=False):
    """Apply the shared chat rules with stricter, nickname-specific thresholds."""
    result = check_message_risk(text)
    reserved_name = match_reserved_nickname(text)
    if reserved_name:
        result['risk_level'] = max(4, int(result.get('risk_level') or 0))
        result['action'] = 'reject_nickname'
        result['matched_rules'] = list(result.get('matched_rules') or []) + [{
            'id': f'reserved_nickname_{reserved_name.casefold()}',
            'category': 'reserved_identity',
            'level': 4,
            'action': 'reject_nickname',
            'matches': [reserved_name],
        }]
    threshold = GUEST_NICKNAME_BLOCK_LEVEL if guest else NICKNAME_BLOCK_LEVEL
    matched_categories = {
        str(item.get('category') or '').strip().lower()
        for item in result.get('matched_rules') or []
        if isinstance(item, dict)
    }
    blocked = (
        bool(reserved_name)
        or
        int(result.get('risk_level') or 0) >= threshold
        or bool(matched_categories & NICKNAME_ALWAYS_BLOCK_CATEGORIES)
    )
    return {
        **result,
        'blocked': blocked,
        'threshold': threshold,
        'matched_categories': sorted(category for category in matched_categories if category),
        'reserved_name': reserved_name,
    }


def report_category_allowed(object_type, category):
    return str(category or '') in REPORT_CATEGORIES.get(str(object_type or ''), set())
