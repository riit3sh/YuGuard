"""Hypothesis strategies: PII canaries in many spoken/written forms, sentences, chunkings."""

from __future__ import annotations

from hypothesis import strategies as st

from yuguard.core.checksums import luhn_check_digit, verhoeff_check_digit

DIGIT_WORDS = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine")
TEEN_WORDS = (
    "ten",
    "eleven",
    "twelve",
    "thirteen",
    "fourteen",
    "fifteen",
    "sixteen",
    "seventeen",
    "eighteen",
    "nineteen",
)
TENS_WORDS = ("", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety")

FILLER = (
    "my",
    "number",
    "is",
    "please",
    "note",
    "it",
    "down",
    "sir",
    "the",
    "card",
    "account",
    "haan",
    "ji",
    "theek",
    "hai",
    "okay",
    "so",
    "that",
    "was",
    "and",
    "a",
    "rs",
    "one",
)

SPACES = st.sampled_from([" ", "  ", "\t", "\n", "\u00a0", "\u3000", " \u200b"])


def _under_100(n: int) -> list[str]:
    if n < 10:
        return [DIGIT_WORDS[n]]
    if n < 20:
        return [TEEN_WORDS[n - 10]]
    tens, unit = divmod(n, 10)
    return [TENS_WORDS[tens]] + ([DIGIT_WORDS[unit]] if unit else [])


def _under_1000(n: int) -> list[str]:
    hundreds, rest = divmod(n, 100)
    words = [DIGIT_WORDS[hundreds], "hundred"] if hundreds else []
    return words + (_under_100(rest) if rest or not hundreds else [])


def indian_words(n: int) -> str:
    if n == 0:
        return "zero"
    crore, rest = divmod(n, 10_000_000)
    lakh, rest = divmod(rest, 100_000)
    thousand, rest = divmod(rest, 1_000)
    words: list[str] = []
    for count, name in ((crore, "crore"), (lakh, "lakh"), (thousand, "thousand")):
        if count:
            words += [*_under_1000(count), name]
    if rest:
        words += _under_1000(rest)
    return " ".join(words)


def western_words(n: int) -> str:
    if n == 0:
        return "zero"
    words: list[str] = []
    for scale, name in ((1_000_000_000, "billion"), (1_000_000, "million"), (1_000, "thousand")):
        count, n = divmod(n, scale)
        if count:
            words += [*_under_1000(count), name]
    if n:
        words += _under_1000(n)
    return " ".join(words)


@st.composite
def card_numbers(draw: st.DrawFn) -> str:
    length = draw(st.sampled_from([15, 16, 16, 16, 19]))
    payload = draw(st.text("0123456789", min_size=length - 1, max_size=length - 1))
    payload = draw(st.sampled_from("3456")) + payload[1:]
    return payload + luhn_check_digit(payload)


@st.composite
def aadhaar_numbers(draw: st.DrawFn) -> str:
    payload = draw(st.sampled_from("23456789")) + draw(st.text("0123456789", min_size=10, max_size=10))
    return payload + verhoeff_check_digit(payload)


@st.composite
def phone_numbers(draw: st.DrawFn) -> str:
    return draw(st.sampled_from("6789")) + draw(st.text("0123456789", min_size=9, max_size=9))


@st.composite
def account_numbers(draw: st.DrawFn) -> str:
    return draw(st.text("0123456789", min_size=9, max_size=18))


def _spoken_pair(pair: str) -> str:
    a, b = int(pair[0]), int(pair[1])
    if a == 0:
        return "double zero" if b == 0 else f"oh {DIGIT_WORDS[b]}"
    if a == 1:
        return TEEN_WORDS[b]
    if b == 0:
        return TENS_WORDS[a]
    return f"{TENS_WORDS[a]} {DIGIT_WORDS[b]}"


@st.composite
def render_digits(draw: st.DrawFn, digits: str) -> str:
    """Render a digit string the way a person or an ASR engine might."""
    style = draw(st.sampled_from(["plain", "grouped", "spoken", "spoken_runs", "pairs", "mixed"]))
    if style == "plain":
        return digits
    if style == "grouped":
        size = draw(st.integers(2, 5))
        sep = draw(st.sampled_from([" ", "-", ".", ", ", " - ", "/"]))
        return sep.join(digits[i : i + size] for i in range(0, len(digits), size))
    if style == "spoken":
        return " ".join(DIGIT_WORDS[int(d)] for d in digits)
    if style == "spoken_runs":
        words: list[str] = []
        i = 0
        while i < len(digits):
            d = digits[i]
            if i + 2 < len(digits) and digits[i + 1] == d == digits[i + 2] and draw(st.booleans()):
                words.append(f"triple {DIGIT_WORDS[int(d)]}")
                i += 3
            elif i + 1 < len(digits) and digits[i + 1] == d and draw(st.booleans()):
                words.append(f"double {DIGIT_WORDS[int(d)]}")
                i += 2
            else:
                words.append("oh" if d == "0" and draw(st.booleans()) else DIGIT_WORDS[int(d)])
                i += 1
        return " ".join(words)
    if style == "pairs" and len(digits) % 2 == 0:
        return " ".join(_spoken_pair(digits[i : i + 2]) for i in range(0, len(digits), 2))
    # mixed: digit groups and spoken digits interleaved
    parts: list[str] = []
    for i in range(0, len(digits), 4):
        block = digits[i : i + 4]
        parts.append(block if draw(st.booleans()) else " ".join(DIGIT_WORDS[int(d)] for d in block))
    return " ".join(parts)


@st.composite
def pan_numbers(draw: st.DrawFn) -> str:
    letters = st.text("ABCDEFGHIJKLMNOPQRSTUVWXYZ", min_size=1, max_size=1)
    head = "".join(draw(letters) for _ in range(3)) + draw(st.sampled_from("PCHFATBLJG")) + draw(letters)
    return head + draw(st.text("0123456789", min_size=4, max_size=4)) + draw(letters)


@st.composite
def render_pan(draw: st.DrawFn, pan: str) -> str:
    style = draw(st.sampled_from(["plain", "blocks", "spelled"]))
    if style == "plain":
        return pan
    if style == "blocks":
        return f"{pan[:5]} {pan[5:9]} {pan[9]}"
    return " ".join(pan)


emails = st.builds(
    lambda user, domain, tld: f"{user}@{domain}.{tld}",
    st.text("abcdefghijklmnopqrstuvwxyz0123456789._", min_size=1, max_size=12),
    st.text("abcdefghijklmnopqrstuvwxyz", min_size=2, max_size=10),
    st.sampled_from(["com", "in", "co.in", "org"]),
)

filler_words = st.lists(st.sampled_from(FILLER), max_size=6)


@st.composite
def sentence_around(draw: st.DrawFn, core: str) -> str:
    """Put ``core`` inside random filler words joined by varied whitespace."""
    words = [*draw(filler_words), core, *draw(filler_words)]
    out = words[0]
    for w in words[1:]:
        out += draw(SPACES) + w
    return out


@st.composite
def chunkings(draw: st.DrawFn, text: str) -> list[str]:
    """Split ``text`` at arbitrary character offsets (including mid-word and mid-number)."""
    if not text:
        return [text]
    cuts = sorted(draw(st.sets(st.integers(1, max(1, len(text) - 1)), max_size=min(12, len(text)))))
    pieces: list[str] = []
    prev = 0
    for c in cuts:
        pieces.append(text[prev:c])
        prev = c
    pieces.append(text[prev:])
    return pieces


TRANSCRIPT_VOCAB = (
    *FILLER,
    *DIGIT_WORDS,
    "double",
    "triple",
    "oh",
    "lakh",
    "crore",
    "thousand",
    "hundred",
    "point",
    "twenty",
    "fifty",
    "eleven",
    "rupees",
    "₹",
    "Rs.",
    "1,50,000",
    "45,000.50",
    "4111",
    "1111-2222",
    "98765",
    "ABCDE",
    "1234F",
    "x@y.com",
    "OTP",
    "pin",
    "guaranteed",
    "returns",
    "not",
    "४५६",
    "４５",
    "gua\u200branteed",
    "-",
    ",",
    "?",
    "Ä",
    "é",
    "¨",
)

transcripts = st.lists(st.tuples(st.sampled_from(TRANSCRIPT_VOCAB), SPACES), max_size=40).map(
    lambda pairs: "".join(w + s for w, s in pairs)
)


# Words that make rules fire (and their negations), mixed with transcript noise.
RULE_VOCAB = (
    *TRANSCRIPT_VOCAB,
    "guaranteed",
    "returns",
    "assured",
    "profit",
    "risk",
    "free",
    "nahi",
    "never",
    "no",
    "pay",
    "now",
    "today",
    "clear",
    "your",
    "dues",
    "special",
    "offer",
    "invest",
    "in",
    "stop",
    "calling",
    "me",
    "talk",
    "to",
    "human",
    "manager",
    "lost",
    "job",
    "already",
    "paid",
    "transfer",
    "you",
    "supervisor",
    "connect",
    "recorded",
    "call",
    "being",
    "ai",
    "assistant",
    "bot",
    "outstanding",
    "balance",
    "emi",
    "minimum",
    "due",
    "45000",
    "52,000",
    "₹5,000",
    "4111 1111 1111 1111",
    ".",
    "!",
    "don't",
    "cannot",
)

turn_texts = st.lists(st.sampled_from(RULE_VOCAB), min_size=1, max_size=25).map(" ".join)
