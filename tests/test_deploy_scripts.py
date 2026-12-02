import os
import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.skipif(os.name == 'nt' or shutil.which('bash') is None, reason='bash -n requires Linux bash')
def test_healthcheck_shell_syntax():
    script = Path(__file__).resolve().parents[1] / 'scripts' / 'gtn_healthcheck.sh'
    result = subprocess.run(['bash', '-n', str(script)], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
