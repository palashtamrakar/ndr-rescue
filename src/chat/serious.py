"""Reports that a person must read at once: safety, fraud, the law, a damaged or opened parcel, and lost money. A
plain wish for a refund is not one: the bot answers that itself.

A list of words, not a type for the classifier: there are no examples to train on, and a report that is missed costs
far more than a needless case. It runs after the check for a STOP and sends nothing itself."""

import re

_r = lambda *parts: re.compile("|".join(parts), re.I)

# Who did it. Many words below only count together with one of these ("the driver hit me", not "it hit me").
_STAFF = (
    r"(?:deliver\w*|courier|rider|driver|agent|executive|boy|guy|man|ladk[ae]|aadmi|aal|aalu|payyan|staff|he|him"
    r"|woh?|usne|unhone|avan|avar|डिलीवरी|ड्राइवर|कूरियर|लड़क\w*|आदमी|उसने|उन्होंने|டெலிவரி|டிரைவர்|கொரியர்|ஆள்|பையன்|அவர்|அவன்)"
)
_NEAR = r"[^.!?।\n]{0,60}"

SAFETY = _r(
    r"\b(?:mis ?behav\w*|molest\w*|harass\w*|assault\w*|abused|abusing|groped|stalk\w*|threat(?:en\w*|s)?|badtame+[sz]\w*"
    r"|bat(?:ta)?mee[sz]\w*|chhed\w*|dhamk\w*|gaali\w*|gali (?:di|de|diya|dene)|miratt\w*|mirat+in\w*|thittin\w*|thittu?raa\w*)\b",
    rf"\b{_STAFF}\b{_NEAR}\b(?:(?:hit|slapp?\w*|beat|punch\w*|push(?:ed|ing)|attack\w*|touched|hurt|injured|follow(?:ed|ing)) (?:me|my|us|our|him|her)"
    r"|(?:was|is|came|were) (?:\w+ )?drunk|mara|maar[ae]|mujhe maar\w*|adi(?:ch\w*|tt\w*)|shout\w* at|yell\w* at"
    r"|(?:was|is|very|so) (?:rude|abusive|aggressive)|(?:forced|broke) (?:his way )?in\w*)\b",
    r"\b(?:feel|felt|feeling|am|are|not) (?:\w+ )?(?:un)?safe\b(?<!am safe)(?<!are safe)(?<!feel safe)",
    r"बदतमीज़?|बदसलूकी|छेड़|धमक|गाली|मारपीट|थप्पड़|(?:ने|मुझे) (?:\S+ )?मारा|மிரட்ட|திட்டி|அடிச்ச|அடித்த|தகராறு|தவறாக நட|தப்பா நட",
)
FRAUD = _r(
    rf"\b(?:asked|asking|wanted|demand\w*|took|gave|shared|told|maang\w*|mang\w*|manga|kett\w*|ket+[ae]\w*|kekk\w*)\b{_NEAR}"
    r"\b(?:otp|pin number|atm pin|upi pin|cvv|password|card (?:number|details))\b",
    r"\b(?:otp|cvv|password|upi pin|card (?:number|details))\b"
    r"[^.!?।\n]{0,25}\b(?:asked|maang\w*|mang\w*|manga|liya|le liya|kett\w*|ket+[ae]\w*|kekk\w*|vaang\w*)\b",
    r"\b(?:asked|asking|demand\w*|wanted|maang\w*|mang\w*|kett\w*|ket+[ae]\w*)\b" + _NEAR + r"\b(?:extra (?:money|cash|charge\w*)|bribe|tip|rishwat|lanjam)\b",
    r"\bextra (?:paise|paisa|kaasu|panam)\b" + _NEAR + r"\b(?:maang\w*|mang\w*|liya|liye|kett\w*|ket+[ae]\w*|vaang\w*)\b",
    r"\b(?:i (?:was|have been|got|am being)|been|got) (?:scammed|cheated|defrauded|looted|robbed)\b|\b(?:cheated|scammed|looted|robbed) (?:me|us)\b",
    r"\b(?:this is|it is|it's|its|you are|you're|u r|they are|such) (?:\w+ ){0,3}(?:fraud\w*|scam\w*|cheat\w*|fake (?:company|delivery|parcel|message))\b",
    r"\b(?:fraud|scam|cheating|dhokha|dhoka)\b" + r"[^.!?।\n]{0,20}\b(?:ho gaya|hua|hui|kiya|kar rahe|company|hai|panni\w*|panra\w*|pannit\w*|aayiduch\w*)\b",
    r"\b(?:stole|stolen|theft|chori|chura liya|thirud\w*|tirud\w*|yemat\w*|emaat\w*|ematt\w*)\b",
    r"(?:ओटीपी|OTP|पासवर्ड|पिन)[^.!?।\n]{0,25}(?:मांग|माँग|पूछ|लिया)|धोखा|फ्रॉड|ठगी|चोरी|चुरा|रिश्वत"
    r"|(?:ஓடிபி|OTP|பாஸ்வேர்ட்)[^.!?।\n]{0,25}(?:கேட்|வாங்)|ஏமாத்|ஏமாற்ற|மோசடி|திருட|திருடி|லஞ்சம்",
)
LEGAL = _r(
    r"\b(?:legal (?:action|notice|case)|lawyer|advocate|consumer (?:court|forum|helpline)"
    r"|(?:go to|going to|take (?:you|this|it) to|see you in|in) (?:the )?court|(?:file|filing|register) (?:a |the )?(?:police |court )?case|case (?:kar ?d\w+|karun?g\w+|kareng\w+|karoong\w+|file kar\w*|thok\w*)|court (?:case|notice|me|mein|jaunga|jaungi|jayenge|la|poven|povom)"
    r"|sue (?:you|them|the)|suing|(?:file|lodge|register) (?:an? )?fir|fir (?:darj|file|lodge|likhwa\w*)|(?-i:FIR)|police|polic[ea]|pulis|cyber ?(?:crime|cell)|vakil|vakeel|vakkeel|nyayalay\w*|needhi ?mandr\w*|kaaval ?thurai)\b"
    r"(?! (?:station|line|colony|road|quarters?|ground|chow?ki|chowk|circle|lines?|parade))",
    r"(?:पुलिस|कोर्ट|अदालत|वकील|कानूनी|क़ानूनी|एफआईआर)(?! (?:स्टेशन|लाइन|कॉलोनी|रोड|चौकी))"
    r"|(?:போலீஸ்|காவல்துறை|வக்கீல்|வழக்கு|நீதிமன்ற\S*|சட்ட நடவடிக்கை)(?! (?:ஸ்டேஷன்|நிலையம்|குடியிருப்பு))",
)
_PLACE_NEAR = _r(r"\b(?:near|opp\w*|behind|beside|next to|ke paas|ke samne|pakkath\w*|kitta|arugil)\b[^.!?]{0,25}\b(?:court|police)\b")
_GOODS = r"(?:parcel|packet|package|pack|box|item|items|product|order|seal|saman|samaan|dabba|porul|पार्सल|पैकेट|डिब्बा|सामान|सील|பார்சல்|பாக்ஸ்|பொருள்|சீல்)"
DAMAGE = _r(
    rf"\b{_GOODS}\b{_NEAR}\b(?:damaged|broken|open(?:ed)?(?! (?:box|and check|before|it|first))|torn|tampered|empty|leak\w*|crushed|missing|wet"
    r"|toot[ai]\w*|tuta|phata|khula|khali|gayab|udan\w*|udai\w*|odan\w*|kizhin\w*|kaal?iya|kaanom|kaanum)\b",
    rf"\b(?:damaged|broken|torn|tampered|empty|crushed|toota|tuta|phata|khula|khali|udan\w*) (?:hua )?{_GOODS}\b",
    r"\b(?:items?|things?|something|products?) (?:is|are|was|were|went) missing\b|\b(?:wrong|different) (?:item|product|parcel) (?:was |is |has )?(?:come|came|deliver\w*|sent|inside)\b",
    r"(?:पार्सल|पैकेट|डिब्बा|सामान|सील)[^.!?।\n]{0,30}(?:टूट|फट|खुला|खाली|गायब|खराब)"
    r"|(?:பார்சல்|பாக்ஸ்|பொருள்|சீல்)[^.!?\n]{0,30}(?:உடை|கிழி|திறந்த|காலி|காணோம்|சேதம்)",
)
MONEY = _r(
    r"\b(?:money|amount|cash|payment|rs\.?|rupees?|rupaye|paisa|paise|panam|kaasu|₹ ?\d[\d,]*|\d[\d,]* ?(?:rs|rupees))\b[^.!?।\n]{0,40}"
    r"\b(?:deducted|debited|charged twice|(?:paid|taken|gone|cut) (?:twice|two times|already|double)|kat (?:gaya|gaye|gayi|liya)|kata|do baar|2 baar"
    r"|rendu (?:thadav\w*|murai|time)|cut a(?:a|i)\w*|pidich\w*|eduthu\w*)\b",
    r"\b(?:deducted|debited|charged|paid|payment|cut) (?:\w+ ){0,3}(?:twice|two times|2 times|double|do baar|rendu (?:thadav\w*|murai))\b",
    r"\b(?:not|never|did ?n'?t) (?:yet )?(?:got|get|received|receive) (?:\w+ ){0,3}(?:refund|money back)\b",
    r"\brefund (?:is |was |has |have )?(?:still |yet )?(?:not (?:received|come|credited|given|done)|nahi (?:mila|aaya|hua)|nhi (?:mila|aaya|hua)|varala|varavillai)\b",
    r"(?:पैसे|पैसा|रुपये|रकम)[^.!?।\n]{0,25}(?:कट |कटे|कटा|कट$|दो बार)|रिफंड नहीं (?:मिला|आया)"
    r"|(?:பணம்|காசு|ரூபாய்)[^.!?\n]{0,25}(?:கட் ஆ|ரெண்டு|இரண்டு|இரு முறை|பிடிச்ச|பிடித்த)|ரீஃபண்ட் (?:வரல|வரவில்லை|கிடைக்கல)",
)
KINDS = (("safety", SAFETY), ("fraud", FRAUD), ("legal", LEGAL), ("damage", DAMAGE), ("money", MONEY))

_FAKE = r"(?:scam\w*|fraud\w*|fake|spam|real|genuine|original|legit\w*|asli|nakli|true|unmai\w*|poi|poiya|dhokha)"
IS_IT_REAL = _r(
    rf"^\W*(?:(?:hi|hello|sorry|ok|wait|bro|sir)\W+)*(?:is|are|r|was) (?:this|it|that|u|you|these|they)\b[^.!?\n]{{0,40}}\b{_FAKE}\b",
    rf"\b(?:kya|kahi+n?|idhu|ithu|how do i know|sure)\b[^.!?\n]{{0,40}}\b{_FAKE}\b(?:[^.!?\n]{{0,12}}\?|\W*(?:hai|hain|ho|h)?\W*$)",
    rf"\b{_FAKE}\b(?: \w+){{0,2}} ?(?:\?|ah\b\W*$|aa\b\W*$|or not\b|ya nahi\b|hai kya\b)",
    r"(?:फ्रॉड|फ्राड|असली|नकली|फर्जी|सच|धोखा)\S* (?:है|हैं|तो नहीं) ?(?:क्या|ना|न)?\W*\?|(?:फ्रॉड|फ्राड|असली|नकली|फर्जी)\S* (?:है|हैं) क्या(?!\w)",
    r"(?:क्या|कहीं)[^.!?।\n]{0,40}(?:फ्रॉड|असली|नकली|फर्जी|सच|धोखा)|(?:உண்மை|மோசடி|ஃப்ராடு|போலி)\S*(?:யா|வா|தானா)\W*$",
)
A_HUMAN = _r(r"\b(?:human|person|people|insaan|insan|manush\w*|aadmi|bot|robot)\b", r"इंसान|आदमी|रोबोट|बॉट|மனுஷ|மனித|ஆளா|ரோபோ")
NOT_SO = _r(
    r"\b(?:no|not|never|don'?t|do not|isn'?t|wasn'?t|without|nothing|if|in case|agar)\b(?: \w+){0,3} (?:damaged?|broken|threat\w*|misbehav\w*"
    r"|stolen|fraud|scam|police|court|legal|open(?:ed)?|missing|deducted|rude)\b"
)


IS_IT_A_BOT = _r(
    r"^\W*(?:(?:hi|hello|sorry|ok|wait|bro|sir)\W+)*(?:are|r|is) (?:you|u|this|it) (?:an? )?(?:real )?(?:ro|chat)?(?:bot|ai|machine|automated|automatic)\b\W*$"
    r"|^\W*(?:aap |tum |kya |ye |yeh |neenga |nee |idhu )+(?:ek |oru )?(?:ro|chat)?bot(?:-?aa?)?(?: (?:ho|hai|hain))?(?: kya)?\W*$",
    r"^\W*(?:क्या )?(?:आप|तुम|यह|ये) (?:एक )?(?:रोबोट|बॉट|मशीन) (?:हैं|है|हो)(?: क्या)?\W*$|^\W*(?:நீங்க|நீங்கள்|இது) (?:ஒரு )?(?:ரோபோ|பாட்|மெஷின்)\S*\W*$",
)


def is_it_a_bot(text: str) -> bool:
    """Only the question itself. "I want a human, not a bot" asks for a person."""
    return bool(IS_IT_A_BOT.search(text))


def is_it_real(text: str) -> bool:
    """A doubt about us, such as "is this a scam?". A good question, not an insult and not yet a report."""
    text = text.replace("’", "'")
    return bool(IS_IT_REAL.search(text)) and not A_HUMAN.search(text)


def kind(text: str) -> str | None:
    """safety, fraud, legal, damage or money. None for everything else."""
    text = text.replace("’", "'")
    if is_it_real(text) or NOT_SO.search(text):
        return None
    for name, words in KINDS:
        if words.search(text) and not (name == "legal" and _PLACE_NEAR.search(text)):
            return name
    return None
