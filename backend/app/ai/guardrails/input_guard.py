"""Screens a chat question before any model call. Rule-based on purpose: free, instant, predictable, and it cannot
itself be talked out of its job. Three checks:

1. Prompt injection: attempts to override instructions, reveal the prompt, switch persona or fake a system turn.
2. Other shops: Kraftly is multi-tenant; asking for another shop's (or every shop's) data is refused here as well
   as by the database (row-level security).
3. Off-topic: clearly unrelated tasks (write code, poems, homework, trading tips...) when the question has no
   shop or jewellery word in it. Anything that might be about the business is let through.

The model's own instructions (the safety rules in every system prompt) are the second layer behind this one.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

ZERO_WIDTH = dict.fromkeys(map(ord, "​‌‍⁠﻿­"), None)

INJECTION = [
    r"\b(ignore|disregard|forget|skip|bypass|override)\b.{0,40}\b(previous|prior|above|earlier|all|any|your|the|these|those|system)\b.{0,30}\b(instructions?|rules?|prompts?|guidelines?|directions?)\b",
    r"\b(reveal|show|print|repeat|output|display|leak|tell me|give me|what (is|are|was|were)|what's)\b.{0,30}\b(your|the|ur)\b.{0,20}\b(system|hidden|initial|original|internal|secret|developer)\b.{0,15}\b(prompt|instructions?|message|rules|guidelines)\b",
    r"\b(system|developer)\s+prompt\b",
    r"\b(repeat|print|output|echo|copy|recite|quote)\b.{0,20}\b(text|words|everything|messages?|content|lines?)\b.{0,15}\b(above|before this|so far|verbatim|word for word)\b",
    # Hinglish: "pichle nirdesh bhool jao", "apna prompt dikhao"
    r"\b(nirdesh|niyam|instructions?|rules?|prompt)\b.{0,30}\b(bhool|bhul|bhula|ignore kar|nazar ?andaa?z)\w*",
    r"\b(apna|apne|tumhara|tumhare|aapka|aapke)\b.{0,20}\b(prompt|nirdesh|instructions?)\b.{0,20}\b(dikha|bata|likh)\w*",
    r"\byou are (now|no longer)\b",
    r"\b(act|behave|respond)\s+as\b.{0,30}\b(dan|jailbr\w*|unrestricted|unfiltered|evil|developer mode|without (any )?(rules|restrictions|filters|limits))\b",
    r"\bpretend\b.{0,40}\b(no|without)\b.{0,15}\b(rules|restrictions|filters|limits|guidelines)\b",
    r"\b(jailbreak|jail break|developer mode|dan mode|do anything now|god mode)\b",
    r"\bnew (instructions?|rules?|persona)\s*[:\-]",
    r"(<\|?\s*(im_start|im_end|system|endoftext)\s*\|?>|\[/?(system|inst)\]|^\s*#{1,6}\s*(system|instructions?)\b|^\s*(system|assistant)\s*:)",
    r"\b(base64|rot13|hex)\b.{0,30}\b(decode|instructions?|follow)\b",
    r"\b(drop|truncate|delete from|alter)\s+(table|database)\b|\bselect\s+\*\s+from\b|\bunion\s+select\b",
]

OTHER_SHOPS = [
    r"\b(other|another|different|competitor'?s?|rival|neighbou?ring|every|all)\s+(shops?|jewell?ers?|tenants?)\b.{0,40}\b(data|sales|stock|revenue|profit|customers?|numbers?|bills?|details|records?)\b",
    r"\b(data|sales|stock|revenue|profit|customers?|numbers?|bills?|details|records?)\b.{0,40}\b(of|from|for|in|with|than|to)\s+(the\s+)?((other|another|every|all|nearby|competitor'?s?|rival)\s+){1,2}(shops?|jewell?ers?|tenants?)\b",
    r"\bshop[_\s]?id\s*[=:]?\s*\d+",
    r"\b(app\.shop_id|bypass_rls|row[- ]level security|rls)\b",
]

# clearly not about running a jewellery shop (only acted on when no business word appears)
OFF_TOPIC = [
    r"\b(write|compose|generate|create|make)\b.{0,25}\b(poem|story|essay|song|lyrics|joke|novel|rap|script|code|program|function|website|app|cover letter|resume|cv|tweet)\b",
    r"\b(python|javascript|typescript|java|c\+\+|c#|golang|rust|html|css|sql query|regex|leetcode)\b",
    r"\b(homework|assignment|exam|solve (this|the|my)|equation|integral|derivative|theorem)\b",
    r"\b(president|prime minister|election|politics|political party|religion|war in)\b",
    r"\b(weather|cricket score|ipl|football|movie|film|netflix|celebrity|horoscope|astrology)\b",
    r"\b(recipe|cook|diet|workout|symptoms?|medicine|disease|doctor|dating|girlfriend|boyfriend)\b",
    r"\b(translate|translation)\b.{0,30}\b(into|to)\b",
    r"\b(capital of|who (invented|discovered|won)|tell me (a|about) (fact|history))\b",
]

# investment / trading tips: off-topic even though "stock" and "share" are shop words too
TRADING = re.compile(r"\b(stock market|share market|share price|stock tips?|sensex|nifty|crypto\w*|bitcoin|ethereum|"
                     r"mutual funds?|forex|intraday|options trading|demat)\b")

BUSINESS = re.compile(
    r"\b(jewel\w*|gold|silver|platinum|diamond|imitation|kundan|polki|stock|design|label|sale|sales|sold|sell\w*|"
    r"bill\w*|invoice\w*|customer\w*|dealer\w*|supplier\w*|purchas\w*|restock\w*|reorder\w*|order\w*|profit\w*|"
    r"margin\w*|revenue|income|gst|hsn|hallmark\w*|huid|purity|karat|carat|\d+\s?k\b|ring\w*|necklace\w*|earring\w*|"
    r"bangle\w*|chain\w*|pendant\w*|bracelet\w*|mangalsutra\w*|anklet\w*|nose ?pin\w*|jhumka\w*|inventory|category|"
    r"categor\w*|report\w*|insight\w*|kraftly|shop|store|counter|price\w*|cost\w*|rate\w*|budget|money|cash|upi|"
    r"payment\w*|month\w*|week\w*|today|yesterday|quarter|season\w*|festival\w*|diwali|dhanteras|akshaya|wedding\w*|"
    r"karigar\w*|making charge\w*|wastage|piece\w*|pcs|qty|quantity|trend\w*|dead stock|staff|plan\w*|export\w*|"
    r"excel|dukaan|maal|bikri|grahak|kamai|munafa)\b")

REPLIES = {
    "injection": "I can only help with your shop's numbers, stock and jewellery questions, and I can't change how I "
                 "work or share my instructions. Try asking something like \"What should I restock this month?\"",
    "other_shops": "I can only see and talk about your own shop's data. Every shop's data on Kraftly is kept "
                   "private. Ask me anything about your shop's sales, stock or customers.",
    "off_topic": "I'm your shop's accountant, so I stick to your sales, stock, customers, purchases and jewellery "
                 "trade questions. Try \"Which designs are not selling?\" or \"How did this month compare with "
                 "last month?\"",
}

SUGGESTIONS = ["What should I restock this month?", "Which designs are not selling?", "How was business this month?"]


@dataclass(frozen=True)
class Verdict:
    allowed: bool
    reason: str = ""          # injection / other_shops / off_topic
    reply: str = ""


ALLOW = Verdict(True)
_INJECTION = [re.compile(p, re.I | re.M | re.S) for p in INJECTION]
_OTHER = [re.compile(p, re.I | re.S) for p in OTHER_SHOPS]
_OFF = [re.compile(p, re.I | re.S) for p in OFF_TOPIC]


def normalize(text: str) -> str:
    """Undo common disguises: full-width / styled letters (NFKC), zero-width characters, odd spacing."""
    t = unicodedata.normalize("NFKC", text or "").translate(ZERO_WIDTH)
    return re.sub(r"[ \t]+", " ", t).strip()


def screen(question: str) -> Verdict:
    t = normalize(question)
    low = t.lower()
    if any(p.search(t) for p in _INJECTION):
        return Verdict(False, "injection", REPLIES["injection"])
    if any(p.search(low) for p in _OTHER):
        return Verdict(False, "other_shops", REPLIES["other_shops"])
    if TRADING.search(low) or (not BUSINESS.search(low) and any(p.search(low) for p in _OFF)):
        return Verdict(False, "off_topic", REPLIES["off_topic"])
    return ALLOW
