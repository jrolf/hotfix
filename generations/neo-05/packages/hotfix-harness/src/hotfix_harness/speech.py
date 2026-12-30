"""Blacklist for the words Hotfix speaks to a person.

The list is thirty spellings. A token is banned when one of those spellings occurs
inside it, not only when the token is exactly that spelling. ``honestly`` is out
because it contains ``honest``. ``honesty`` and ``dishonestly`` are out for the
same reason. A form that no longer contains the spelling is a different string:
``comprehension`` does not contain ``comprehend``, so it is left alone.

Known forms are replaced with a plain word so the sentence still reads. Any other
token that contains a banned spelling is deleted. Fenced code and inline code are
copied through, because an identifier has to stay the identifier.

Eval sessions never call this module. Thinking, specialist lanes, and tool
arguments that write files do not either. The callers decide that. This module
only transforms a string.

``scrub(text)`` and :class:`SpeechGate` share one scanner, so a reply split across
stream deltas comes out the same as the same reply passed in one piece. The gate
holds an unfinished word. ``honest`` followed by a later ``ly`` is one token,
``honestly``, and is replaced once.
"""

import re

# The word policy is switched off for now (owner's decision, 2026-12-27): it
# disrupted more than it helped. While False, every string passes through
# unchanged and the document check is skipped. Set True to turn it back on.
ACTIVE = False

# Longest first so ``risk-free`` wins over ``free`` when both sit in one token.
LEMMAS = (
    "groundbreaking",
    "impressively",
    "commendable",
    "necessitate",
    "comprehend",
    "foolproof",
    "profoundly",
    "meticulous",
    "risk-free",
    "skyrocket",
    "encompass",
    "shocking",
    "showcase",
    "tapestry",
    "renowned",
    "grapple",
    "pivotal",
    "honest",
    "banger",
    "bonus",
    "boast",
    "crush",
    "delve",
    "garner",
    "hustle",
    "steal",
    "swipe",
    "weird",
    "cook",
    "free",
)

# Longest first, so a token that contains two spellings is judged by the longer one.
# ``risk-free`` contains ``free``; the hyphenated spelling is the one that matches.
LEMMAS = tuple(sorted(LEMMAS, key=len, reverse=True))

# Exact token, lowercase, to the plain word that should stand in its place.
# An empty string deletes the token. Tokens that merely contain a lemma and are
# not listed here are deleted too.
_EXACT = {
    "delve": "look",
    "delves": "looks",
    "delved": "looked",
    "delving": "looking",
    "showcase": "show",
    "showcases": "shows",
    "showcased": "showed",
    "showcasing": "showing",
    "boast": "include",
    "boasts": "includes",
    "boasted": "included",
    "boasting": "including",
    "garner": "get",
    "garners": "gets",
    "garnered": "got",
    "garnering": "getting",
    "tapestry": "mix",
    "tapestries": "mixes",
    "meticulous": "careful",
    "meticulously": "carefully",
    "commendable": "sound",
    "pivotal": "central",
    "renowned": "known",
    "banger": "win",
    "bangers": "wins",
    "foolproof": "reliable",
    "skyrocket": "rise",
    "skyrockets": "rises",
    "skyrocketed": "rose",
    "skyrocketing": "rising",
    "hustle": "work",
    "hustles": "works",
    "hustled": "worked",
    "hustling": "working",
    "necessitate": "require",
    "necessitates": "requires",
    "necessitated": "required",
    "necessitating": "requiring",
    "comprehend": "understand",
    "comprehends": "understands",
    "comprehended": "understood",
    "comprehending": "understanding",
    "encompass": "cover",
    "encompasses": "covers",
    "encompassed": "covered",
    "encompassing": "covering",
    "grapple": "work through",
    "grapples": "work through",
    "grappled": "worked through",
    "grappling": "working through",
    "honest": "direct",
    "honestly": "directly",
    "honesty": "directness",
    "groundbreaking": "",
    "impressively": "",
    "profoundly": "",
    "risk-free": "",
    "free": "",
    "frees": "",
    "freed": "",
    "freeing": "",
    "freely": "",
    "weird": "",
    "weirder": "",
    "weirdest": "",
    "weirdly": "",
    "shocking": "",
    "shockingly": "",
    "bonus": "",
    "bonuses": "",
    "swipe": "",
    "swipes": "",
    "swiped": "",
    "swiping": "",
    "crush": "",
    "crushes": "",
    "crushed": "",
    "crushing": "",
    "steal": "take",
    "steals": "takes",
    "stole": "took",
    "stolen": "taken",
    "stealing": "taking",
    "cook": "make",
    "cooks": "makes",
    "cooked": "made",
    "cooking": "making",
}

# After these exact forms, a following ``with`` is the particle of ``grapple with``
# and is dropped, because the replacement already carries ``through``.
_DROP_WITH = {"grapple", "grapples", "grappled", "grappling"}

_TOKEN = re.compile(r"[A-Za-z]+(?:['-][A-Za-z]+)*")


def contained_lemma(token):
    """Return the longest blacklist spelling inside ``token``, or ``None``.

    Comparison is case-insensitive. ``honestly`` returns ``honest``.
    ``comprehension`` returns ``None`` because that string is not inside it.
    """
    folded = str(token or "").lower()
    if not folded or not ACTIVE:
        return None
    for lemma in LEMMAS:
        if lemma in folded:
            return lemma
    return None


def banned_tokens(text):
    """Yield ``(token, lemma)`` for every banned token in ``text``.

    This scan does not skip code fences. It is the check for documents, where the
    spelling is unwanted in prose and in examples alike.
    """
    for match in _TOKEN.finditer(str(text or "")):
        word = match.group(0)
        lemma = contained_lemma(word)
        if lemma:
            yield word, lemma


def _match_case(source, replacement):
    """Carry the capitalization of ``source`` onto ``replacement``."""
    if not replacement:
        return ""
    if source.isupper():
        return replacement.upper()
    if source[:1].isupper():
        return replacement[:1].upper() + replacement[1:]
    return replacement


def _replace_word(word):
    """Return the spoken form of ``word``.

    An exact known form is substituted. Any other token that contains a blacklist
    spelling is removed. A token with no blacklist spelling is returned unchanged.
    """
    folded = word.lower()
    if ACTIVE and folded in _EXACT:
        return _match_case(word, _EXACT[folded])
    if contained_lemma(word):
        return ""
    return word


def _drop_gap(out, text, index):
    """Remove the extra space left when a token is deleted.

    ``index`` is the first character after the deleted token. Two spaces collapse
    to one (``a banned word here`` becomes ``a word here``). A space before a
    comma or period is removed (``a banned.`` becomes ``a.``).
    """
    next_is_space = index < len(text) and text[index] == " "
    prev_is_space = bool(out) and out[-1] == " "
    if prev_is_space and next_is_space:
        return index + 1
    if prev_is_space and (index >= len(text) or text[index] in ".,;:!?)"):
        out.pop()
        return index
    if next_is_space and not prev_is_space:
        return index + 1
    return index


class SpeechGate:
    """Streaming scanner. Feed deltas, then call :meth:`finish`.

    An unfinished word stays in the buffer, so a banned spelling split across two
    deltas is judged once, as one token. Code fences and inline code are copied
    unchanged, including when the opening backticks arrive in a later delta.
    """

    def __init__(self):
        self._pending = ""
        self._fence = False
        self._inline = False
        self._skip_with = False

    def feed(self, delta):
        """Accept the next delta and return the prose that is safe to show."""
        self._pending += "" if delta is None else str(delta)
        return self._pull(False)

    def finish(self):
        """Flush the held tail. Call once when the reply ends."""
        return self._pull(True)

    def _pull(self, final):
        text = self._pending
        out = []
        i = 0
        n = len(text)
        while i < n:
            if self._fence:
                close = text.find("```", i)
                if close < 0:
                    hold = 0 if final else _open_backticks(text, i)
                    out.append(text[i:n - hold])
                    self._pending = text[n - hold:]
                    return "".join(out)
                out.append(text[i:close + 3])
                i = close + 3
                self._fence = False
                continue

            if self._inline:
                close = text.find("`", i)
                if close < 0:
                    out.append(text[i:])
                    self._pending = ""
                    return "".join(out)
                out.append(text[i:close + 1])
                i = close + 1
                self._inline = False
                continue

            if text.startswith("```", i):
                out.append("```")
                i += 3
                self._fence = True
                continue

            if text[i] == "`":
                ticks = _count_backticks(text, i)
                if not final and i + ticks == n and ticks < 3:
                    self._pending = text[i:]
                    return "".join(out)
                if ticks >= 3:
                    out.append("```")
                    i += 3
                    self._fence = True
                    continue
                out.append("`")
                i += 1
                self._inline = True
                continue

            if text[i].isalpha():
                j = _word_end(text, i)
                if not final and j == n:
                    self._pending = text[i:]
                    return "".join(out)
                word = text[i:j]
                folded = word.lower()
                if self._skip_with and folded == "with":
                    i = _drop_gap(out, text, j)
                    self._skip_with = False
                    continue
                replaced = _replace_word(word)
                self._skip_with = ACTIVE and folded in _DROP_WITH and bool(replaced)
                if replaced == "":
                    i = _drop_gap(out, text, j)
                    continue
                out.append(replaced)
                i = j
                continue

            if text[i] == "\n":
                self._skip_with = False
            out.append(text[i])
            i += 1

        self._pending = ""
        return "".join(out)


def scrub(text):
    """Return ``text`` with banned spellings replaced or removed.

    Same result as feeding the whole string through a :class:`SpeechGate` and
    finishing it. Code fences and inline code are unchanged.
    """
    gate = SpeechGate()
    head = gate.feed("" if text is None else str(text))
    return head + gate.finish()


def _word_end(text, start):
    """Return the index just after the word that begins at ``start``."""
    j = start + 1
    n = len(text)
    while j < n:
        ch = text[j]
        if ch.isalpha():
            j += 1
            continue
        if ch in "-'" and j + 1 < n and text[j + 1].isalpha():
            j += 2
            continue
        break
    return j


def _count_backticks(text, start):
    j = start
    n = len(text)
    while j < n and text[j] == "`":
        j += 1
    return j - start


def _open_backticks(text, start):
    """How many trailing backticks of ``text[start:]`` might still open or close a fence."""
    n = len(text)
    k = n
    while k > start and text[k - 1] == "`":
        k -= 1
    trailing = n - k
    if trailing >= 3:
        return 0
    return trailing
