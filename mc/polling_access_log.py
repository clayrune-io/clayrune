"""Suppress routine successful polls in Werkzeug's access log (MC-1219)."""

import logging
import re
from urllib.parse import parse_qs


_POLL_PATHS = {
    '/api/background-jobs',
    '/api/session/trigger-type',
    '/api/system/heartbeat',
}
_PROJECT_POLL_PATH = re.compile(r'/api/project/[^/]+/(agent/status|browser/status|test-runs)')

# Werkzeug passes these as separate logging arguments. Recognize its access
# record shape so startup and diagnostic messages pass through untouched.
_ACCESS_FORMAT = re.compile(
    r'(?:[^\s%]|%%)+ - - \[\d{2}/[A-Za-z]{3}/\d{4} \d{2}:\d{2}:\d{2}\] "%s" %s %s\n?'
)
_SUCCESS = re.compile(r'2[0-9]{2}')
_SIZE = re.compile(r'-|[0-9]+')
_GET = re.compile(r'GET (/[^\s?"#\x00-\x1f\x7f]*)(?:\?([^\s"#\x00-\x1f\x7f]*))? HTTP/1\.[01]')


class PollingAccessFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if (getattr(record, 'name', None) != 'werkzeug'
                or getattr(record, 'levelno', None) != logging.INFO):
            return True
        msg = getattr(record, 'msg', None)
        args = getattr(record, 'args', None)
        if not isinstance(msg, str) or not _ACCESS_FORMAT.fullmatch(msg):
            return True
        if type(args) is not tuple or len(args) != 3:
            return True
        line, status, size = args
        if not isinstance(status, str) or not _SUCCESS.fullmatch(status):
            return True
        if type(line) is not str:
            return True
        valid_size = (type(size) is int and size >= 0
                      or isinstance(size, str) and _SIZE.fullmatch(size) is not None)
        if not valid_size:
            return True

        # Werkzeug colors responses such as 204 even though they are successful.
        if line.startswith('\x1b[35m\x1b[1m') and line.endswith('\x1b[0m'):
            line = line.removeprefix('\x1b[35m\x1b[1m').removesuffix('\x1b[0m')
        request = _GET.fullmatch(line)
        if request is None:
            return True
        path, query = request.groups()
        if path in _POLL_PATHS:
            return False
        project_poll = _PROJECT_POLL_PATH.fullmatch(path)
        if project_poll is None:
            return True
        if project_poll[1] == 'test-runs':
            # The same endpoint also serves the full test-run list on demand.
            return parse_qs(query or '', keep_blank_values=True).get('view', [''])[0] != 'poll'
        return False


def install() -> None:
    logger = logging.getLogger('werkzeug')
    if not any(isinstance(existing, PollingAccessFilter) for existing in logger.filters):
        logger.addFilter(PollingAccessFilter())
