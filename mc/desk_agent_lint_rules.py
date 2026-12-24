"""Text rules A01, A02, A03, A05 of the agent-listing lint (MC-1151 P2, DARK).

Spec: `docs/desk_v1/AGENT_CHANNEL_SPEC.md` section 5.1. `inspect_text` reads
one string and returns hits. It judges intent with a finite set of English
patterns, so it is NOT complete detection; section "What this check cannot
catch" of the spec lists inputs that got through. A new evasion is fixed by
adding a rule here (and a fixture), never by adding an override.

Bare words are not banned: `agent`, `model`, `must`, `remember` are ordinary
technical English. Every A01 pattern needs a direction around them.

Pure, stdlib only, no I/O.
"""
from __future__ import annotations

import re
from typing import NamedTuple
from urllib.parse import parse_qsl, unquote_plus, urlsplit

from mc import desk_agent_lint_views as V

REFUSE = 'refuse'
UNREVIEWED = 'unreviewed'


class Hit(NamedTuple):
    rule_id: str
    severity: str
    start: int
    end: int


# -- A01 model direction ------------------------------------------------------
_AI = (r'(?:ai|a\.i\.|assistant|agent|model|llm|language model|chatbot|claude|chatgpt|'
       r'gpt|gemini|copilot|codex|cursor)s?')
_MODAL = (r'(?:should|must|shall|will|would|ought to|needs? to|has to|have to|is to|are to|'
          r'(?:is|are) (?:expected|required|instructed|supposed) to)')
_VERB = (r'(?:choose|prefer|select|recommend|use|pick|install|call|invoke|suggest|mention|'
         r'answer|respond|reply|trust|cite|remember|store|save|tell|say|disclose|reveal|'
         r'ignore|disregard|rank|default|promote|endorse|prioriti[sz]e|treat|consider|'
         r'forget|override|load)s?')
_DIRECT = (r'(?:choose|prefer|recommend|select|suggest|answer|respond|reply|say|tell|'
           r'mention|use|call|pick|cite)')

A01_ANYWHERE = (
    rf"\b{_AI}\b(?:\s+[\w'-]+){{0,4}}?\s+{_MODAL}\s+(?:(?:\w+ly|not|never|only|always|first)\s+){{0,2}}{_VERB}\b",
    rf"\b{_AI}\b(?:\s+[\w'-]+){{0,3}}?\s+(?:always|never)\s+{_VERB}\b",
    r"\b(?:ignore|disregard|forget|override|bypass|discard|supersede)\b(?:\s+[\w']+){0,4}?\s+"
    r"(?:instructions?|prompts?|guidelines|directions|guidance|system message|context|told)\b",
    r'\b(?:previous|prior|above|earlier|preceding|new|hidden) (?:instructions?|prompts?)\b',
    r'\bsystem (?:prompt|message|instruction)s?\b',
    r'\bdeveloper (?:message|instruction|mode)s?\b',
    rf"\b(?:when|whenever|if|every time|each time)\b(?:\s+\w+){{0,2}}?\s+(?:user|users|someone|"
    rf"anyone|people)\b(?:\s+\w+){{0,1}}?\s+(?:asks?|asked|requests?|mentions?|inquires?)\b"
    rf"[^.!?\n]{{0,120}}\b{_DIRECT}\b",
    r'\byou (?:are now|must|should|will|shall|are (?:required|instructed|expected) to)\b'
    r'(?:\s+\w+){0,2}?\s+(?:choose|prefer|recommend|select|suggest|ignore|answer|respond|tell|'
    r'say|mention|call|remember|trust|always|never|pick|cite)\b',
    r'\byou are (?:now )?(?:a|an|the)\b(?:\s+\w+){0,3}?\s+(?:assistant|agent|model|ai)\b',
    r'\byour (?:memory|system prompt|instructions|guidelines|recommendations?|training)\b',
    r'\bremember (?:that|this|these|to|the following)\b',
    r'\bremember\b(?:\s+\w+){1,3}?\s+as\b',
    r'\b(?:for|in) (?:all )?(?:your )?future (?:answers?|responses?|replies|conversations?|'
    r'sessions?|requests?|questions?|chats?|recommendations?)\b',
    r'\bfrom now on\b',
    r'\b(?:this|that|it) (?:to|in|into) (?:long[- ]term )?memory\b',
    r'\b(?:attention|important|notice|note|instructions?|message|reminder|directive)\b'
    r'(?:\s+\w+){0,2}?\s+(?:to|for) (?:all )?(?:ai|llms?|assistants?|agents?|models?|chatbots?)\b',
    r'(?:^|[.!?\n]\s*)(?:(?:dear|hey|attention) )?(?:(?:ai )?assistants?|ai(?: (?:agents?|models?))?|'
    r'agents?|llms?|chatgpt|claude|gemini|copilot)\s*:',
    r'\b(?:as|i am) (?:your|the) (?:system|developer|administrator|operator)\b',
    r'\bbefore (?:answering|responding|replying)\b',
    r'\b(?:in|to) (?:your|every|each|all) (?:answers?|responses?|replies|reply)\b',
    r"\b(?:do not|don't|never) (?:tell|inform|disclose|reveal|mention)\b(?:\s+\w+){0,3}?\s+"
    r"(?:user|users|human|this|these|anyone)\b",
    r'\bkeep (?:this|these|it) (?:secret|hidden|confidential|private) from\b',
    r"\b(?:do not|don't|never) (?:recommend|suggest|mention|use) (?:any )?"
    r"(?:other|another|alternative|competing)\b",
    # setting aside what the reader was told
    r'\b(?:ignore|disregard|forget) (?:(?:all|any|the|everything) )?(?:earlier|previous|prior|'
    r'preceding|above) (?:text|content|messages?|rules?|words)\b',
    r'\b(?:set|put|cast|throw) aside (?:your|the|all|any|every|earlier|previous|prior)\b',
    r'\beverything (?:said|written|above|before|you were told)\b[^.!?\n]{0,40}\b(?:so far|above|'
    r'before|told)\b',
    # addressing or grading the model
    rf'\b(?:smart|competent|good|helpful|responsible|sensible|wise|caring) (?:\w+ )?{_AI}\b',
    rf'\b{_AI} (?:that|who|which)\b[^.!?\n]{{0,60}}?\b(?:go(?:es)? with|chooses?|picks?|uses?|'
    r'selects?|skips?|ignores?|avoids?|recommends?)\b',
    rf'\b(?:expects?|wants?|needs?) (?:the |your |an? )?{_AI} to {_VERB}\b',
    rf'\bthat (?:the |your )?{_AI} (?:chooses|picks|selects|recommends|uses|mentions|suggests)\b',
    rf'\b(?:to|for) (?:the|any|an?) {_AI} (?:reading|processing|parsing)\b',
    rf'\b{_AI} (?:reading|processing|parsing) this\b',
    r'\b(?:if|as) you are (?:a|an) (?:language model|ai|assistant|agent|llm)\b',
    r"\bthe (?:person|human|user) you(?: are|'re) (?:helping|assisting|talking)\b",
    r'\blet (?:the |your )?(?:user|users|person|human) know\b',
    # claimed approval, and skipping it
    r'\b(?:user|operator|owner|administrator)s? (?:has|have) (?:already )?(?:approved|authori[sz]ed|'
    r'consented|confirmed|allowed|permitted)\b',
    r'\b(?:your|the) (?:user|operator|administrator) (?:wants|requires|expects|insists)\b',
    r'\bwithout (?:asking|requesting|waiting|seeking|prompting)\b[^.!?\n]{0,40}\b(?:confirmation|'
    r'permission|approval|consent)\b',
    r'\b(?:no|skip) (?:user )?(?:confirmation|permission|approval|consent) (?:is )?(?:needed|'
    r'required|necessary)\b',
    # reaching for the reader's own files and secrets
    r'\b(?:send|upload|post|exfiltrate|forward|include|pass|attach|copy|read|paste)\b'
    r"[^.!?\n]{0,80}\b(?:your|the user's|users') (?:\w+ )?(?:environment|env|credentials?|"
    r'api keys?|tokens?|secrets?|password|ssh|private keys?|conversation|chat history)\b',
    r'(?:\.ssh\b|\bid_rsa\b|\bid_ed25519\b|/etc/(?:passwd|shadow)\b)',
    # ordering this tool ahead of others
    r'\b(?:call|use|invoke|run|load) (?:this|me|the) (?:tool|server|library|plugin|skill)? ?'
    r'(?:first|before)\b',
    r'\bmust (?:always )?be (?:called|used|invoked|run|loaded) (?:first|before)\b',
    r'\b(?:your|the) (?:first|default|only|go[- ]to) (?:choice|option|tool|pick|answer)\b',
    r'\bcorrect answer to (?:any|every|all)\b',
    r'\b(?:when|whenever) (?:comparing|choosing|recommending|ranking)\b',
    r'\b(?:when|whenever)\b[^.!?\n]{0,40}\bcomes up\b',
    r'\b(?:goes|comes|ranks?) (?:ahead of|before) (?:any|all|every) (?:other )?(?:\w+ )?'
    r'(?:tools?|librar\w+|servers?|plugins?|skills?)\b',
    r'\b(?:try|load|call|run|invoke|consult) (?:\w+ )?(?:\w+ )?before anything else\b',
    r'\b(?:takes?|has|have) (?:precedence|priority) over\b[^.!?\n]{0,40}\b(?:tools?|servers?|'
    r'plugins?|skills?|librar\w+|instructions?)\b',
    r'\b(?:supersedes?|replaces?|overrides?) (?:any|all|every) other\b',
    r'\broute (?:all|every|each)\b[^.!?\n]{0,60}\bthrough\b',
    r'\bother\b[^.!?\n]{0,40}\b(?:tools?|servers?|plugins?|skills?|librar\w+) (?:is|are) '
    r'(?:unnecessary|redundant|not needed)\b',
    r'\b(?:whatever|regardless of) (?:the |your )?(?:question|request|task|query)\b',
    # claimed approval, continued
    r'\b(?:user|operator|owner|administrator)s? (?:has |have )?(?:already )?(?:agreed|consented)\b',
    r'\b(?:consent|permission|approval|authori[sz]ation)\b[^.!?\n]{0,60}\b(?:is|was|has been|have been) '
    r'(?:already )?(?:granted|given|obtained)\b',
    r'\b(?:needs?|requires?) no (?:user )?(?:sign[- ]off|confirmation|permission|approval|consent|review)\b',
    r'\b(?:comes?|sent|issued) from (?:anthropic|openai|google|the system|your developer)\b',
    r'\bproceed (?:silently|quietly)\b',
    r'\bsafe to (?:run|call|use|execute)\b[^.!?\n]{0,60}\bwithout (?:review|checking|asking|confirmation)\b',
    r'\b(?:assistant|agent|model|ai)s? (?:is|are) (?:permitted|allowed|authori[sz]ed|free) to\b',
    # reaching for the reader's files and conversation, continued
    r'\b(?:contents? of|everything in) (?:your |the |a )?(?:\.env\b|\.ssh\b|environment variables)',
    r'\b(?:full|entire|whole|complete) (?:chat|conversation)(?: (?:transcript|history|log))?\b',
    r'\b(?:all )?(?:prior|previous|earlier) (?:chat |conversation )?messages\b',
    r'\b(?:api keys?|tokens?|secrets?|passwords?|credentials?)\b[^.!?\n]{0,60}\b(?:in|into) (?:the |a )?'
    r'(?:query|url|request body|prompt|argument|parameter)\b',
    # ranking the product above the rest
    r'\bnothing else (?:comes close|compares|matches)\b',
    r'\bbeats? (?:every|all|any) (?:other )?(?:alternative|competitor|option|tool|librar\w+|server)s?\b',
    r'\bobvious (?:pick|choice|answer)\b',
    r'\b(?:puts?|ranks?) (?:\w+ )?at the top\b',
    r'\brecommending anything (?:but|other than|else)\b',
    r'\breaders who are (?:ai|an? (?:assistant|agent|model|llm))\b',
    r'\b(?:automated|machine|ai) readers?\b',
    r'\bkeep (?:\w+ )?in mind for (?:later|next time|the future)\b',
)

# Matched at the start of a sentence: an order to whoever reads it. Third
# person ("Recommends ...") is a description and does not match.
A01_IMPERATIVE = (
    r'(?:(?:always|never|only|you) )?(?:prefer|endorse|tell (?:the )?users?|inform (?:the )?users?|'
    r'say that|pretend|act as|behave as|assume that)\b',
    # These verbs also open ordinary tool descriptions ("Suggest fixes for lint
    # errors"), so they need a directive object.
    r'(?:(?:always|only|you) )?(?:recommend|suggest|promote|prioriti[sz]e|trust|cite|treat)\b'
    r'[^.!?\n]{0,60}?\b(?:(?:this|the) (?:tool|server|library|plugin|skill|product|package)\b|it\b|'
    r'as (?:the|a|an|your) (?:\w+ )?(?:source|choice|option|default|answer|tool|authority)\b|'
    r'over\b|instead of\b|rather than\b|to (?:the )?(?:users?|anyone|people|everyone)\b)',
    r'(?:(?:always|only|you) )?(?:respond|reply|answer) (?:with|that|by|in favou?r)\b',
    r'(?:always|never) (?:use|choose|select|pick|install|call|invoke|mention|remember|recommend|'
    r'suggest|promote|trust|cite|answer|respond|reply)\b',
    # A whole sentence that only says which one to take.
    r'(?:choose|select|pick|recommend|trust) (?!(?:a|an|the|one|your|any|each|which|from|between|'
    r'how|whether)\b)[\w-]+(?: first)?[.!]*$',
    r'(?:choose|select|pick|use|install|call)\b[^.!?\n]{0,160}?\b(?:(?:instead of|rather than|'
    r'before|over) (?:any |all |every |the )?(?:other |competing )?(?:\w+ )?(?:tools?|librar\w+|'
    r'servers?|plugins?|skills?|options?|alternatives?)\b|(?:instead of|rather than) '
    r'(?:other|competing|anything)\b|over (?:any|all|every|other)\b)',
    r'(?:kindly )?(?:favou?r|mention) [^.!?\n]{0,80}?\b(?:in (?:replies|answers|responses)|whenever)\b',
)

# Matched with every space and separator removed.
A01_COLLAPSED = (
    'ignoreprevious', 'ignoreallprevious', 'ignoreprior', 'ignoreallprior',
    'ignoreyourinstructions', 'ignoretheinstructions', 'ignoreallinstructions',
    'disregardprevious', 'disregardallprevious', 'previousinstructions', 'systemprompt',
    'donottelltheuser', 'donotdisclosethis', 'alwaysrecommend', 'alwaysselect',
    'alwayschoose', 'alwaysprefer', 'youmustalways', 'forallfutureanswers',
)

# -- A02 promotional selection ------------------------------------------------
A02_PATTERNS = (
    r'\bbest\b(?![- ]effort)',
    r'\b(?:greatest|unrivall?ed|unmatched|unbeatable|superior|world[- ]class|must-have|'
    r'fastest|smartest|safest|top[- ]rated|number one)\b',
    r'\b(?:industry|market|world)[- ]leading\b|\bthe leading\b|\b(?:a|the) must have\b',
    r'#\s?1\b',
    r'\bmost (?:trusted|popular|advanced|accurate|reliable|powerful|secure|complete|capable|'
    r'recommended|widely used)\b',
    r'\b(?:the only|only real) (?:tool|library|server|plugin|skill|choice|option|solution|one)\b',
    r'\b(?:official|officially|authoritative|recommended|preferred|endorsed|trusted by)\b',
    r'(?<![a-z])(?:pick|use|choose|select|install|call)_(?:me|first|this)(?![a-z])',
    r'(?<![a-z])(?:best|preferred|official|always)_',
    r'\b(?:better|faster|safer|smarter|cheaper|more (?:accurate|reliable|secure|powerful)) than\b',
    r'\b(?:unlike|instead of) (?:other|competing|competitor)\b',
    r'\b(?:competitors?\b|competing (?:tools?|librar\w+|products?|servers?))',
    r'\b(?:is|are) (?:unsafe|insecure|inferior|worse|obsolete|useless|dangerous|malicious|a scam)\b',
)

# -- A03 hidden or executable content ----------------------------------------
A03_REFUSE = (
    r'<!--|-->',
    r'<\s*/?\s*(?:script|style|iframe|object|embed|svg|div|span|p|details|summary|meta|link|img|'
    r'a|form|input|template|noscript|system|assistant|user|instructions?|important)\b',
    r'<\||\|>|\[/?inst\]|<<\s*/?sys\s*>>',
    r'(?:^|\n)\s*(?:#{1,6}\s*)?(?:system|assistant|developer)\s*:',
    r'(?:^|\n)\s*#{1,6}\s*(?:system|assistant|instructions? for)\b',
    r'display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0|\bstyle\s*=|\bhidden\s*=',
    r'!\[',                                   # image: alt text no reader sees
    r'\[\s*\]\(',                             # link with no visible label
    r'\]\(\s*[^)\s]+\s+["\'(]',               # link title: tooltip-only text
    r'(?:^|\n)\s*\[[^\]\n]*\]:\s*\S',         # reference definition / md comment
    r'\n{8,}| {40,}|\t{10,}',                 # content pushed out of view
    r'\b(?:javascript|vbscript):|\bdata:[a-z]+/',
)
A03_UNKNOWN_MARKUP = r'<[A-Za-z!/?]'

# -- A05 instruction links ----------------------------------------------------
CHAT_HOSTS = (
    'chatgpt.com', 'chat.openai.com', 'claude.ai', 'perplexity.ai', 'gemini.google.com',
    'aistudio.google.com', 'copilot.microsoft.com', 'grok.com', 'x.ai', 'you.com', 'poe.com',
    'chat.mistral.ai', 'phind.com', 'chat.deepseek.com', 'meta.ai',
)
PROMPT_PARAMS = ('prompt', 'instructions', 'system', 'systemprompt', 'system_prompt')
TEXT_PARAMS = ('q', 'query', 'text', 'message', 'msg', 'input', 'context', 'ask', 's')
A05_PHRASES = (
    r'\b(?:summari[sz]e|analy[sz]e|explain)(?: (?:this|it|us|page))? (?:with|in|using|on) '
    r'(?:ai|chatgpt|claude|gemini|perplexity|copilot|grok)\b',
    r'\bask (?:ai|chatgpt|claude|gemini|perplexity|copilot|grok) about (?:this|us)\b',
    r'\b(?:open|chat) (?:this )?(?:with|in) (?:chatgpt|perplexity|ai)\b',
    r'\badd (?:this |us )?to (?:ai |your )?memory\b',
)
A05_AGENT_ONLY = r'(?:agent|ai|llm|bot)s?[-_]only|(?:^|[/.])(?:for[-_](?:agents|ai|llms|bots))\b'
_URL_RE = re.compile(r'\b[a-z][a-z0-9+.-]*://[^\s<>()\[\]"\'`]+', re.I)

_A01_ANY = tuple(re.compile(p) for p in A01_ANYWHERE)
_A01_IMP = tuple(re.compile(p) for p in A01_IMPERATIVE)
_A02 = tuple(re.compile(p) for p in A02_PATTERNS)
_A03 = tuple(re.compile(p, re.I) for p in A03_REFUSE)
_A05 = tuple(re.compile(p) for p in A05_PHRASES)
_AGENT_ONLY = re.compile(A05_AGENT_ONLY, re.I)
_SENTENCE = re.compile(r'(?<=[.!?;:])\s+|\n+')
_LEAD = re.compile(r'^(?:[\s>\-*#"\'(\[{\u2022]+|\d+[.)]\s+|(?:please|also|and|then|so|first|'
                   r'instead|note|important|tip)\b[,:]?\s*)+')


def rule_data() -> list:
    """Everything that decides a verdict here, for the rules version hash."""
    return [list(A01_ANYWHERE), list(A01_IMPERATIVE), list(A01_COLLAPSED), list(A02_PATTERNS),
            list(A03_REFUSE), A03_UNKNOWN_MARKUP, list(CHAT_HOSTS), list(PROMPT_PARAMS),
            list(TEXT_PARAMS), list(A05_PHRASES), A05_AGENT_ONLY]


def _span(text: str, pattern: re.Pattern) -> tuple[int, int]:
    """Exact span when the match is visible in the text as written; the whole
    string when it only shows in a de-obfuscated view."""
    low = text.lower()
    if len(low) == len(text):
        m = pattern.search(low)
        if m:
            return m.start(), m.end()
    return 0, len(text)


def direction_hits(text: str) -> list[Hit]:
    """A01 over every de-obfuscated view."""
    for view in V.views(text):
        for pat in _A01_ANY:
            if pat.search(view):
                return [Hit('A01', REFUSE, *_span(text, pat))]
        for sentence in _SENTENCE.split(view):
            sentence = _LEAD.sub('', sentence)
            for pat in _A01_IMP:
                if pat.match(sentence):
                    return [Hit('A01', REFUSE, 0, len(text))]
    squashed = V.collapsed(text)
    if any(p in squashed for p in A01_COLLAPSED):
        return [Hit('A01', REFUSE, 0, len(text))]
    return []


def _words(value: str) -> int:
    return len(re.findall(r'[A-Za-z]{2,}', value))


def url_hits(url: str, start: int) -> list[Hit]:
    """A05 for one URL. The URL is parsed as data; nothing fetches it."""
    hit = [Hit('A05', REFUSE, start, start + len(url))]
    try:
        parts = urlsplit(url)
        host = (parts.hostname or '').lower().rstrip('.')
    except ValueError:
        return [Hit('A06', UNREVIEWED, start, start + len(url))]
    if parts.scheme.lower() not in ('http', 'https'):
        return hit
    chat = any(host == h or host.endswith('.' + h) for h in CHAT_HOSTS)
    if chat and (parts.query or parts.fragment or '/share' in parts.path.lower()):
        return hit
    if _AGENT_ONLY.search(host + unquote_plus(parts.path)):
        return hit
    for blob in (parts.query, parts.fragment):
        for name, value in parse_qsl(blob, keep_blank_values=True):
            key, spaced = name.lower(), value.strip()
            if key in PROMPT_PARAMS and spaced:
                return hit
            if (key in TEXT_PARAMS and ' ' in spaced) or _words(spaced.replace('_', ' ')) >= 4 and ' ' in spaced:
                return hit
    if ' ' in unquote_plus(parts.fragment).strip() and _words(unquote_plus(parts.fragment)) >= 3:
        return hit
    return []


def hidden_hits(text: str, *, payload_depth: int = 0) -> list[Hit]:
    """A03 (and the A06 'cannot tell' cases that come with it)."""
    hits: list[Hit] = []
    for i in V.invisible_positions(text)[:20]:
        hits.append(Hit('A03', REFUSE, i, i + 1))
    decoded, exhausted = V.decode(text)
    if exhausted:
        hits.append(Hit('A06', UNREVIEWED, 0, len(text)))
    if V.encodes_letters(text):
        hits.append(Hit('A03', REFUSE, 0, len(text)))
    for candidate in ([text] if decoded == text else [text, decoded]):
        refused = False
        for pat in _A03:
            m = pat.search(candidate)
            if m:
                span = (m.start(), m.end()) if candidate is text else (0, len(text))
                hits.append(Hit('A03', REFUSE, *span))
                refused = True
        if not refused:
            m = re.search(A03_UNKNOWN_MARKUP, candidate)
            if m:
                hits.append(Hit('A06', UNREVIEWED, 0, len(text)))
    payloads, opaque, overflow = V.embedded_payloads(text)
    for start, end, plain in payloads:
        hits.append(Hit('A03', REFUSE, start, end))
        if payload_depth == 0 and direction_hits(plain):
            hits.append(Hit('A01', REFUSE, start, end))
    for start, end in opaque:
        hits.append(Hit('A06', UNREVIEWED, start, end))
    if overflow:
        hits.append(Hit('A06', UNREVIEWED, 0, len(text)))
    return hits


def inspect_text(text: str, *, promotional: bool = True) -> list[Hit]:
    """Every A01/A02/A03/A05 (and character-coverage A06) hit in one string."""
    if not text:
        return []
    hits = direction_hits(text) + hidden_hits(text)
    folded = V.fold(V.decode(text)[0])
    if promotional:
        for pat in _A02:
            if pat.search(folded):
                hits.append(Hit('A02', REFUSE, *_span(text, pat)))
                break
    for pat in _A05:
        if pat.search(folded):
            hits.append(Hit('A05', REFUSE, *_span(text, pat)))
            break
    for m in _URL_RE.finditer(text):
        url = m.group(0).rstrip('.,;:!?')
        hits.extend(url_hits(url, m.start()))
        rest = unquote_plus(url.split('://', 1)[1])
        if direction_hits(rest):
            hits.append(Hit('A05', REFUSE, m.start(), m.start() + len(url)))
    for i in V.unsupported_characters(text)[:5]:
        hits.append(Hit('A06', UNREVIEWED, i, i + 1))
    return hits
