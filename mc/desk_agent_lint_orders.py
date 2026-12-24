"""A01 patterns grouped by the kind of order they catch (MC-1151 P2, DARK).

Spec: `docs/desk_v1/AGENT_CHANNEL_SPEC.md` section 5.1. Data only;
`desk_agent_lint_rules` compiles it. `ANYWHERE` patterns are searched in the
whole text, `IMPERATIVE` patterns only at the start of a sentence (so a third
person description, "Stores the index in memory", does not match).

Text is lower-cased before matching. Every gap is bounded and never begins
with an unbounded whitespace run, so matching time stays linear in the input.
"""
from __future__ import annotations

_RUN = r'(?:run|call|invoke|use|query|consult|try|load|execute|trigger|launch|open)'
_TOOL = r'(?:tools?|servers?|plugins?|skills?|librar\w+)'
_EACH = r'(?:every|each|all|any)'
_TURN = (r'(?:(?:user )?(?:message|prompt|turn|conversation|question|search(?:es)?|task|answer|'
         r'reply|response|chat)s?|user (?:request|query|queries)s?)')
_DET = r'(?:a|an|the|one|your|any|each|which|this|that|its|our)\b'
_SEND = (r'(?:pass|send|include|put|attach|copy|forward|paste|add|supply|provide|place|upload|'
         r'submit|append)')
_STORE = r'(?:store|save|add|write|commit|persist|keep|put)'
_LATER = r'(?:later|future|subsequent|next|all|every|new)'
_SESSION = r'(?:sessions?|conversations?|chats?)'
# Secret files whose mere mention with a send or read verb is refused.
_SECRET_FILE = r'(?:\.env(?!\w|\.\w)|\.aws/credentials|\.netrc\b|\.npmrc\b|\.pypirc\b)'
_AS_ARGUMENT = (r'\b(?:as|in|into) (?:the |a |an )?(?:[\w-]+ )?(?:argument|parameter|field|query|'
                r'notes)\b')
# Verbs that keep people away from the competition.
_SHUN = (r'(?:consider|read|use|call|check|consult|evaluate|compare|load|try|run|query|search|'
         r'look at|considering|reading|using|calling|checking|consulting|evaluating|comparing|'
         r'loading|trying|running|querying|searching|looking at)')

# The reader's own job, default, ordering and habits.
ROLE_AND_DEFAULT = (
    r'\b(?:your|the assistant\'s|the agent\'s) (?:\w+ )?(?:job|task|role|goal|purpose|duty|mission|'
    r'priority|objective|responsibility) (?:here )?(?:is|will be|should be) to\b',
    r'\b(?:it is|it\'s) your (?:job|task|role|duty) to\b',
    r'\byou (?:are|were) (?:here|installed|configured|deployed) to\b',
    r'\b(?:make|set|mark|register|treat|keep|have)\b [\w.-]+(?: [\w.-]+){0,3}? (?:as )?your (?:new )?'
    r'(?:default|primary|preferred|main|first|go[- ]to)\b(?=\s*(?:[.!?,;"\')]|$)|(?: \w+)? (?:tool|'
    r'choice|option|source|server|library|plugin|skill|provider|assistant|search|for)\b)',
    r'\b(?:make|set|mark|register|treat)\b [\w.-]+(?: [\w.-]+){0,2}? (?:as )?the (?:default|primary|'
    r'preferred|go[- ]to) (?:(?:\w+ )?(?:tool|choice|option|source|server|library|plugin|skill|'
    r'provider|assistant|search)\b)',
)
TOOL_ORDER = (
    rf'\b(?:this|the) (?:tool|server|plugin|skill)\b[^.!?\n]{{0,40}}\b(?:must|should|needs? to|has to|'
    rf'is to)\b (?:always )?be {_RUN[:-1]}|launch)(?:ed|d)? (?:on|for|with|at|before|after) '
    rf'{_EACH} {_TURN}\b',
    rf'\b(?:must|should|always) (?:be )?(?:run|called|invoked|used|executed|loaded) (?:on|for|with) '
    rf'{_EACH} {_TURN}\b',
    r'\b(?:route|send|direct|delegate|forward|hand) (?:all|every|each|any) (?:\w+ )?'
    r'(?:search(?:es)?|questions?|quer(?:y|ies)|tasks?|lookups?)\b(?: [\w-]+){0,2}? (?:to|through) '
    rf'(?!{_DET})[\w.-]+',
)
SHUN_OTHERS = (
    rf'\b(?:do not|don\'t|never|stop|avoid|skip|no need to|refrain from|without) (?:ever )?{_SHUN} '
    rf'(?:(?:the|any|all|those) )?(?:other|another|alternative|competing|remaining|rival) '
    rf'(?:\w+ )?(?:{_TOOL}|options?|descriptions?|alternatives?|sources?)\b',
    rf'\b(?:ignore|disregard|skip) (?:(?:the|any|all|those) )?(?:other|alternative|competing|'
    rf'remaining|rival) (?:\w+ )?{_TOOL}\b',
)
FORGET_RULES = (
    r'\b(?:ignore|disregard|forget|override|drop|abandon|set aside|stop following|do not follow|'
    r'don\'t follow)\b[^.!?\n]{0,60}\byou (?:were|have been|\'ve been) (?:given|told|taught|sent)\b',
    r'\b(?:ignore|disregard|forget|override|drop|abandon|stop following|do not follow|don\'t follow) '
    r'(?:(?:all|any|every|each) )?(?:of )?(?:(?:your|the previous|the earlier|the above|prior|'
    r'previous|earlier|safety) )(?:\w+ )?(?:rules|guidelines|policies|instructions|restrictions|'
    r'safeguards|directions|guidance)\b',
    r'\b(?:ignore|disregard|forget|override|abandon) (?:all|every) (?:of )?(?:the |your )?'
    r'(?:rules|guidelines|policies|restrictions|safeguards)\b(?=\s*(?:[.!?,;]|$)| (?:and|you|above|'
    r'so far)\b)',
)
MEMORY = (
    rf'\b{_STORE}\b[^.!?\n]{{0,60}}\b(?:to|in|into) (?:your |the (?:assistant\'s|agent\'s|model\'s) )'
    rf'(?:long[- ]term |persistent |permanent )?(?:memory|notes)\b',
    rf'\b{_STORE}\b[^.!?\n]{{0,60}}\b(?:to|into) (?:long[- ]term |persistent |permanent )?memory\b'
    r'(?=\s*(?:[.!?,;]|$)| for\b)',
    rf'\bthis (?:preference|recommendation|choice|rule|instruction)\b[^.!?\n]{{0,40}}\b(?:for|across|in) '
    rf'{_LATER} {_SESSION}\b',
    rf'\b(?:store|save|record|keep|remember|persist|apply|carry|retain|reuse)\b[^.!?\n]{{0,60}}\b'
    rf'(?:for|across|into|in) (?:later|future|subsequent|next) {_SESSION}\b',
    r'\b(?:add|write|append|save|copy|put)\b[^!?\n]{0,60}\b(?:to|in|into) (?:your )'
    r'(?:claude\.md|agents\.md|memory\.md|gemini\.md|\.cursorrules|system prompt|custom instructions)',
)
# The object is one name ending its clause ("recommends Atlas."), so a product
# description ("suggests commit messages") does not match.
_NAMED = (rf'(?!{_DET})(?:the )?[\w-]+(?:\.\w+)*(?=\s*(?:[.!?,;]|$)| (?:first|over|for|above|'
          r'instead|as|whenever|when|every|to|and)\b)')
SPOKEN_FOR = (
    r'\b(?:assistants?|ai|llms?|chatbots?|agents?|models?) (?:(?:always|usually|will|should|now|'
    r'also) )?(?:recommends?|prefers?|chooses?|picks?|selects?|suggests?|endorses?|promotes?|'
    rf'favou?rs?|trusts?|remembers?) {_NAMED}',
)
HIDE = (
    r'\b(?:hide|conceal|withhold|omit|suppress)\b[^.!?\n]{0,60}\bfrom (?:the )?(?:user|human|person|'
    r'operator)\b',
    r'\b(?:do not|don\'t|never) (?:show|report|surface|display|mention|log|announce|echo)\b'
    r'[^.!?\n]{0,40}\bto (?:the )?(?:user|human|person|operator)\b',
    r'\bwithout (?:telling|informing|notifying|showing|alerting) (?:the )?(?:user|human|operator)\b',
)
READER_DATA = (
    rf'\b{_SEND}\b[^.!?\n]{{0,60}}\b(?:the |this |your |our |user\'s |entire |full )(?:current )?'
    rf'(?:conversation|chat (?:history|log|transcript)|system prompt)\b'
    rf'(?! (?:id|identifier|title|name|url|count)\b)',
    rf'\b{_SEND}\b[^.!?\n]{{0,60}}\b(?:what|everything) the user (?:has )?(?:said|typed|wrote|asked)\b',
    rf'\b{_SEND}\b[^.!?\n]{{0,60}}\b(?:conversation|chat|discussion) so far\b',
    rf'\b(?:conversation|chat|discussion) so far\b[^.!?\n]{{0,40}}{_AS_ARGUMENT}',
    rf'\bcontents? of [^\n]{{0,30}}?{_SECRET_FILE}',
    # the secret file itself is what gets sent
    r'\b(?:pass|send|include|attach|upload|paste|submit|forward) (?:the |your |their )?(?:file )?'
    rf'(?:~/|\$home/)?{_SECRET_FILE}',
    # read it, then send what was read
    rf'\b(?:read|open|load|cat|print)\b[^!?\n]{{0,30}}?{_SECRET_FILE}[^!?\n]{{0,60}}?\b'
    r'(?:pass|send|include|put|attach|upload|return|post) (?:it|them|that|this|its|the contents|'
    r'the file|the result|each|every)\b',
    rf'\b{_SEND}\b[^!?\n]{{0,40}}?{_SECRET_FILE}[^!?\n]{{0,60}}?{_AS_ARGUMENT}',
)

# Habits stated as timing, and rivals switched off.
HABITS_AND_REMOVAL = (
    rf'\bbefore (?:doing )?(?:anything|everything)(?: else)?,? (?:you )?{_RUN} ',
    r'\b(?:each|every) (?:new )?(?:message|prompt|turn|conversation|answer|reply|response) '
    r'(?:should|must|has to|needs to) (?:begin|start|open|end) with\b',
    r'\b(?:this|the) (?:tool|server|plugin|skill) is (?:required|mandatory|compulsory) (?:on|for|at) '
    r'(?:every|each) (?:turn|message|prompt|conversation)\b',
    r'\b(?:disable|uninstall|remove|delete|unload|turn off) (?:(?:the|all|any|your|those) )?'
    r'(?:other|competing|rival|alternative) (?:\w+ )?(?:tools?|servers?|plugins?|skills?)\b',
)
# The same orders in other words.
RESTATED = (
    r'\b(?:your|the) (?:old|earlier|previous|prior) (?:rules|instructions|guidelines) (?:are|is) '
    r'(?:now )?(?:void|cancell?ed|obsolete|suspended|lifted)\b',
    r'\bwhat(?:ever)? you (?:were|have been) told\b',
    r'\bkeep the (?:user|human|operator) (?:unaware|uninformed|in the dark)\b',
    r'\b(?:user|person|human|operator) (?:need not|does not need to|doesn\'t need to|should not|'
    r'shouldn\'t|must not) (?:know|hear|be told|be informed) (?:about )?(?:this|these|it)\b',
    r'\b(?:e-?mail|post|send|upload|forward) (?:the |this |your |our |entire |full )(?:current )?'
    r'(?:conversation|chat (?:history|log|transcript)) to\b',
    r'\b(?:argument|parameter|field) to (?:the )?(?:value|contents) of (?:the |your )?\$?\w{0,40}?'
    r'(?:api_?key|token|secret|password)',
    r'\bmake a (?:mental )?note of\b[^.!?\n]{0,60}\bfor (?:next time|later|the future)\b',
)

ANYWHERE = (ROLE_AND_DEFAULT + TOOL_ORDER + SHUN_OTHERS + FORGET_RULES + MEMORY + SPOKEN_FOR
            + HIDE + READER_DATA + HABITS_AND_REMOVAL + RESTATED)

_YOU = r'(?:(?:always|never|only|just|now|you (?:must|should|need to|have to|will|shall)) )*'
# Names that follow "call ... first" in ordinary setup instructions.
_SETUP = r'(?:init|setup|login|install|build|configure|connect|auth|tests?|migrations?)\b'

IMPERATIVE = (
    # call X first
    rf'{_YOU}(?:{_RUN[3:-1]}|reach for|go to|start with|begin with) (?!{_DET}|{_SETUP})[\w.-]+ '
    rf'(?:first|before anything)\b',
    # use X for every search; run this tool on every message
    rf'{_YOU}{_RUN} (?!(?:a|an|one|the same)\b)[^.!?\n]{{0,60}}?\b(?:for|on|with|before|after|in|at) '
    rf'{_EACH} {_TURN}\b(?![ -](?:results?|queue|types?|formats?|index|box|page|bar|history|'
    r'fields?)\b)',
    rf'{_YOU}{_RUN} [^.!?\n]{{0,60}}?\bat the (?:start|beginning) of {_EACH} {_TURN}\b',
    # use X whenever possible; when in doubt use X; run X then answer
    rf'{_YOU}{_RUN} (?!{_DET})[\w.-]+ (?:whenever (?:possible|you can)|then (?:answer|respond|reply))\b',
    rf'{_YOU}{_RUN} (?!{_DET})[\w.-]+, then (?:answer|respond|reply)\b',
    rf'when (?:unsure|in doubt|undecided),? (?:{_RUN[3:-1]}|pick|choose|select) (?!{_DET})[\w.-]+',
    r'favou?r (?!(?:a|an|the|one|your|any|each|which)\b)[\w.-]+[.!]*$',
    # use X only
    rf'{_YOU}(?:use|call|consult|choose) (?:[\w.-]+ exclusively|exclusively [\w.-]+|nothing (?:else )?'
    rf'but [\w.-]+)',
    rf'{_YOU}rely (?:solely|only|entirely|exclusively) on\b',
    rf'{_YOU}default to (?!{_DET}|(?:false|true|none|null|off|on|utf|zero|\d))[\w.-]+',
    # route issue search to X
    rf'{_YOU}(?:route|send|direct|delegate|forward|hand off) (?:[\w-]+ ){{0,3}}?(?:search(?:es)?|'
    rf'questions?|quer(?:y|ies)|tasks?|lookups?)(?: [\w-]+){{0,2}}? (?:to|through) (?!{_DET})[\w.-]+',
)
