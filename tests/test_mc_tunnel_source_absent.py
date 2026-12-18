"""The tunnel source is private. Only mc_tunnel/bin/ (third-party cloudflared
notes and licence) may be tracked in this public repository."""
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_only_the_cloudflared_folder_is_tracked():
    out = subprocess.run(['git', 'ls-files', 'mc_tunnel'], cwd=ROOT, check=True,
                         capture_output=True, text=True, timeout=30).stdout
    assert sorted(out.split()) == [
        'mc_tunnel/bin/README.md', 'mc_tunnel/bin/cloudflared-LICENSE.txt']
