"""The support chat's "AI helper" (ported from the prototype's botReply). Plain Python, no Django imports.

One copy of the rules, used by the floating chat and by the Support thread on the Messages page,
so both always give the same answer and both are saved in the same SupportChat.
"""

GREETING = ("Hi! I'm an AI helper for this website. Tap a question below or type your own. "
            "For legal advice, a real person from Atty. Shine's office will help you.")
HANDOFF_SYS = "Connected to the Legal Assistance Team. A real person will reply during office hours (Mon – Fri, 9 AM – 5 PM)."
HANDOFF_STAFF = "Good day! Please tell us briefly what happened, and we'll guide you on the next step."
LEGAL_REPLY = ("That sounds like a legal question. I'm an AI helper for using this website, so I can't give legal advice. "
               "Tap \"Talk to a real person\" and someone from Atty. Shine's office will help you.")
SORRY = "Sorry, I didn't get that. Here are things I can help with:"
GIBBERISH_MSG = "That message does not look like real words, so it was not sent. Please try again."

LEGAL_WORDS = ["salary", "sahod", "kaso", "case", "harass", "annul", "land", "lupa", "sue", "demanda", "abuse",
               "rights", "contract", "debt", "utang", "police", "vawc", "custody", "evict", "fired", "tanggal",
               "illegal", "legal advice", "lawyer", "scam", "threat"]


def bot_reply(text, faqs):
    """Return (reply, show_faq_list). faqs = [{"question", "answer", "keywords"}, ...]."""
    q = (text or "").strip().lower()
    for f in faqs:                                   # a tapped "Common questions" button sends the question itself
        if f["question"].strip().lower() == q:
            return f["answer"], False
    if any(word in q for word in LEGAL_WORDS):
        return LEGAL_REPLY, True
    for f in faqs:
        for key in (f.get("keywords") or "").split(","):
            key = key.strip().lower()
            if key and key in q:
                return f["answer"], False
    return SORRY, True
