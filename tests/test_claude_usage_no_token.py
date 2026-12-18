"""Claude subscription authentication belongs to the official CLI."""

import re
from pathlib import Path


def test_clayrune_does_not_access_claude_subscription_credentials():
    root = Path(__file__).resolve().parents[1]
    indicators = re.compile(
        r'\.credentials\.json|Claude Code-credentials|claudeAiOauth|/api/oauth/usage',
        re.IGNORECASE,
    )
    sources = [root / 'server.py']
    for directory in ('mc', 'tools'):
        sources.extend(path for path in (root / directory).rglob('*.py')
                       if 'node_modules' not in path.parts)
    offenders = []
    for path in sources:
        for line in path.read_text(encoding='utf-8').splitlines():
            if (path.name == 'claude_usage_source.py'
                    and line.strip() == "if path.name.casefold() == '.credentials.json':"):
                continue  # The optional runner reader rejects this path before opening it.
            if indicators.search(line):
                offenders.append(str(path.relative_to(root)))
                break
    assert not offenders, offenders
