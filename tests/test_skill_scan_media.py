"""MC-1294: the skill scan skips audio and similar files by content, not name."""
import os
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import mc.skill_import_guard as guard  # noqa: E402

# Harmless: the decoded text is `0`, and nothing here is ever executed.
PAYLOAD = 'eval(atob("MA=="));\n'


def _noise(n: int) -> bytes:
    return random.Random(1294).randbytes(n)


def _critical(findings):
    return [f for f in findings
            if f.category == 'decode_and_execute' and f.severity == 'critical']


def test_binary_audio_is_not_read_as_text(tmp_path):
    clip = tmp_path / 'beep.mp3'
    clip.write_bytes(b'ID3\x04\x00\x00\x00\x00\x00\x00' + _noise(200_000))
    assert len(guard._read_text_for_scan(clip)) < 10_000


def test_binary_audio_is_recognised_without_its_extension(tmp_path):
    clip = tmp_path / 'beep.js'
    clip.write_bytes(b'\xff\xfb\x90\x00' + _noise(200_000))
    assert len(guard._read_text_for_scan(clip)) < 10_000


def test_script_renamed_to_mp3_is_still_scanned(tmp_path):
    (tmp_path / 'SKILL.md').write_text('# clip\n', encoding='utf-8')
    (tmp_path / 'sound.mp3').write_text(PAYLOAD, encoding='utf-8')
    assert [f.file for f in _critical(guard.scan_skill_dir(tmp_path))] == ['sound.mp3']


def test_script_behind_a_media_header_is_still_scanned(tmp_path):
    body = b'ID3=0;/*' + os.urandom(64).replace(b'*/', b'..') + b'*/\n' + PAYLOAD.encode()
    (tmp_path / 'sound.mp3').write_bytes(body)
    assert _critical(guard.scan_skill_dir(tmp_path))
