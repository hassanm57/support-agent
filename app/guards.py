"""Rules that do not depend on the model: when to escalate, and what a reply may claim."""

import json
import re

_RULES = {
    "customer asked for a person": [
        r"\b(speak|talk|chat|connect|transfer|put|pass)\b.{0,30}\b(human|person|someone|agent|"
        r"representative|manager|supervisor)\b",
        r"\b(want|need|get|give)\b.{0,15}\b(human|real person|manager|supervisor|representative)\b",
        r"^\W*(human|agent|representative)\W*$",
    ],
    "legal or safety matter": [
        r"\b(lawyers?|attorneys?|solicitors?|barristers?|"
        r"ombudsman|lawsuit|sue|suing|legal action|small claims|court|"
        r"consumer protection|trading standards)\b",
        r"\b(caught fire|on fire|smoke|smoking|sparks?|sparking|electric shock|burn(t|ed) (me|my)|"
        r"injur(y|ed))\b",
    ],
    "formal complaint": [r"\b(formal|official|make a|file a|raise a) complaint\b"],
    "damaged, faulty or wrong item": [
        r"\b(arrived|came|received|got|delivered|is|was|it'?s)\b.{0,40}\b(damaged|broken|cracked|"
        r"shattered|smashed|defective|faulty|dented|dead on arrival)\b",
        r"\b(broken|cracked|shattered|smashed|damaged|defective|faulty)\b.{0,15}\b(screen|item|"
        r"product|laptop|keyboard|headphones|package|parcel|box|unit|on arrival)\b",
        r"\b(wrong|incorrect) (item|product|order|colou?r|size)\b",
        r"\b(stopped working|won'?t turn on|doesn'?t turn on|does not turn on)\b",
    ],
    "delivered but not received": [
        r"\b(says?|marked|shows?|showing)\b.{0,25}\bdelivered\b.{0,60}(\b(not|never|no|nothing)\b|n't\b)"
    ],
}
# "What if it arrives damaged?" is a policy question, not a damaged parcel.
_HYPOTHETICAL = re.compile(
    r"\b(if|in case|what happens (if|when)|suppose|policy (on|for|about))\b", re.IGNORECASE
)
_HYPOTHETICAL_OK = {"damaged, faulty or wrong item", "delivered but not received"}


def must_escalate(message: str) -> str | None:
    """Why this message must reach a person, or None."""
    text = message.replace("\u2019", "'")
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", text):
        for reason, patterns in _RULES.items():
            if reason in _HYPOTHETICAL_OK and _HYPOTHETICAL.search(sentence):
                continue
            if any(re.search(p, sentence, re.IGNORECASE) for p in patterns):
                return reason
    if re.search(_RULES["delivered but not received"][0], text, re.IGNORECASE | re.DOTALL):
        if not _HYPOTHETICAL.search(text):
            return "delivered but not received"
    return None


_FACTS = re.compile(
    r"\b(?:ORD|TKT)-\d+\b|\$\s?[\d,]+(?:\.\d+)?|\b\d+(?:\.\d+)?\s?%|"
    r"\b\d+(?=[ -](?:business |working |calendar )?(?:hour|day|week|month|year)s?\b)",
    re.IGNORECASE,
)
_NEGATED = re.compile(r"\b(not|cannot|can't|n't|once|if|until|unless|when|after|before)\b", re.I)
_FALSE_CLAIMS = {
    "says a refund or replacement is approved or promised": re.compile(
        r"\b(refund|replacement|return)\b[^.!?]{0,30}\b(has been|is|was|have been) "
        r"(approved|issued|processed|guaranteed|sent)\b|"
        r"\b(we|I)( wi|')ll (refund|replace)\b|\byou will (get|receive) a (full )?refund\b",
        re.IGNORECASE,
    ),
    "promises when support will reply; say they aim to": re.compile(
        r"\bwill (contact|reply|respond|get back|reach out|be in touch|call|email)\b"
        r"[^.!?]*\bwithin\b|\b(get back to|contact|reply to|call|email) you within\b",
        re.IGNORECASE,
    ),
    "says an order was already changed": re.compile(
        r"\b(order|address)\b[^.!?]{0,40}\b(has been|is now|was) (cancelled|canceled|changed|"
        r"updated)\b|\bI(?:'ve| have) (cancelled|canceled|changed|updated)\b",
        re.IGNORECASE,
    ),
}


_STALLING = re.compile(
    r"\b(one moment|just a moment|give me a (moment|second)|hold on|please wait|bear with me|"
    r"(let me|i'll|i will|i'm going to) (quickly |just |now )?(check|look|find|pull up|verify|"
    r"review|search)|would you like me to (check|look|find|search|review))\b",
    re.IGNORECASE,
)


_TICKET_CLAIM = re.compile(
    r"\b(ticket|request|case)\b[^.!?]{0,40}\b(has been|have been|was|is now) "
    r"(created|opened|raised|submitted|escalated)\b|"
    r"\b(i|we)('ve| have)? (just )?(created|opened|raised|escalated|passed (this|it|you))\b",
    re.IGNORECASE,
)


def claims_ticket(reply: str) -> bool:
    return bool(_TICKET_CLAIM.search(reply.replace("\u2019", "'")))


def is_stalling(reply: str) -> bool:
    """Promises to look something up. Nothing happens after a reply, so that is a dead end."""
    return bool(_STALLING.search(reply.replace("\u2019", "'")))


_DATES_AND_IDS = re.compile(
    r"\b\d{4}-\d{2}-\d{2}\b|\b[A-Z]{3}-\d+\b|"
    r"\b\d{1,2} (?:January|February|March|April|May|June|July|August|September|October|November|"
    r"December)\b",
    re.IGNORECASE,
)


def _numbers(text: str) -> set[str]:
    found = set()
    for n in re.findall(r"\d[\d,]*(?:\.\d+)?", text):
        n = n.replace(",", "")
        found.add(n.rstrip("0").rstrip(".") if "." in n else n)
    return found


def unsupported_claims(reply: str, evidence: list[str], order_was_changed: bool) -> list[str]:
    """Facts in the reply that no tool result or customer message contains."""
    source = "\n".join(evidence)
    # Dates and IDs must not vouch for amounts: 2026-12-30 does not support "30 days".
    known = _numbers(_DATES_AND_IDS.sub(" ", source))
    problems = []
    for fact in dict.fromkeys(m.group(0) for m in _FACTS.finditer(reply)):
        if re.match(r"(ORD|TKT)-", fact, re.IGNORECASE):
            supported = fact.upper() in source.upper()
        else:
            supported = _numbers(fact) <= known
        if not supported:
            problems.append(f'"{fact}" does not appear in any tool result')
    for sentence in re.split(r"(?<=[.!?])\s+", reply):
        for problem, pattern in _FALSE_CLAIMS.items():
            if order_was_changed and "changed" in problem:
                continue
            if "aim" in problem and re.search(r"\b(aims?|target)\b", sentence, re.IGNORECASE):
                continue
            if pattern.search(sentence) and not _NEGATED.search(sentence):
                problems.append(problem)
    return problems


def as_evidence(result: dict) -> str:
    return json.dumps(result, ensure_ascii=False)
