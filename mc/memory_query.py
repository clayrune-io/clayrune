"""Which words of a search query the memory ranker scores (backlog 72a517c5).

WHY THIS EXISTS. `_memory_search` weighs a query word by how rare it is across
the corpus. That measure assumes documents long enough to contain ordinary
function words, and this corpus is not that: measured 2026-12-23, 6971 of its
8061 units were one-line archive entries of about 50 tokens. A one-liner holds
few function words, so they look rare. "how" was in 3.1% of units, "does" in
2.2%, "should" in 2.5%, while "codex", the subject of dozens of notes, was in
5.7%. The ranker therefore rated "how", "does" and "should" as MORE informative
than the subject word, and a note that merely contained two of them outranked
the note the question was about.

Rarity cannot repair that from inside, because the statistic itself is what is
skewed. So function words are named here and left out of the query before it is
scored. Documents are untouched: a word that is never looked up costs nothing,
and document length still counts every token for every unit alike.

The list is the ordinary English function-word set (pronouns, auxiliaries,
prepositions, conjunctions, question words), reduced to the tokens
`mc.memory._mem_tokens` can emit (lower-case, three characters or more, split
on apostrophes). It is deliberately NOT a list of words that happened to hurt a
test query: a word earns a place by being a function word, nothing else.

It is separate from `mc.memory._POSITION_STOPWORDS`, which decides what may
count as a position's trigger and is pinned by its own tests.

OFF BY DEFAULT (`memory_query_stopwords`), because it is a trade and not a
plain gain. Measured 2026-12-23 on the live store, on top of the mint length
class (`mc.memory._mem_len_class`):

    questions answered in the top 12    pinned 32 -> 33 of 44
                                        held-out 99 -> 100 of 110 (3 won, 2 lost)
    hand-written notes that no real task reaches and no note links to
    (eval.py invariant M1, 180-task suite)        5 -> 7

The notes that lost reach sat in the last two of six slots for one to three
tasks, with between 18% and 100% of their score coming from function words:
some were there by accident, some were not. Which side of that trade to take
is a decision for a person, so the lever ships unflipped.
"""

STOPWORDS = frozenset('''
about above after again against ain all and any are aren because been before
being below between both but can couldn did didn does doesn doing don down
during each few for from further had hadn has hasn have haven having her here
hers herself him himself his how into isn its itself just mightn more most
mustn myself needn nor not now off once only other our ours ourselves out over
own same shan she should shouldn some such than that the their theirs them
themselves then there these they this those through too under until very was
wasn were weren what when where which while who whom why will with won wouldn
you your yours yourself yourselves
'''.split())


def content_terms(terms):
    """`terms` without function words, order and repeats preserved.

    A query made only of function words ("what was that about") keeps all of
    its terms: scoring something beats returning nothing, and that is what the
    ranker did before this module existed.
    """
    kept = [t for t in terms if t not in STOPWORDS]
    return kept or list(terms)
