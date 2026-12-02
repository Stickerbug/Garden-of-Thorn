"""Atomically replace a Mod archive produced by an offline maintenance tool."""

from collections.abc import Iterable
import os
from pathlib import Path
import tempfile
import zipfile


def write_gtnmod(path: Path, members: Iterable[tuple[str, bytes]]) -> None:
    handle, temp_name = tempfile.mkstemp(suffix=".gtnmod", dir=path.parent)
    os.close(handle)
    temp_path = Path(temp_name)
    try:
        with zipfile.ZipFile(temp_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
            for name, content in members:
                archive.writestr(name, content)
        os.replace(temp_path, path)
    finally:
        temp_path.unlink(missing_ok=True)
