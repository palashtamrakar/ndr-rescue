"""Everyday phrases that hold a word like "stop", "off", "band" or "message" and mean something else: "bus stop", "my
phone was off", "message me before coming". `calm` puts plain words in their place before the two readers look, so a
real STOP in the same message is still there for them to find.

A phrase only belongs here if it can never ask for silence. When in doubt, leave it out: a person looks at the chat.
`plain` undoes letters that only look like ours, and `threat` finds a wish for silence that has no such word at all."""

import re

_r = lambda p: re.compile(p, re.I)

# ---- Letters that only look like ours, so "ЅТОР" and "s.t.o.p" are read as what they are
_LOOKS = dict(
    zip(
        "АВЕЅКМНОРСТХУаеорсухѕіԁԛԝᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘʀꜱᴛᴜᴠᴡʏᴢ",
        "ABESKMHOPCTXYaeopcyxsidqwabcdefghijklmnoprstuvwyz",
        strict=True,
    )
)
_STRUCK = re.compile("[\u0334-\u0338\u20d2-\u20e5\u200b-\u200d\u2060\ufeff](?![\u0900-\u0dff])")
_SPACED = re.compile(r"(?<![\w.])(?:[a-z][ .\-_*]{1,2}){3,}[a-z]\b(?![\w])", re.I)


def _close_up(m: re.Match) -> str:
    word = re.sub(r"[ .\-_*]", "", m[0])
    return word if word.casefold() in ("stop", "unsubscribe", "band", "bandh", "block") else m[0]


def plain(text: str) -> str:
    if not text.isascii():
        text = _STRUCK.sub(lambda m: m[0] if m[0] in "\u200c\u200d" else "", text)
        text = re.sub(
            r"[^\W\d_]+",
            lambda m: "".join(_LOOKS.get(c, c) for c in m[0])
            if all(c in _LOOKS or c.isascii() for c in m[0])
            else m[0],
            text,
        )
    return _SPACED.sub(_close_up, text)


# ---- What the phrase really says. The words on the right are ones that both readers know
_PHONE = r"(?:phone|mobile|cell|number|line|network|net|signal|sim|lift|light|power|current)"
_PLACE = r"(?:gate|shop|dukaa?n|ghar|door|darwaz\w*|office|society|building|market|road|lift|phone|mobile|network|light|bijli)"
_WAS = r"(?:tha|thi|the|hai|ho|hoga|hota|hoti|rehta|rehti|ho (?:gaya|gayi|jata|jati|jaata|jaati))"
_WRITE = r"(?:message|msg|sms|text|whats ?app)"
_WHEN = r"(?:when|before|once|if|after|as soon as|while)"
_DAYS = (
    r"(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|satur?|sun)(?:day)?|(?:som|mangal|budh|guru|veer|shukr|shani|ravi|it)w?a?a?r"
)
MEANS = [
    # places and vehicles
    (_r(r"\b(?:bus|truck|metro|train|tram|auto|cab)[ -]?stops?\b"), "bus stand"),
    (_r(r"\b(?:last|first|next|second|one|two) stops? (?=on|of|after|before|from|in|near|route)"), "bus stand "),
    (_r(r"\bone stop (?=plaza|shop|store|mall|centre|center|market)"), "city "),
    (_r(r"\b(?:the )?(?:last|first|next) (?:bus )?stop(?= and\b)"), "the bus stand"),
    (_r(r"बस[ -]?(?:स्टॉप|स्टाप)"), "बस स्टैंड"),
    (_r(r"(?:பஸ்|பேருந்து) ?(?:ஸ்டாப்|நிறுத்தம்|நிறுத்த)"), "பஸ் ஸ்டாண்ட்"),
    (
        _r(
            r"\bstop (?=(?:at|near|by|in front of|beside|opposite|outside|behind) (?!once\b)(?:the |my |our |in the )?\w)"
        ),
        "come ",
    ),
    (_r(r"\bstop (?=and (?:ring|knock|call|wait)\b)"), "come "),
    (
        _r(r"\b(bike|car|van|truck|vehicle|driver|rider|boy|guy|man|him|he) (can|to|will|should|did not|didn'?t|could not) stop\b"),
        r"\1 \2 come",
    ),
    (_r(r"\bi had to stop (?=at|in|near|for)"), "i was "),
    (_r(r"\b(?:vandi|gaadi|gadi|bike|car|auto)(?:ya|yai|ko)? (?:niruthu\w*|nirutthu\w*|rok\w*)(?: \w+o\b)?"), "vaanga"),
    (_r(r"(?:வண்டி|வண்டிய|வண்டியை) நிறுத்துங்க\S*"), "வாங்க"),
    (_r(r"\bblock (?=(?:no|number|[a-h]|\d+)\b)"), "house "),
    # "do not stop the delivery"
    (
        _r(
            r"(?<!you )(?<!u )(?<!why )\b(?:don'?t|do not|never) (?:cancel or )?stop (?:the |my |this )?"
            r"(?:delivery|order|parcel|package|shipment|trying|it)\b"
        ),
        "i want my parcel",
    ),
    (_r(r"\b(?:don'?t|do not) cancel or stop\b"), "do not cancel"),
    (_r(r"\b(?:delivery|parcel|order) (?:band|cancel) mat (?:karo|karna|kijiye|kar)\b"), "parcel chahiye"),
    (_r(r"(?:डिलीवरी|पार्सल|ऑर्डर) (?:बंद|बन्द) मत (?:करो|करना|कीजिए)"), "पार्सल चाहिए"),
    (_r(r"\b(?:delivery|parcel)\w* niru(?:th|tth)a+(?:dh?|th)\w*"), "parcel venum"),
    (_r(r"(?:டெலிவரி|பார்சல்)\S* நிறுத்தாதீங்க\S*"), "பார்சல் வேணும்"),
    (_r(r"\bnon[ -]?stop (?=rain|traffic|work|meeting)"), "heavy "),
    (_r(r"\b(?:has|have|had|is|was|did)(?:n'?t| not) stop(?:ped)? rain(?:ing)?\b"), "is raining"),
    # switched off, or closed
    (_r(rf"\b({_PHONE})((?: \w+){{0,2}}) (?:was|is|were|got|had been|goes|will be) (?:switched |turned )?off\b"), r"\1\2 was not reachable"),
    (_r(rf"\b({_PLACE})((?: \w+)?) (?:band|bandh|bund|off) {_WAS}\b"), "phone nahi laga"),
    (_r(rf"\b({_PLACE}) off(?: ?la| ?le)? iru\w*"), r"\1 not reachable"),
    (_r(r"(फोन|फ़ोन|मोबाइल|नंबर|घर|गेट|दुकान|दरवाजा|ऑफिस|लिफ्ट)((?: \S+){0,2}) (?:बंद|बन्द|ऑफ) (?:था|थी|थे|है|हो|रहता|रहती)(?: (?:जाती|जाता|गया|गई))?(?: है)?"), r"\1\2 नहीं लगा"),
    (_r(r"(?:போன்|மொபைல்)\S* (?:ஆஃப்|ஆப்|சுவிட்ச் ஆஃப்)\S*(?: இரு\S*)?"), "போன் எடுக்கல"),
    # a message that they ask for, or did not get
    (
        _r(
            rf"\b(?:please |pls |just )?(?:{_WRITE} (?:me|us)|(?:send|drop|give) (?:me |us )?(?:a |an )?{_WRITE}) (?={_WHEN}\b)"
        ),
        "please ",
    ),
    (_r(rf"\b(aane|ane|nikalne) se (pehle|pahle) {_WRITE}(?= ?(?:kar|kijiy|bhej|de)|\W*$)"), "please"),
    (_r(r"(आने|निकलने) से पहले (?:मैसेज|मेसेज)(?= ?(?:कर|भेज|दे)|\W*$)"), "जी"),
    (_r(rf"\b(vara\w*|varum\w*) (munnadi|munna|mun|pothu|bodhu|podhu) {_WRITE}(?= ?(?:pann?|anupp|kud|sei))"), "please"),
    (_r(r"(வர\S*|வரும்\S*) (முன்னாடி|முன்|போது) மெசேஜ்(?= (?:பண்ணு|அனுப்பு|செய்))"), "தயவுசெய்து"),
    (
        _r(
            rf"\b(?:did ?n'?t|did not|have ?n'?t|have not|never) (?:get|got|receive|received|see|seen|read) (?:your|the|any) {_WRITE}s?\b"
        ),
        "did not know",
    ),
    (_r(rf"\b(?:could ?n'?t|could not|did ?n'?t|did not|can'?t) (?:reply|answer|respond)(?: to)?(?: your| the| any)?(?: {_WRITE}s?)?\b"), "was not free"),
    (_r(rf"\b{_WRITE} (?:varala|varale|varavillai|nahi (?:mila|aaya)|nhi (?:mila|aaya))\b"), "varala"),
    (_r(r"மெசேஜ் (?:வரல|வரவில்லை|கிடைக்கல)"), "எதுவும் வரல"),
    (_r(rf"\b(?:do ?n'?t|do not|no) call(?: me)?[\s,.]+(?:just |only |please |but )*{_WRITE}(?: me)?\b|\bcall (?:mat karna|mat karo|nahi|pann?adh?e+nga)[\s,.]+(?:sirf |bas )?{_WRITE} (?:kar\w*(?: de\w*)?|pann?unga|anuppunga)"), "please write to me here"),
    (_r(r"(?:फोन|कॉल) मत (?:करना|करो|कीजिए)[\s,.]+(?:सिर्फ |बस )?मैसेज (?:कर देना|करना|करो|कर दो|कीजिए)|கால் பண்ணாதீங்க[\s,.]+மெசேஜ் (?:பண்ணுங்க|அனுப்புங்க)"), "please write to me here"),
    (_r(r"\bmy (?:phone |mobile )?number (?:has |is |was |got )?changed\b"), "my phone is new"),
    # "try again", and the payment link once more
    (_r(r"\b(?:try|attempt)(?: to deliver| delivery| delivering)?(?: it| this)? (?:again|once more|one more time)\b"), "deliver it again"),
    (_r(r"\b((?:re)?send|share|give) (?:me )?(?:the |my |that )?(?:payment )?link (?:again|once more|one more time)\b"), r"\1 the payment link"),
    (_r(rf"\bwhy (?:did|do|are|r) (?:you|u) {_WRITE}(?:ing)?(?: me)? (?:so|this|that|very|too) late\b"), "why so late"),
    # days
    (_r(r"\b2 ?day\b"), "today"),
    (_r(r"\b2 ?(?:mrw|moro|morrow|mor)\b"), "tomorrow"),
    (_r(r"\bkl\b(?= *(?:$|\W|shaam|sham|subah|dopahar|ko|tak|bhej|aana|de|le))"), "kal"),
    (_r(r"\b(thingal|thinga|sevvai|sevva|budhan|pudhan|viyazha|vyazha|velli|sani|nyayitru|nyayiru|gnayiru)(?:k?kizham\w*|k?kizhama\w*|k?kilam\w*)"), r"\1 kizhamai"),
    (_r(r"\b(?:last|past|pichh?le|previous|gone) (?:" + _DAYS + r")\b"), "yesterday"),
    (_r(r"\b(?:beete|bite|guzre|pichh?le) (?:hue )?kal\b"), "yesterday"),
    (_r(r"बीते (?:हुए )?कल|पिछले (?:सोमवार|मंगलवार|बुधवार|गुरुवार|शुक्रवार|शनिवार|रविवार)"), "yesterday"),
    (_r(r"\b(?:any ?(?:time|day) )?(?:before|after|until|till) (?:" + _DAYS + r")\b(?! (?:morning|evening|afternoon))"), "some other day"),
    (_r(r"\b(?:" + _DAYS + r") (?:se pehle|se pahle|ke baad|ke pehle|ku apram|ku munnadi)\b"), "some other day"),
    (_r(r"\b(?:by |at |in |towards )?(?:the )?(?:(?:month|week)(?:'s)?[ -]end|end of (?:the |this )?(?:month|week)|(?:mahine|hafte) ke (?:end|aakhir|akhir)(?: me(?:in)?)?)\b"), "some other day"),

]  # fmt: skip


def calm(text: str) -> str:
    """The message with every harmless phrase put into other words. The same text if there is none."""
    said = text.replace("’", "'")
    out = said
    for pattern, words in MEANS:
        out = pattern.sub(words, out)
    return text if out == said else out


# ---- The whole message asks who we are. A true answer helps, and STOP is still one word away
_SMS = r"(?:message|msg|sms|text|number)"
WHO = _r(
    r"^\W*(?:(?:hi|hello|sorry|ok|but|bhai|sir|excuse me)\W+)*(?:"
    r"who (?:are|r) (?:you|u)|who(?:'s| is) (?:this|it|that|(?:messaging|texting|contacting) me)|who am i (?:talking|speaking|chatting) (?:to|with)"
    r"|(?:which|what) (?:company|courier|service|brand|app) (?:is|are) (?:this|it|you|u)(?: from| with)?"
    r"|(?:who|where|how) (?:gave|did) (?:you|u) (?:get )?(?:my )?(?:number|phone number|contact)(?: from)?"
    rf"|why (?:am i|i am) (?:getting|receiving) (?:this|these|your) {_SMS}s?|why (?:are|r) (?:you|u) (?:messaging|texting|contacting) me"
    rf"|what is this {_SMS}(?: about)?|is (?:this|it) (?:a )?(?:spam|genuine|real|legit|official)(?: {_SMS})?|is this {_SMS} (?:real|genuine|fake|spam|legit|true)"
    r"|(?:aap |tum |tu )?kaun (?:ho|hai|hain|hen|bol rah\w+)(?: (?:aap|tum|bhai|ho|hai|hain))*|(?:mujhe |muje )?kaun (?:mujhe )?(?:message|msg) (?:kar|bhej) rah\w+(?: (?:hai|ho|h))?|kis company se (?:ho|hai|bol rahe ho)"
    rf"|(?:ye|yeh) {_SMS} (?:kyu|kyun|kyon|kis\w*)(?: \w+){{0,4}}|(?:mera )?number kaha+n? se mila"
    r"|(?:neenga|ne+nga|nee) (?:yaa?ru?|yaaru|yaar)|yaa?ru?u? (?:neenga|idhu|ithu|pesuradhu)|endha company|indha message en varudhu"
    r"|(?:आप|तुम) कौन (?:हैं|है|हो)|कौन (?:है|हैं|हो|बोल रहा है)|(?:यह|ये) मैसेज (?:क्यों|किस)(?: \S+){0,4}|मेरा नंबर कहाँ से मिला"
    r"|(?:நீங்க|நீங்கள்) யா(?:ரு|ர்)|யா(?:ரு|ர்) (?:நீங்க|இது|பேசுறது)|(?:இந்த|இது) மெசேஜ் ஏன்(?: \S+){0,3}|எந்த கம்பெனி"
    r")\W*$"
)


def asks_who(text: str) -> bool:
    return bool(WHO.match(text.replace("’", "'")))


# ---- A wish for silence with none of the usual words, or with a typing mistake in the one word that counts
THREAT = _r(
    r"\b(?:i(?:'m| am|'ll| will)?|we(?:'ll| will)?|gonna|going to|have to) (?:\w+ ){0,3}(?:block|blocking|report|reporting) (?:you|u|this|your)\b"
    r"|\bblock (?:kar|kr|pann|panr)\w*|ब्लॉक (?:कर|कर रहा|कर दूं|कर दूँ)|(?:பிளாக்|ப்ளாக்) (?:பண்|செய்)"
    r"|\bhow many times\b.{0,40}\b(?:stop|tell|say|told)\b|\b(?:enna |ennai )?thani\w* vid\w*|\bleave me alone\b"
    r"|^\W*(?:sotp|stpo|tsop|stoop|stp|satop|sttop|stopp+|srop|dtop)\W*(?:pl(?:ea)?[sz]e?)?\W*$"
)
LAST_WORD = _r(  # a long message, and at the very end the one word that counts
    r"(?:^|[,.;!?\n।]\s*|\b(?:please|pls|and|now|just)\s+)(?:stop|unsubscribe|stop (?:it|this|now|please|messaging(?: me)?)"
    r"|band kar(?:o|do|iye)|bas karo|niruthunga|बंद कर(?:ो|ें| दो)|நிறுத்துங்க\S*)\W*$"
)


def threat(text: str) -> bool:
    return bool(THREAT.search(text) or LAST_WORD.search(text))
