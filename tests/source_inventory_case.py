"""Report every failing source file from an inventory in one pytest case."""
import pytest


def check_source_inventory(root, paths, violations):
    failures = []
    for path in paths:
        rel = path.relative_to(root).as_posix()
        try:
            text = path.read_text(encoding='utf-8')
        except (OSError, UnicodeError) as exc:
            failures.append(f'{rel}: could not read ({type(exc).__name__})')
            continue
        reasons = violations(text)
        if reasons:
            failures.append(f'{rel}: {", ".join(reasons)}')
    if failures:
        pytest.fail('Source inventory failures:\n' + '\n'.join(failures), pytrace=False)
