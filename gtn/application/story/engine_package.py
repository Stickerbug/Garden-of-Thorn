"""Build the browser's rule package from the running server's Python sources."""

from functools import lru_cache
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


_ROOT = Path(__file__).resolve().parents[3]
_RULE_FILES = (
    'gtn/__init__.py',
    'gtn/application/__init__.py',
    'gtn/application/story/__init__.py',
    'gtn/application/story/story_score.py',
    'gtn/content/__init__.py',
    'gtn/rules/__init__.py',
    'gtn/rules/pile_order.py',
    'gtn/rules/story_cards.py',
    'gtn/rules/story_engine.py',
    'gtn/rules/story_effects.py',
    'gtn/rules/story_errors.py',
    'gtn/rules/story_flash.py',
    'gtn/rules/story_journal.py',
    'gtn/rules/story_mode.py',
    'gtn/rules/story_relics.py',
    'gtn/rules/story_verify.py',
)


@lru_cache(maxsize=1)
def story_engine_package() -> tuple[bytes, str]:
    """Return one cacheable, reproducible archive and its content digest."""
    buffer = BytesIO()
    content = sorted(path.relative_to(_ROOT).as_posix() for path in (_ROOT / 'gtn/content/story').glob('*.py'))
    with ZipFile(buffer, 'w') as archive:
        for name in sorted((*_RULE_FILES, *content)):
            archive.writestr(ZipInfo(name), (_ROOT / name).read_bytes(), compress_type=ZIP_DEFLATED)
    data = buffer.getvalue()
    return data, sha256(data).hexdigest()
