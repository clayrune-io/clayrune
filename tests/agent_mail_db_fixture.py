"""Copy initialized mail databases without sharing mutable test state."""
from functools import cache
from pathlib import Path
from tempfile import TemporaryDirectory

from mc.agent_mail_factory import GuardedMailStore
from mc.agent_mail_pull_schema import initialize
from mc.agent_mail_store import MailStore

_CONTRACT = Path(__file__).resolve().parents[1] / 'docs' / 'AGENT_MAIL_PULL_CONTRACT.md'


def _closed_database_image(path):
    # All fixture connections must have closed and checkpointed their writes.
    assert not Path(f'{path}-wal').exists(), path
    return path.read_bytes()


def _write_database_image(path, image):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('xb') as db_file:
        db_file.write(image)


@cache
def _receiver_image(registration, token, now, expires_at):
    with TemporaryDirectory(prefix='mail_receiver_seed_') as folder:
        path = Path(folder) / 'mail.sqlite3'
        store = MailStore(path, clock=lambda: now)
        initialize(store)
        store.register(registration)
        store.bind_thread(registration, token, 'project', 'session', expires_at=expires_at)
        return _closed_database_image(path)


def receiver_store(path, *, clock, registration, token, expires_at):
    image = _receiver_image(registration, token, clock(), expires_at)
    _write_database_image(path, image)
    return MailStore(path, clock=clock)


@cache
def _signup_image():
    # Build from the frozen contract independently of the runtime migration.
    section = _CONTRACT.read_text(encoding='utf-8').split('## 9. NEW local schema:', 1)[1]
    sql = section.split('```sql\n', 1)[1].split('```', 1)[0]
    with TemporaryDirectory(prefix='mail_signup_seed_') as folder:
        path = Path(folder) / 'mail.sqlite3'
        store = GuardedMailStore(path, creating=True)
        with store._tx() as db:
            # executescript would implicitly commit this explicit transaction.
            for statement in sql.split(';'):
                if statement.strip():
                    db.execute(statement)
        return _closed_database_image(path)


def signup_store(path):
    _write_database_image(path, _signup_image())
    return GuardedMailStore(path)
