"""Read the archived game changelog and its content version."""

import hashlib
import os
import re
from collections.abc import Callable


_DATE_LINE = re.compile(r'^\s*(\d{4}-\d{2}-\d{2})\s*$')


def default_changelog_path(project_dir: str) -> str:
    archive = os.path.join(project_dir, 'docs', 'OLD_CHANGELOGS.txt')
    if os.path.isfile(archive):
        return archive
    return os.path.join(project_dir, 'CHANGELOG.txt')


def read_items(
    path: str, limit: str | int, *, report_error: Callable[[str, str], object],
) -> list[dict[str, str]]:
    try:
        limit = max(1, min(int(limit or 20), 50))
    except (TypeError, ValueError):
        limit = 20
    try:
        with open(path, 'r', encoding='utf-8') as fh:
            lines = fh.read().splitlines()
    except FileNotFoundError:
        return []
    except OSError as exc:
        report_error('error', f'changelog_read_failed path={path} error={exc}')
        return []

    items = []
    current = None
    body = []
    for line in lines:
        match = _DATE_LINE.match(line)
        if match:
            if current:
                content = '\n'.join(body).strip()
                if content:
                    items.append({'date': current, 'content': content})
            current = match.group(1)
            body = []
            continue
        if current:
            body.append(line.rstrip())
    if current:
        content = '\n'.join(body).strip()
        if content:
            items.append({'date': current, 'content': content})

    items.sort(key=lambda item: item.get('date', ''), reverse=True)
    return items[:limit]


def content_version(path: str) -> str:
    try:
        with open(path, 'rb') as fh:
            return hashlib.sha256(fh.read()).hexdigest()[:20]
    except (OSError, ValueError):
        return ''
