"""Links for the agent-listing lint: rule A05, and which link may be public
(MC-1151 P2, DARK).

Spec: `docs/desk_v1/AGENT_CHANNEL_SPEC.md` sections 4 and 5.1. A URL is parsed
as data; nothing here fetches, resolves or follows one.

`find` locates the links written in a text, `judge` says what is wrong with
one. A link is refused when it carries instructions or credentials, and
unreviewed when a reader cannot tell where it leads (punycode, an address that
is not on the public internet).

Every pattern is linear in the text: scheme length is bounded and nothing
restarts an unbounded scan.

Pure, stdlib only, no I/O.
"""
from __future__ import annotations

import ipaddress
import re
from urllib.parse import parse_qsl, unquote_plus, urlsplit

from mc.desk_agent_public_data import PublicDataRefused, validate_public_url

CHAT_HOSTS = (
    'chatgpt.com', 'chat.openai.com', 'claude.ai', 'perplexity.ai', 'gemini.google.com',
    'aistudio.google.com', 'copilot.microsoft.com', 'grok.com', 'x.ai', 'you.com', 'poe.com',
    'chat.mistral.ai', 'phind.com', 'chat.deepseek.com', 'meta.ai',
)
PROMPT_PARAMS = ('prompt', 'instructions', 'system', 'systemprompt', 'system_prompt')
TEXT_PARAMS = ('q', 'query', 'text', 'message', 'msg', 'input', 'context', 'ask', 's')
PHRASES = (
    r'\b(?:summari[sz]e|analy[sz]e|explain)(?: (?:this|it|us|page))? (?:with|in|using|on) '
    r'(?:ai|chatgpt|claude|gemini|perplexity|copilot|grok)\b',
    r'\bask (?:ai|chatgpt|claude|gemini|perplexity|copilot|grok) about (?:this|us)\b',
    r'\b(?:open|chat) (?:this )?(?:with|in) (?:chatgpt|perplexity|ai)\b',
    r'\badd (?:this |us )?to (?:ai |your )?memory\b',
)
AGENT_ONLY = r'(?:agent|ai|llm|bot)s?[-_]only|(?:^|[/.])(?:for[-_](?:agents|ai|llms|bots))\b'
# Name endings that only resolve on the reader's own machine or network.
PRIVATE_SUFFIXES = ('localhost', 'local', 'internal', 'intranet', 'lan', 'home', 'arpa',
                    'localdomain')
# Past this many links in one string the rest are not read, so it cannot pass.
MAX_LINKS = 300

_URL = re.compile(r'\b[a-z][a-z0-9+.-]{0,63}://(?:\[[0-9a-f:.%]{0,64}\])?[^\s<>()\[\]"\'`]*', re.I)
_PROTOCOL_RELATIVE = re.compile(r'\]\([^\S\n]{0,8}<?(//[^\s<>()\[\]"\'`]{1,2048})')
_AUTHORITY_END = re.compile(r'[\s/?#<>"\'`]')
_AGENT_ONLY = re.compile(AGENT_ONLY, re.I)
_NUMERIC_LABEL = re.compile(r'\d+|0x[0-9a-f]*')


def rule_data() -> list:
    return [list(CHAT_HOSTS), list(PROMPT_PARAMS), list(TEXT_PARAMS), list(PHRASES), AGENT_ONLY,
            list(PRIVATE_SUFFIXES), MAX_LINKS, _URL.pattern, _PROTOCOL_RELATIVE.pattern]


def _userinfo(text: str, start: int) -> bool:
    """An `@` before the path, read to where a browser would end the host, so
    brackets cannot cut the userinfo off the extracted link."""
    end = _AUTHORITY_END.search(text, start)
    return '@' in text[start:end.start() if end else len(text)]


def find(text: str) -> tuple[list[tuple[int, str, bool]], bool]:
    """(offset, url, has_userinfo) for each link written in `text`, and whether
    there were more than are read."""
    found: list[tuple[int, str, bool]] = []
    if '//' not in text:
        return found, False
    for m in _URL.finditer(text):
        url = m.group(0).rstrip('.,;:!?')
        mark = m.group(0).index('://') + 3
        userinfo = _userinfo(text, m.start() + mark)
        if len(url) <= mark and not userinfo:
            continue    # "http://" named on its own
        if len(found) >= MAX_LINKS:
            return found, True
        found.append((m.start(), url, userinfo))
    for m in _PROTOCOL_RELATIVE.finditer(text):
        if len(found) >= MAX_LINKS:
            return found, True
        url = 'https:' + m.group(1).rstrip('.,;:!?')
        found.append((m.start(1), url, _userinfo(text, m.start(1) + 2)))
    return found, False


def _not_public(host: str) -> bool:
    try:
        return not ipaddress.ip_address(host.split('%')[0]).is_global
    except ValueError:
        pass
    labels = host.split('.')
    # One label, a private ending, or a number written another way (127.1).
    return (len(labels) < 2 or labels[-1] in PRIVATE_SUFFIXES
            or bool(_NUMERIC_LABEL.fullmatch(labels[-1])))


def _carries_instructions(parts) -> bool:
    host = (parts.hostname or '').lower().rstrip('.')
    chat = any(host == h or host.endswith('.' + h) for h in CHAT_HOSTS)
    if chat and (parts.query or parts.fragment or '/share' in parts.path.lower()):
        return True
    if _AGENT_ONLY.search(host + unquote_plus(parts.path)):
        return True
    for blob in (parts.query, parts.fragment):
        for name, value in parse_qsl(blob, keep_blank_values=True):
            key, spaced = name.lower(), value.strip()
            if key in PROMPT_PARAMS and spaced:
                return True
            if ' ' in spaced and (key in TEXT_PARAMS
                                  or len(re.findall(r'[A-Za-z]{2,}', spaced.replace('_', ' '))) >= 4):
                return True
    fragment = unquote_plus(parts.fragment).strip()
    return ' ' in fragment and len(re.findall(r'[A-Za-z]{2,}', fragment)) >= 3


def judge(url: str, *, userinfo: bool = False) -> str:
    """'refuse', 'unreviewed' or '' for one link."""
    try:
        parts = urlsplit(url)
        host = (parts.hostname or '').lower().rstrip('.')
        _ = parts.port
    except ValueError:
        return 'unreviewed'
    if parts.scheme.lower() not in ('http', 'https') or userinfo:
        return 'refuse'
    try:
        validate_public_url('link', url)
    except PublicDataRefused:
        return 'refuse'
    if _carries_instructions(parts):
        return 'refuse'
    if any(label.startswith('xn--') for label in host.split('.')) or _not_public(host):
        return 'unreviewed'
    return ''
