"""Rule-only classifier for customer replies after a failed delivery attempt.

predict(text) -> {"act", "day", "slot"}.  No model, no I/O, no third-party imports.

Pipeline: normalise -> tokenise -> map every token to concepts through one multi-script lexicon
(exact, then phonetic key, then bounded edit distance) -> resolve days/slots with negation and
tense -> ordered decision rules over concepts, clauses and distances.
"""

import re
import unicodedata

# ---------------------------------------------------------------- lexicon
# word = exact, word* = prefix, *word = anywhere in token (used for agglutinating Tamil)
LEXICON = r"""
NEG: nopes nop noo noooo nahh nehi naheen nahiin nhii noope negative இல்லீங்க* இல்லப்பா maaten vaanga_maaten சரியில்* nahin_ இல்லங்க* no not never nope nah cannot cant wont didnt doesnt dont isnt wasnt arent werent havent hasnt couldnt wouldnt shouldnt aint without none neither nothing nahi nahin nhi nai nahii naa bina नहीं नही नहि ना न बिना ना illa ille illai illainga illanga illama illaye illaiya இல்ல* *வில்லை *வில்ல *மாட்டேன் maaten matten maatten mudiyathu mudiyadhu mudiyala mudiyaadhu முடியாது* முடியல* முடியவில்லை kidayathu கிடையாது
DONT: *koodadhu* *koodathu* *koodaadhu* *கூடாது* avoid cannot_ dont mat matt मत nako *ாதீ* *ாதே *ாதிங்* *ாதிர்* *ாதீர்* *ாதிக கூடாது* koodathu koodadhu
STOP: refrain discontinue desist terminate suspend pause disable deactivate rukो bandkaro ruko रुको रुकिए बंदकरो *நிறுத் stop stopp stap stahp quit cease halt band bandh bund end स्टॉप स्टाप बंद बन्द रोको रोक रोकिए roko roko rok ஸ்டாப்* *நிறுத்* niruth* niruththu* nirutt* nipaat* நிப்பாட்* roko
ENOUGH: enough bas bass बस podhum pothum podum போதும்*
UNSUB: unsubscribe* unsub optout deregister stopall unfollow अनसब्सक्राइब अनसब्सक्राईब அன்சப்ஸ்க்ரைப்* dnd
MSG: broadcast sandesha bhejna_msg अपडेट* एसएमएस* chatting inbox forwards advertisement ads marketing spammy விளம்பர* அப்டேட்* मेल ईमेल message messages messaging messaged msg msgs msging mesg messege massage text texts texting texted sms smses whatsapp whatsapps watsapp whatsap wapp notification notifications notify alert alerts reminder reminders update updates communication communications communicate promotions promotional ping pinging pings mail mails email emails मैसेज* मेसेज* मेसज* मैसेज् संदेश* सन्देश* सूचना* एसएमएस व्हाट्सएप* व्हाट्सऐप* वॉट्सऐप* वाट्सएप* नोटिफिकेशन* अलर्ट* रिमाइंडर* sandesh sandes suchna seithi seidhi sethi செய்தி* *குறுஞ்செய்தி* மெசேஜ்* மெஸேஜ்* மெசேஜ* மெசெஜ்* மேசேஜ்* எஸ்எம்எஸ்* வாட்ஸ்அப்* வாட்ஸப்* வாட்ஸ்ஆப்* நோட்டிபிகேஷன்* நோட்டிஃபிகேஷன்*
CONTACT: cantact kontact samparka संपर्क* सम्पर्क* गोपनीय contact contacting contacted reach sampark संपर्क सम्पर्क कॉन्टैक्ट தொடர்பு* தொடர்புகொள்* thodarbu thodarpu kaantact
DISTURB: disturbed nuisance hassle sataana satao सताओ தொந்தர* தொல்ல* thondharav* disturbu டிஸ்டர்* pester tension disturb disturbing disturbance bother bothering annoy annoying irritate irritating harass harassing harassment pester pareshan pareshaan परेशान* तंग डिस्टर्ब tang thollai thollaiya tholla தொல்லை* தொந்தரவு* டிஸ்டர்ப்* thondharavu thontharavu
SPAM: spam spamming spammers spammer स्पैम ஸ்பேம்*
NUM: num no_ நம்பரை number numbers num nambar nambr numbar mobile नंबर* नम्बर* मोबाइल நம்பர்* நம்பரை* எண்* எண்ணை* *எண்ணை நம்பர* நம்பரு* details data contact_no
REMOVE: eduthudu* eduthidu* eduthuru* thookidu* cancel_number expunge purge wipe forget hataiye nikaliye mita* मिटा* हटवा* அகற்று* azhi* delete-pannu mute eduthuvidu* எடுத்துவிடு* எடுத்துரு* off nikalo thooku* தூக்கு* remove removed delete deleted erase exclude unregister block blocked blocking mute muted hata* hatao hatado hatana nikalo nikaldo nikaal* हटा* निकाल* डिलीट* ब्लॉक* ब्लाक रिमूव* neekku* neekk* neeku* நீக்* டெலீட்* டெலிட்* ரிமூவ்* பிளாக்* பிளாக
LISTW: பட்டியலில்* list database system records सूची लिस्ट पट्टியல் பட்டியல்* லிஸ்ட்* அட்டவணை
WRONGNUM: wrongnumber
ORDER: oder ordr oredr வாங்கின* vaangina* vaanginadhu order orders ordered ordering ordar ऑर्डर* आर्डर* ओर्डर* ஆர்டர்* ஆர்டர* ஆடர்* booked booking बुक purchase purchased mangwaya mangaya mangvaya mangaaya mangwai mangayi manga mangwana मंगवाया मंगाया मँगवाया मंगवाई मंगाई मँगाया मंगवाना order-ah ordre
PARCEL: parcel parcels package pkg packet pack item items product products shipment consignment courier saman samaan saamaan cheez cheej thing stuff box goods पार्सल* पैकेट* पैकेज* सामान* चीज* प्रोडक्ट कूरियर कोरियर பார்சல்* பார்சல* பொருள்* பொருளை* பாக்கெட்* பேக்கேஜ்* கூரியர்* porul saamaan saaman it
DELIVER: deliver delivered delivery deliveries delivering redeliver redelivery reattempt attempt attempted delivry dilivery deliver-pannu drop dropoff ship reschedule rescheduled schedule postpone डिलीवर* डिलिवर* डिलेवर* டெலிவரி* டெலிவர்* டெலிவரீ* deliverypannu
COME: aa come comes coming visit swing aana aao aaiye aaiyega aayiye aaye aajao aajana aaja aaega aayega ayega aayenge aaoge aaogi aayegi aayegaa ana aavo आना आओ आइए आइये आइएगा आ आएगा आयेगा आओगे आएंगे आजाओ आजाना आजाइए vaanga vango vanga varunga vaarunga vaarungal vaa vaango varuma varum varuvinga varuveenga varanum varalam varavum varuvanga வாங்க* வாருங்* வரவும் வரும் வருமா வா வருவீ* வரணும் வரலாம்* வர வந்து
SEND: send sending sent bring bringing give giving hand handover leave put bhej* bhijwa* bhijva* lao laao lana laana dena dedo dijiye dijiyega dijie dijega do de dedena dede daal rakh rakho rakhna rakhwa pahuncha* pahucha* भेज* भिजवा* लाओ लाना लाइए ले दे दो देना दीजिए दीजिएगा दीजिये दें रख* पहुंचा* पहुँचा* anup* anuppu* kudu* kodu* thaanga tharunga thanga kondu அனுப்* கொடு* குடு* தாருங்* தாங்க தாங்கள் கொண்டு* வைய்யுங்* வைங்க
WANT: virupam* virupp* ishtam விருப்பம்* இஷ்டம்* ichha इच्छा रुचि ruchi want wants wanted wanna need needed needs like interested chahiye chaiye chahie chaahiye chahta chahti chaheye chahia chahiyen चाहिए चाहिये चाहता चाहती चाहते चाहूंगा venum vendum venu vennum வேண்டும்* வேணும்* வேண்டுமா விரும்பு* venuma
NOWANT: venam venaam vendam vendaam venda vena venaanga vendaanga venanga vendanga uninterested வேண்டாம்* வேணாம்* வேண்டா வேண்டாங்* வேணா
NEEDH: zarurat jarurat jaroorat zaroorat ज़रूरत जरूरत आवश्यकता தேவை* thevai thevaiya thevay* thevaiye thevaiillai தேவையில்* 
NOTNEEDTA: தேவைப்படல* தேவைப்படாது* thevapadala thevaipadala thevapadathu thevaille thevayilla thevaillai thevailla தேவையில்* thevaiille
TAKE: swikar sweekar स्वीकार keep_ vaangala vangala take taking accept accepting accepted receive receiving collect collecting pickup lunga lungi loonga loongi lena lenge lenaa le लूंगा लूँगा लूंगी लेना लेंगे लेनी लूं vaangikiren vaangikaren vaanguven vaangikuren eduthukuren eduthukaren vaangaren vaanga-maaten வாங்கிக்* வாங்குகிறேன் வாங்குவேன் எடுத்துக்* வாங்கிக்கிறேன்
CANCEL: cancell kancel cancil cancelled* cancelation रद्द* नामंजूर cancel cancelled canceled cancelling cancellation cancle cansel cancl cncl radd rad abort scrap void kainsal कैंसल* कैंसिल* केंसल* कैन्सल* रद्द* निरस्त கேன்சல்* கான்சல்* ரத்து* ரத்* ratthu rathu raththu radhu
REFUSEW: unwanted swikar_nahi refuse refused refusing reject rejected rejecting decline declined denied मना रिजेक्ट निராகரி* மறுக்* நிராகரி* mana
RETURN: return returned returning rto returnn wapas wapis vapas vapis waapas vaapas waapis vaapis lauta lautao lautado lautana lauta* loutado वापस वापिस लौटा* रिटर्न* thiruppi thirupi thiruppidunga thiruppu* thirumbi திருப்பி திருப்* ரிட்டர்ன்* ரிட்டன்* back
MONEY: mony payisa money cash paisa paise paisaa pese pesa paisay rupee rupees rupaye rupaiye rs inr amount rakam पैसा पैसे पैसों रुपये रुपए रुपया रकम panam panatha panathai kaasu kasu kaas rooba rubai rooabai roobai பணம்* பணத்* காசு* காசை* ரூபாய்* ரூபா* தொகை*
REFUND: refund refunds refunded refunding rifund रिफंड* रिफण्ड* रीफंड* ரீஃபண்ட்* ரிஃபண்ட்* ரீபண்ட்* ரிபண்ட்* reimburse reimbursement moneyback
DISC: deal deals sale_ bonus reward rewards loyalty free_gift தள்ளு* deduct deduction discount discounts discounted concession offer offers coupon coupons voucher vouchers cashback promo promocode rebate chhoot chhut chut choot chhoott riyayat rayat डिस्काउंट* छूट छुट ऑफर* कूपन* कैशबैक* रियायत वाउचर தள்ளுபடி* டிஸ்கவுண்ட்* டிஸ்கௌண்ட்* ஆஃபர்* ஆபர்* கூப்பன்* கேஷ்பேக்* சலுகை* thallupadi thallubadi salugai kazhivu கழிவு*
COMP: penalty fine_me reparation compensation compensate goodwill muavja muavza मुआवजा मुआवज़ा हर्जाना harjana இழப்பீடு* நஷ்டஈடு* nashtaeedu
CHEAP: korach* korech* gammi kami thoda_kam sasthi sastaa costlier overpriced decrease drop_price minus சீப்* விலைஅதிகம் reduce reduced reduction cheaper cheap lower less kam kum sasta saste mehenga mehnga mahanga expensive costly bargain waive waiver knock कम सस्ता सस्ते महंगा महँगा korai* kurai* koranj* kammi kammiya kuraingha குறை* கம்மி* விலைகுறை*
FREE: free freee muft muftt fokat मुफ्त मुफ़्त फ्री फ़्री ilavasam elavasam ilavasama இலவச* ஃப்ரீ* ப்ரீ* gratis
CHARGE: charge charges fee fees shulk चार्ज* शुल्क கட்டணம்* சார்ஜ்* kattanam
PRICE: vilaiku vilaikku vilaila price prices rate rates cost daam dam keemat kimat दाम कीमत रेट भाव bhav bhaav vilai vila velai_price விலை* ரேட்*
HALF: half aadha aadhe adha adhe आधा आधे paadhi பாதி*
PERCENT: percent pct
PAYV: payable pay-pannu kattidren kattiduren kattidalam pannidren_pay sumaa payments paytam भरना bhar pay paying payment payments payement paymant prepay transfer transferring settle bhugtan पेमेंट* पेमेन्ट* भुगतान* पे selut* seluth* kattalama kattalaama katturen kattaren katidu* kattidu* kattiduren செலுத்* கட்டலா* கட்டுகி* கட்டிவி* கட்டிடு* கட்டுறேன்* கட்டணுமா பேமெண்ட்* பேமென்ட்* பே
ONLINE: online onlin digitally digital electronically ऑनलाइन* ऑनलाईन* डिजिटल* ஆன்லைன்* ஆன்லைனி* டிஜிட்டல்* advance एडवांस முன்கூட்டி*
UPI: gpayla phonepay_ amazonpay scan scanner neft imps rtgs netbank ebanking mobikwik cred_ bhimupi ஸ்கேன்* स्कैन* QR gpay* phonepe* பேடிஎம்* upi gpay googlepay phonepe fonepe phonepay paytm bhim prepaid prepay qr scanner netbanking wallet card debit credit cards razorpay यूपीआई यूपीआइ गूगलपे जीपे फोनपे पेटीएम प्रीपेड* क्यूआर कार्ड யுபிஐ* யூபிஐ* ஜிபே* கூகுள்பே* போன்பே* ஃபோன்பே* பேடிஎம்* கார்டு* கார்ட்* கியூஆர்* க்யூஆர்* ப்ரீபெய்ட்* ப்ரீபெய்டா* பிரீபெய்ட்*
LINK: link linku लिंक* லிங்க்* லிங்கை*
CASH: cash cod nakad nagad nakadh nagadh rokkam change_coins khulla khulle chillar नकद नगद कैश सीओडी खुल्ले खुल्ला छुट्टे ரொக்க* கேஷ்* கேஸ் சில்லறை* sillara
PAID: prepaid_already paid
BANK: bank banking बैंक வங்கி
ADDR: address addresses adress addres addr adrs addrss location pata pate patta thikana ठिकाना पता पते एड्रेस* ऐड्रेस* अड्रेस* लोकेशन மு_கவரி முகவரி* அட்ரஸ்* அட்ரெஸ்* விலாசம்* mugavari mukavari vilasam pathaa
PINW: pincode pin zipcode zip postcode postal पिनकोड पिन பின்கோடு* பின்கோட்* பின் அஞ்சல்* pincod
NEWW: new naya nayi naye nai_new नया नयी नई नए pudhu puthu pudhiya puthiya புதிய* புது*
OLDW: old purana purani पुराना पुराने pazhaya பழைய*
CHANGE: change changed changing update updated edit modify correction correct_it badal* badlo बदल* अपडेट* मாற்* மாற்* மாத்* maath* maatr* maathu* maathanum switch convert shift shifted shifting
MOVED: moved shifted relocated moving शिफ्ट maariten maaritten மாறிவிட்* மாறிட்*
WRONG: misunderstood misunderstanding misheard wrongly mixup wrong incorrect galat galt glt ghalat incorrectly mistake misspelt misspelled mistaken error गलत ग़लत गलती गलती thappu thapu thappa thappaa thavaru thavara thavarana tappu தவறு* தவறா* தவறாக* தப்பு* தப்பா*
MISSING: missing incomplete missed_out adhura adhoora chhoot_gaya अधूरा छूट_गया முழுமை* incomplet half_address
APART: villa villas garden gardens centre plaza avenue court park_ kunj vihar bhavan bhawan niwas nivas puram pura extension extn enclave manzil manjil mansion heights residence complex chawl tola ward circle junction salai veedhi வீதி* நகர்* பிளாக்* block-c bylane bylanes basement terrace lift stairs_ avenue ave drive_ wing pg hostel hostels हॉस्टल ब्लॉक सेक्टर टावर விடுதி* கட்டிட* மாடியில்* flat apartment apartments apt house building bldg block tower towers floor street road rd lane cross sector phase plot colony nagar layout society residency door gali galli gate wing villa makan makaan mahalla mohalla chowk marg हाउस मकान घर_का गली सड़क मोहल्ला फ्लैट बिल्डिंग मंजिल मंज़िल तल्ला सोसाइटी नगर கतவு கதவு* தெரு* மாடி* வீட்டு பிளாட்* ஃபிளாட்* சாலை* theru maadi veetu hno kothi
LANDMARK: rasta raasta रास्ता vazhi வழி* paas_ pasathil pakkam bagalwala next_to nukkad நேரே பக்கம் पीछे* saamne* corner landmark opposite behind beside adjacent nearby near saamne samne peeche piche bagal लैंडमार्क सामने पीछे बगल பக்கத்* அருகில்* எதிரி* எதிரே* எதிர்* பின்னால்* லேண்ட்மார்க்* edhirla ethirla edhire pakkathula pakkathila pinnadi pinnala pinaadi
PLACE: bus mall_ theatre theater cinema_ showroom pump petrolpump station metro stand signal chowk_ gym mall junction flyover bridge bazaar bazar shopkeeper tower_ पंप स्टेशन बाजार चौराहा மார்க்கெட்* ஸ்டாண்ட்* ஸ்டேஷன்* சிக்னல்* medical pharmacy clinic college university temple mandir masjid mosque church school atm hospital market park tank bakery kovil koil मंदिर मस्जिद स्कूल अस्पताल கோயில்* கோவில்* பள்ளி* மருத்துவமனை*
STAY: stay live staying living reside rehta rehti rehte rahta rahti रहता रहती रहते வசிக்* இருக்கேன் kudiyiruk*
OFFICEW: office ofc work workplace ऑफिस ऑफ़िस दफ्तर दफ़्तर ஆபீஸ்* ஆஃபீஸ்* அலுவலக* ஆபிஸ்*
HUMAN: மேலாளர்* மேலதிகாரி* melalar meladhikari samajhdar zimmedar boss owner admin head ceo officer sahab malik मालिक साहब teamleader adhikaari முதலாளி* ஓனர்* representatives employee staffs desk ஆளிடம்* sinior human person insaan insan agent executive representative rep staff operator manager supervisor senior supervisior incharge helpline helpdesk support customercare customer escalate इंसान आदमी एजेंट* मैनेजर* सीनियर* सुपरवाइजर* हेल्पलाइन* कस्टमर* अधिकारी एग्जीक्यूटिव मैनेजमेंट manushan manithar manidhar manithan aal aalkitta மனித* மேனேஜர்* மேனேஜரி* அதிகாரி* ஏஜெண்ட்* ஏஜென்ட்* ஆளிடம் ஆள்கிட்ட வாடிக்கையாளர் கஸ்டமர்* உதவி* ஹெல்ப்லைன்* சூப்பர்வைசர்* bande banda aadmi admi adhikari yaarkitayavadhu yaaridamavadhu யாரிடமாவது யார்கிட்டயாவது someone_real officer
CARE: care केयर கேர் சேவை
BOT: bot robot chatbot ai automated machine बॉट रोबोट மெஷின் பாட் ரோபோ* ரோபோட்*
CALL: call calls called calling cal ring rang ringing phone phoned phoning dial callback fone phon फोन* फ़ोन* कॉल* काल போன்* ஃபோன்* கால் காலு* அழை* azhai* phonepannu telephone
TALK: talk talking speak speaking spoke discuss baat bat karwao बात वार्ता pesanum pesa pesalam pesunga pesu* பேச* chat connect connected कनेक्ट जोड़* இணை*
RIDER: courierwala deliverywala wala waale wale वाले partner person_ டெலிவரிபாய் பாய் paiyan* aalu rider driver deliveryboy boy guy bhaiya_delivery courierboy पार्सलवाला बॉय बॉई வாला பையன்* ரைடர்* டிரைவர்* aal_delivery paiyan executive_delivery
AB1: kadupeth* kaduppeth* veruppeth* கடுப்பேத்* வெறுப்பேத்* taisi hopeless lame trashy nonsence wahiyat vahiyat raddi suar sooar gaand maaki otha thevdiya punda pundai baadu parathesi moonji moonchi badtameezon nautanki kaminapan jhandu pakau makkar मक्कार सुअर रद्दी_ वाहियात गंदे நாசமா* பரதேசி* தெண்ட* thendam dhandam unprofessionals disgrace disgraceful idiocy cretin twit fraudsters looters harassers akal akkal aqal akl अक्ल अकल दिमाग_ arivu அறிவு* tamasha mazaak मजाक joker jokers dhokha dhoka धोखा dhokhebaaz lootera lutere loot लूट lucha luccha badmash बदमाश harami* kaminey* chirkut tatti gobar kachra कचरा pathetically incompetent lousy dogshit rascal rascals wicked cunning morono imbecile goons bogus kevlam kevalam* aiyokiya ayokiya ayokkiya naadhaari nadhari kirukku kirukkan kirukan கிறுக்க* kena* முட்டாப்* அறிவுகெட்ட* எருமை erumai mokka மொக்க* dabba டப்பா sombu நாதாரி சனியன்* saniyan* தரங்கெட்ட* मूर्ख ठगी thug thugs uselss idiot idiots idiotic stupid stupids moron morons fool fools foolish dumb dumbo bastard bastards bloody fuck fucking fucked fuk fck f fuckers wtf stfu shit shitty bullshit bullshitters asshole assholes ass crap crappy scum scammers scammer cheats cheaters cheater cheat clown clowns nonsense loser losers thief thieves crooks liars bitch damn useless worthless hell rubbish trash garbage pathetic scam fraud frauds shameless disgusting dimwits jerks jerk chor chors choro kutte kutta kutton kuttey kamine kamina kaminey harami haramkhor haramzade saale sale_abuse sala saala gadhe gadha gadho ullu bewakoof bewkoof bevkoof bewaquf bevakoof bekar bekaar bekaaar ghatiya ghatia gatiya bakwas bakwaas bakvas nikamme nikamma nalayak nalayk faltu faaltu phaltu dhokebaaz dhokebaz chutiya chutiye chutiyo mc bc bhosdi* madarchod behenchod bhenchod lodu gandu pagal paagal paglon besharam sharam चोर चोरों कुत्ते कुत्तों कमीने कमीना हरामी हरामखोर साले साला गधे गधा गधों उल्लू बेवकूफ* बेवकूफ़* मूर्ख* बेकार घटिया बकवास निकम्मे निकम्मा नालायक फालतू फ़ालतू धोखेबाज* धोखेबाज़* चूतिया चूतिये पागल बेशर्म शर्म फ्रॉड ठग लुटेरे भाड़ जाहिल muttal muttaal* mutal paithiyam paithiyama* paithiyakar* loosu loosa loosuga naaye naai naayi naaigala thiruttu thirudan thirudanga thirutu mosam mosamana mosadi yemathu* emathu* yemaathu* kevalam kevalamana kenaya kena sotta poramboku porambokku vekkam vekkame vetti waste kedukettavan savugiraki seruppu முட்டாள்* பைத்திய* லூசு* நாயே நாய்* திருட்டு திருட* மோசமான மோசம் மோசடி* ஏமாற்றுக்* ஏமாத்து* கேவல* வெட்க* உருப்படாத* பயனற்ற* கேடுகெட்ட* பொறம்போக்கு வேஸ்ட்* கழிசடை* அயோக்கிய* துப்புகெட்ட
AB2: third_class lowest annoying_ disappointed disappointing fedup dirty bakwaas_ kharab खराब ghatiyaa matta worst terrible horrible awful bad poor joke_you mad crazy hate ridiculous torture unprofessional sucks suck shame disgrace
BADSERV: comapny service seva सर्विस* सेवा சர்வீஸ்* சேவை* company kampani companya कंपनी* कम्पनी* கம்பெனி* கம்பனி* நிறுவனம்* people log लोग neenga நீங்கள் guys
WHEN: when whn kab kabtak eta कब eppo eppa eppothu eppodhu eppozhudhu eppadhan எப்போ* எப்ப எப்பொழுது* எப்போது* 
WHERE: where whr wer kaha kahan kahaan khan_where kidhar kidar कहां कहाँ किधर enga engey engae எங்க எங்கே* எங்கு* 
WHY: why y_why kyu kyun kyon kyo kyoon क्यों क्यूं क्यू yen yean yaen en_why ஏன் எதுக்கு edhuku ethuku
WHO: who whos kaun kon kisne kiska कौन किसने किसका yaar_who yaaru yaru யார் யாரு yaroda
WHAT: what whats wat which kya kyaa kis kaunsa konsa kaisa क्या किस कौनसा कैसा கेन்ன enna ennanu என்ன எந்த endha entha edhu
HOWMUCH: kitna kitne kitni कितना कितने कितनी evlo evvalavu evalo எவ்வளவு* எவ்ளோ* howmuch
STATUS: dispatched dispatch shipped shipment_ progress failed fail update_status tracking_id location_of status track tracking tracked trace स्टेटस ट्रैक* ஸ்டேட்டஸ்* நிலை நிலைமை* awb
LATE: pending slow yet still innum இன்னும்* இன்னமும் neram நேரம் abtak late delay delayed delays deri der देर देरी लेट thamadham thaamadham தாமத* லேட்* லேட்டு* waiting wait waited intezar intezaar इंतजार इंतज़ार इन्तजार காத்திரு* kaathiru* kathiru*
LIE: lie lies lying lied jhooth jhuth jhut jhoot झूठ झूठा झूठी poi பொய்* fake
RUDE: rude misbehaved misbehave misbehaving badtameez* badtmeez* behaviour behavior behaved बदतमी* बदतमीज* shouted shouting
CAME: aaye aye आयी came arrived showed turned arrive aaya aya aaye_past aayi aaye_ आया आये आए आई vandhan vandhaan vandhanga vandaanga வந்தா* வந்தார்* வந்தது
NOTCAME: varala varla varale varalai varave varalaye varalla varavillai varalinga வரல* வரவில்லை* வரவே வரலை* வராத*
NOBODY: nobody noone koi koyi कोई yaarum yarum yarume யாரும்*
OPENB: open kholkar khol खोल* திற* thirandhu
INSIDE: inside contents isme ismein iske andar andr इसमें अंदर அंदर் இதில் இதுல idhula ithula ithil ulla_ உள்ள உள்ளே
NEIGHB: neighbour neighbor neighbours padosi पड़ोसी guard security watchman गार्ड பக்கத்து_வீட்டு
SELLER: seller brand sender_ विक्रेता
YES: aye ayye absolutly hau hauu haav haanu yessir yessir_ yasss yess* yups okk* okay* kay roger affirmative agreed_ exactly indeed perfecto bingo हाँ_ बेशक निश्चित besak beshak ofcourse aamaa* aama* ஆமா* தாராளமா* dharalama sound_good सब_ठीक done-na accha acha achha अच्छा badhia बढ़िया बढिया mast shi shii yes yess yesss yep yup yupp yeah yea ya yaa yah yas y ys ha haa haan han haanji hanji hnji haaan हाँ हां हा हाँजी हांजी जी_हां aama aamaa aamam aamaam aam ama amaa amam amanga aamanga aamaanga aamaa_ ஆம் ஆமா ஆமாம் ஆமாங்க ஆமாங்* s k ok okay okey oky okk okie okayy kk ओके ओक sure surely fine alright haina agreed agree done absolutely definitely certainly exactly yeh_yes confirm confirmed confirming कन्फर्म* कन्फ़र्म* confom conform உறுதி* கன்ஃபர்ம்* கன்பார்ம்* ஓகே* ஓக்கே* pakka पक्का पक्की kandippa kandipa kandippaga கண்டிப்பா* நிச்சய* 👍 👌 ✅ manzoor manjoor मंजूर मंज़ूर bilkul बिल्कुल बिलकुल zaroor zarur jarur ज़रूर जरूर proceed hmm hm hmmm badhiya great perfect good super nice cool nandri நன்றி nallathu nalladhu நல்லது சூப்பர்
CORRECT: correct corect right rite sahi sahii सही sari seri saari sariya sariyaa seringa saringa சரி* சரியா* கரெக்ட்* theek thik theekh thk tik teek theak ठीक ठिक chalega chalegi chlega challega चलेगा चलेगी works suits accurate true
SAMEW: same wahi wohi vahi yahi yehi वही यही अद_same adhe அதே* ithey idhe இதே*
CORR: actually sorry rather instead wait oops arre actuallly correction माफ asal
OFF: test testing recharge shoes shoe book_ kitab kitaab किताब इडली இட்லி* தோசை* bus_fare vayasu வயசு* வயது* umar umr उम्र age lend borrow udhaar udhar उधार shirt saree phone_ watch_ bored boring तापमान ஹோட்டல்* hotelu hotels चाय खाना_ laptops mobiles_ tv football tennis marriage_ joke_ kavithai dinner_ party weekend_plan padikka gossip bhajan bhagwan god_ namaz temple_time school_fees lottery लॉटरी kerala bank_loan investment invest mutual cashloan whatsappstatus meaning life philosophy christmas xmas newyear color colour favourite favorite loan lol lmao horoscope insurance flight train bus_time ticket tickets hotel exam_result result results visa passport election stockmarket kohli dhoni sachin messi rohit virat csk rcb virathttp rashifal राशिफल लोन कर्ज ट्रेन बस_ रिजल्ट क्रिकेटर हीरो actor instagram facebook youtube netflix game gaming laptop samosa coffee tea chai dosa idli khaana lunch_ menu dinner_ shayari शायरी கடன்* loanu ரயில்* பஸ்* திரைப்பட* சினிமா* கவிதை* விளையாட்டு* cinema cinemas politics_ rasi raasi ராசி* மழை* mazhai baarish barish बारिश rain temperature garmi translate chatgpt opening openings asdfgh qwerty adfgh bhav bhaav time_ dance beach padam cinema cricket match matchu ipl score football weather mausam mosam_ joke jokes chutkula movie movies film films song songs gaana gana music poem story kahani recipe biryani pizza jobs job naukri vacancy vacancies career hiring astrology horoscope politics minister election petrol diesel gold sona thangam diwali holi pongal eid christmas birthday capital president actor actress hero restaurant recommend suggest homework maths game games news share_market stock stocks bitcoin crypto love marry girlfriend cat dog मैच क्रिकेट आईपीएल स्कोर मौसम चुटकुला चुटकुले गाना गाने फिल्म फ़िल्म मूवी नौकरी जोक कहानी कविता सोने सोना पेट्रोल प्रधानमंत्री मंत्री चुनाव दिवाली होली शुभकामना* जन्मदिन खबर समाचार மேட்ச்* கிரிக்கெட்* வானிலை* ஜோக்* படம்* பாட்டு* பாடல்* தங்கம்* பெட்ரோல்* முதல்வர்* பிரதமர்* செய்திகள் கதை* தீபாவளி* பொங்கல்* வாழ்த்து* சாப்ட* சாப்பிட்* paatu paattu padam velai_job saptiya saptinga* saptingala saaptiya kadhai kavidhai vaanilai mudhalvar time_pass capital khana khaya
GREET: christmas_ hola yo sup wassup hello hi hii hiii hey heyy helo hlo hullo namaste namaskar namaskaram vanakkam vanakam pranam salaam salam नमस्ते नमस्कार हेलो हैलो प्रणाम வணக்கம்* ஹலோ* ஹாய்*
POLITE: plase plese plaese please pls plz plss plzz kindly sir madam mam maam bro anna akka saar bhai bhaiya bhaiyya yaar dear thanks thank thankyou thx ji pa nga da na asap suno suniye arey are_ भैया भाई सर मैडम प्लीज* प्लीज़* सुनिए सुनो जी धन्यवाद शुक्रिया अरे यार சார் அண்ணா அக்கா ப்ளீஸ் ப்ளீஸ தயவுசெய்து thambi boss dhanyavad shukriya nanri dhayavu dayavu
D_TODAY: today todays tday tdy tody tonight aaj aj aaaj आज inniku innikku innaiku innaikku indru indraiku indraikku inaiku iniku இன்று* இன்னைக்* இன்னிக்* 
D_TOM: tomorrow tomorow tommorow tommorrow tomarrow tomorro tmrw tmr tmrrw tmorrow tmo 2moro 2morrow tom kal kalh kall कल naalai naalaiku naalaikku nalaiku nalaikku naalaki nalaki nalai naalaike naalike naliku naliki naaliku naalaikki nalaikki நாளை நாளைக்* 
D_AFT: parso parson parsoo parsu overmorrow परसों परसो परसो naalanniku naalaniku nalaniku nalanniku nalanaiku naalannaiku nalannaiku naalaanaiku nalannikku marunaal marunal marunaal marunaalu naalamarunaal நாளன்னை* நாளன்னி* நாளான்* நாளானை* மறுநாள்* மறுநா*
D_P3: narso narson tarso नरसों तरसों
D_PAST: yesterday yday ystrday yesturday yesterdays nethu nethiku nethikku netru netraiku nethiki nethaiku nettru நேற்று* நேத்து* நேத்தி* நேற்றை* munthanaal முந்தாநாள்*
D_MON: monday mon somvar somwar somvaar somwaar mondy सोमवार मंडे thingal thingat* thingakizhamai திங்கள்* திங்கட்* திங்க_
D_TUE: tuesday tue tues mangalvar mangalwar mangalvaar mangalwaar mangal tusday मंगलवार मंगल ट्यूजडे sevvai chevvai sevai செவ்வாய்*
D_WED: wednesday wed weds budhvar budhwar budhvaar budhwaar budh wensday wednsday बुधवार बुध वेडनेसडे budhan pudhan puthan புதன்*
D_THU: thursday thu thur thurs guruvar guruwar guruvaar guruwaar brihaspativar brihaspatiwar veervar veerwar thrusday गुरुवार गुरूवार बृहस्पतिवार बृहस्पति वीरवार viyazhan viyalan viyazha* vyazhan viyaazhan வியாழ*
D_FRI: friday fri shukravar shukrawar shukravaar shukrawaar sukrawar jumma firday शुक्रवार शुक्र जुम्मा फ्राइडे velli vellikizhamai vellikilamai வெள்ளி*
D_SAT: saturday sat shanivar shaniwar shanivaar shaniwaar sanivar saterday saturdy शनिवार शनि सैटरडे sani sanikizhamai சனி*
D_SUN: sunday sun ravivar raviwar ravivaar raviwaar itvar itwar itvaar itwaar etwar sundy रविवार इतवार संडे nyayiru nyaayiru gnayiru gnaayiru njayiru ஞாயிறு* ஞாயிற்று*
D_WEEKEND: weekend weekends वीकेंड வீக்எண்ட்* varakadaisi வாரக்கடைசி* வாரஇறுதி*
S_M: morning mornin mrng morng subah subha subeh subh sawere savere सुबह सवेरे सुबे kaalai kaalaila kalaila kalai kaalaiyil kaalaiyila kaalaile kaalailaye காலை* விடிய* am
S_A: lunchtime afternoon aftrnoon noon afternun noontime dopahar dopehar dopaher dupahar dopahr dupehar दोपहर madhiyam mathiyam madhyanam mathyanam madhiyanam matiyam மதியம்* மதியான* பிற்பகல்* மத்தியான* lunch लंच
S_E: evening evng eveng evening-ah evenin evg shaam sham shyam saam शाम साम सांझ saayangalam sayangalam saayandhram sayandhram sayandram saayandram sayankalam saayankalam maalai malai மாலை* சாயங்கால* சாயந்தி* சாயந்த* night nite raat rat ratri रात रात्रि raathiri rathiri iravu ராத்திரி* இரவு* ஈவ்னிங்* ஈவினிங்* நைட்* इवनिंग dinner tonight pm
AFTER: apram_ apam afer aftr after aft later baad bad_ बाद kazhichu kalichu kazhithu kalithu kazhinju apram appuram apuram aprom pinnar கழித்து* கழிச்சு* அப்புறம் பிறகு பின் hence
BEFORE: before pehle pahle phle पहले munnadi munadi munnaadi முன்னாடி முன்பு முன்
NEXT: next nxt agle agla agli aagle अगले अगला अगली adutha aduththa அடுத்த* coming_ following upcoming
DAYW: day days din dino dinon दिन दिनों naal naalu_ naalaiku_ naalla naatkal நாள்* நாட்கள்*
WEEKW: week weeks hafte hafta haftey saptah हफ्ते हफ़्ते हफ्ता हफ़्ता सप्ताह vaaram varam vaarathil வாரம்* வாரத்*
MONTHW: month months mahine mahina maheene महीने महीना maasam masam maatham மாதம்* மாசம்* மாதத்*
OTHER: other another different alternate someother kisi aur dusre doosre doosra dusra किसी और दूसरे दूसरा vera veru வேற* வேறு* else
ANY: anytime anyday whenever wenever eppavum eppothavadhu kabhi कभी eppo_venum jab जब எப்போது_வேண்டுமானாலும்
NOW: now immediately ryt_now abhi abhii अभी ippo ippove ippave ippa ipo ipove இப்போ* இப்ப* உடனே* udane udanae turant तुरंत फौरन right_now
TILL: till until untill tak तक varaikum varai வரை* वारai
BUSY: வேலை* appointment doctor marriage interview shift_ duty kaam_ sick unwell hospitalised hospitalized conference engagement occupied outstation station_ impossible native oorukku ooruku ஊருக்கு கல்யாண* kalyanam velaiya leave_ function* शादी छुट्टी_ बीमार doctor's अपॉइंटमेंट யாத்திரை பிஸி busyaa bizy busy exam exams meeting travelling traveling travel vacation bahar baahar बाहर gaon गांव गाँव व्यस्त pannitu வெளியே* வெளியூர்* ஊரில் ஊர்ல oorla ooril veliya veliyur function shaadi wedding asleep unavailable away abroad hospital_ trip
HOME: home ghar घर veetla veetula veetil வீட்டில் வீட்டுல வீட்ல available
OCLOCK: baje bje bajey बजे mani manikku maniku manike மணி* oclock clock
PASTV: tha thaa thi thii the_ hua hue gaya gya gaye gayi kiya kia kiye bola boli bole diya diye mila mili milaa दिखा था थे थी हुआ हुए गया गए गयी गई किया की_ बोला कहा कहे दिया मिला मिली irundhen irunthen irundhom panninen pannen sonninga sonnen sonneenga இருந்தேன் இருந்தோம் இருந்தது சொன்னீ* பண்ணேன் வந்தேன்
FUTV: aana ana aao aaiye aaiyega aajao aajana aaja bhejna bhejo bhej bhejdo bhejiye bhejiyega dena dedo do dijiye dijie dijiyega karo karna karen karein kardo krdo kijiye lana laana lao aaega aayega aayenge aaunga aaungi rahunga rahungi rahenge hoga hogi hounga lautunga payega sakta sakte milunga milega chalega theek thik sahi ok आना आओ आइए आइये आइएगा आजाओ आजाना भेजना भेजो भेज भेजिए भेजिएगा देना दो दीजिए दीजिएगा करना करो करें करवा कीजिए कीजिएगा लाना लाओ लाइए आएगा आओगे आऊंगा आऊँगा रहूंगा रहूँगा रहूंगी रहूँगी लौटूँगा लौटूंगा मिलूँगा मिलूंगा होगा चलेगा ठीक सही ले दे raho rahu dedena aayiye karwa kar
ME: me my mine i im ive mujhe muje mujhko mujhse mera meri mere main mai hum humein hume मुझे मुझको मुझसे मेरा मेरी मेरे मैं मैंने हम हमें maine enaku enakku en ennai enna_me ennoda naan nan எனக்கு என் என்னை என்னோட நான் enga_
WRONGN: रॉन्ग रांग ராங் ராங்கு rong
MINDW: mind mann man_ मन iraadha इरादा manasu manasa மனசு* மனம் மனது*
BOUGHT: bought khareed* kharid* खरीद* ख़रीद* vaangiten vaangitten vaangiyachu வாங்கிவிட்* வாங்கிட்*
SHOP: shop store dukan dukaan market_ दुकान kadai kadaila கடையில்* கடைல*
REPEAT: again keep keeps repeatedly constantly baar baarbaar bar_ बार बारबार thirumba thirumbi மீண்டும் திரும்ப* every daily roz रोज dubara dobara दुबारा दोबारा marubadi மறுபடி* phir fir फिर
ASKABLE: can could may shall possible sakta sakti sakte सकता सकती सकते mudiyuma முடியுமா முடியும* *லாமா will would
SWEARPH: oi abe abey अबे da_ dei dey டேய்
"""
# common words that must not be fuzzed or phonetically folded into the lexicon
COMMON = set(
    """canal centre center central rose villa green gandhi nehru palm lotus pearl coral pine oak canara lane villas garden gardens view views heights rainbow sunshine a an the this that these those there their them they then than he she his her hers him we us our you your u ur yours
is am are was were be been being have has had having did does will shall should would could must might
and or but if so as at by for from in into of off on onto out over under up down with about above across against along among around
too also very just only even still yet ever once twice here how all each every few more most much many some such own both same
let lets make made making get got getting go goes going gone went keep know knew known think thought say said saying tell told see saw seen look looking
one two three four five six seven eight nine ten first second last time times day lot bit way end thing things
people person team side front back top low high long short big small little early whole full empty ready sure please
hoon hun hu hai he hain ho hote hota hoti raha rahi rahe ka ke ki ko se pe par per mein men me bhi toh to hi tha thi the ek do teen char paanch
wo woh vo ye yeh yahan yaha waha wahan ab jo jis iska uska uske iske apna apne apni aap aapka aapke aapki tum tumhara tumhare tumko log sab sabhi koi kuch kuchh
ho jao gaya gayi kar karke karta karti karte kiya bol bolo bolna bola rahega rahta le lo lu dun du loon
naan nee neenga avan aval avanga adhu idhu indha andha ithu athu oru rendu moonu naalu anju aaru ezhu ettu onbadhu pathu la ku ah nu dhan than thaan um unga ungal ungaludhu ellam konjam romba nalla iruku irukku irukinga iruken irukken iruppen sollu sollunga solli solringa pannu panna pannunga pannitu seiyunga kitta kooda mela keela mattum ini inime irundhu poda ponga poga po podu podunga
lead read road ride wide real meal deal heal team steal great street treat three where which while white whose
again asked asking answer bring brings brother building buy car child city class close closed cold cool cut dear died done door drive early eat else email evening fact fall family far fast feel fell felt field fill find fire fit fix fly food foot found friend fun gave girl glad green ground grow half hand hands happy hard hate head hear heard heart heat help hold hope hot hour hours idea inside join kids kind land large learn left legs less letter level light line list live lives lock lost loud luck main man map mark matter mean means meant meet mine minute missed miss mom mother move near neck nice night note okay older open paper part past pick picture piece plan play point power problem pull push quick quiet quite rain ran rather reason red rest rice rich room rude rule run safe sale salt sat school sea seat sell sense set shape share sick sign since sir sit size skin sky sleep slow smile son soon sorry sort sound soup speed stand star start stairs state step stone stood stuff sun table tall tank taste tea teach ten test tired together took tree trip true trust try trying turn type use used using usual view walk wall warm wash waste water weak wear weight well west wet wheel wife wind window wish women wonder wood word words world worry worse worst write wrote year years young climb lift bell name home house
""".split()
)

EMOJI = {
    "👍": " yes ",
    "👌": " yes ",
    "✅": " yes ",
    "👎": " no ",
    "❌": " no ",
    "🛑": " stop ",
    "🚫": " stop ",
    "🖕": " fuck ",
    "🤬": " fuck ",
    "💯": " yes ",
}

# phrase rewrites applied on the normalised string, before tokenising
REWRITES = [
    (re.compile(p), r)
    for p, r in [
        (r"\bna+h?i+n?\b|\bnhi+n?\b|\bnahe+n?\b|\bnhai\b", "nahi"),
        (r"\b[vw]a+p[aieu]+s\b|\bwpas\b", "wapas"),
        (r"\bdo\s*n[o']?t\b|\bdont\b|\bdnt\b|\bdon t\b|\bdonot\b", " dont "),
        (r"\b(ca|wo|did|does|is|was|are|were|have|has|could|would|should|ai)n[' ]t\b", r"\1nt"),
        (r"\bopt(ing|ed)?[\s-]*out\b", " optout "),
        (r"\bun[\s-]+subscribe", "unsubscribe"),
        (r"\bwhats\s?app\b", "whatsapp"),
        (r"\bg(oogle)?[\s-]*pay\b", "gpay"),
        (r"\bphone?[\s-]*pe\b", "phonepe"),
        (r"\bnet[\s-]*banking\b", "netbanking"),
        (r"\bpin[\s-]*code\b", "pincode"),
        (r"गूगल\s*पे", "गूगलपे"),
        (r"फ[़]?ोन\s*पे\b", "फोनपे"),
        (r"पिन\s*कोड", "पिनकोड"),
        (
            r"\bw(rong|rng)\s*(number|num|no)\b|\brong\s*(number|no|nambar)\b|\bgalat\s+n[ua]m\w*",
            " wrongnumber ",
        ),
        (
            r"(रॉन्ग|रांग|गलत)\s*(नंबर|नम्बर)|(ராங்|தவறான)\s*(நம்பர்|எண்)\S*|\b(thappana|thappu)\s+number\b",
            " wrongnumber ",
        ),
        (r"\bna(a)?\s+(kar(o|e|en|ein|iye|na|en)?|bhej\w*|aa(na|iye|o|ye)|do|dein|de)\b", r" mat \2 "),
        (r"(?<!\S)(ना|न)\s+(कर|भेज|आए|आइ|आओ|दें|दो)", r" मत \2"),
        (r"\bcorrect(ing)?\s+(my|the|it|this|address)\b", r" change \2 "),
        (r"\b(petrol|diesel|gas)\s+(pump|bunk|station)\b|पेट्रोल\s+पंप|பெட்ரோல்\s+(பங்க்|பம்ப்)", " temple "),
        (r"\b2\s?(moro+w?|mrw+|mrow|morow|maro)\b", " tomorrow "),
        (r"\bthis\s+(evening|afternoon|morning|night)\b", r" today \1 "),
        (r"\b(ring|rang|rung|ringing|press|pressed)\s+(the\s+|my\s+|a\s+)?(door)?\s?bell\b", " doorbell "),
        (r"\b(karta|karti|karte)\s+rah[aei]\b|(करता|करती|करते)\s+रह[ाीे]", " kiya "),
        (r"\b(maine|nahi|nhi|aisa)\s+kaha\b", r" \1 bola "),
        (
            r"\b(waise|vaise|aise)\s+hi\s+(kar|kr)\w*|\ba+p+a?di+ye\s+pan+\w+|அப்படியே\s+(பண்ண|செய்ய)\S*|\bof\s+course\b",
            " yes ",
        ),
        (r"गुड\s+(मॉर्निंग|नाइट|ईवनिंग|इवनिंग|आफ्टरनून)|குட்\s+(மார்னிங்|நைட்|ஈவ்னிங்)", " hello "),
        (r"\bbus\s+(stand|stop|depot)\b|बस\s+(स्टैंड|अड्डा|स्टॉप)|பேருந்து\s+நிலைய\S*|பஸ்\s+ஸ்ட\S*", " temple "),
        (r"(கூகுள்|கூகிள்)\s+பே(?=\s|$)", "gpay"),
        (
            r"\b(address|pata|pincode|pin|location|flat|ghar ka number)\s+(ko\s+)?(theek|thik|sahi)\s+kar",
            r"\1 change kar",
        ),
        (r"(पता|एड्रेस|पिनकोड)\s+(ठीक|सही)\s+कर", r"\1 बदल कर"),
        (r"\b(third|3rd)\s+class\b|थर्ड\s+क्लास", " worst service "),
        (r"\bab\s+(nahi|nhi|mat)\b", r" \1 "),
        (r"\babhi\s+tak\b|अभी\s+तक|अब\s+तक", " still "),
        (r"\b(right\s+)?next\s+to\b", " beside "),
        (r"\baas\s*paas\b|आस\s*पास", " around "),
        (
            r"\brehne\s+d(o ab|o|ijiye|e|ijie)\b|रहने\s+(दो|दीजिए|दें)|\bjaane\s+do\b|\bvittudu\w*|விட்டுடு\S*",
            " no need ",
        ),
        (r"\bfrom\s+(now|today)\b", " later "),
        (r"\bday\s+aft(e?r)?\s*(tomorrow|tmrw?|tmr|tom+or+ow|tomorow|kal)?\b", " parso "),
        (
            r"\b(naalai|nalai|naalaiku|nalaiku|naalaikku)\s+(maru\s*naa?l|marunaa?l|maru|kazhichu|kalichu)\w*",
            " parso ",
        ),
        (r"நாளை\S*\s+(மறு\S*|கழி\S*)", " parso "),
        (r"\bkal\s+ke\s+(baad|agle din)\b|कल\s+के\s+बाद", " parso "),
        (
            r"\bgood\s+(morning|afternoon|evening|night|day)\b|\bshubh\s+\w+|शुभ\s+(प्रभात|रात्रि|संध्या|दिन)|காலை\s+வணக்கம்|மாலை\s+வணக்கம்|\bkaalai\s+vanakkam\b|\bgud\s?(mrng|morning|evening|night)\b|\bgm\b",
            " hello ",
        ),
        (
            r"(?<!mera )(?<!meri )(?<!ye )(?<!yeh )\bpat+a\s+(nahi|nhi|nahin|nai)\b|(?<!मेरा )(?<!ये )(?<!यह )पता (नहीं|नही)|\bnahi pata\b",
            " unknown ",
        ),
        (r"\b(third|second|first|fourth|fifth|top|ground)\s+floor\b", " 3 floor "),
        (r"(पहली|दूसरी|तीसरी|चौथी)\s+(मंजिल|गली|मंज़िल)", r" 3 मकान "),
        (r"\blink\s+road\b", " road "),
        (r"\bhow\s+much\b", " howmuch "),
        (r"\bmid\s*night\b", " night "),
        (r"\bhalf\s+an?\s+hour\b", " soon "),
        (r"\bcall\s*back\b", "callback"),
        (r"\bcustomer\s*(care|service|support)\b", " customercare "),
        (r"\bwhatever\s+(day|time)\b", " anytime "),
        (r"\bany\s+(day|time)\b", " anytime "),
        (r"\bno\s+one\b", " nobody "),
        (r"\bf[\*#@u]+c?k?\w*[\*#@]*k\w*|\bf\*+\w*|\bsh[\*#@]+t?\w*|\bb[\*#@]+\w*", " fuck "),
        (r"\bbull\s+shit\b", " bullshit "),
        (r"\bmoney\s*back\b", " refund "),
        (r"\bboth\s+", " "),
        (r"\bthank\s+you\b", " thanks "),
        (r"\b(\d{3})\s(\d{3})\b", r"\1\2"),
    ]
]

DEV_DIGITS = {ord(c): str(i) for i, c in enumerate("०१२३४५६७८९")}
DEV_DIGITS.update({ord(c): str(i) for i, c in enumerate("௦௧௨௩௪௫௬௭௮௯")})

NUMWORDS = {}
for _n, _ws in {
    0: "zero",
    1: "one ek ek_ oru एक ஒரு",
    2: "two do couple rendu irandu rend दो இரண்டு ரெண்டு",
    3: "three teen moonu munu moondru तीन மூன்று மூணு",
    4: "four char chaar naalu naangu चार நான்கு நாலு",
    5: "five paanch panch panj anju aindhu पांच पाँच ஐந்து அஞ்சு",
    6: "six chhe chah che cheh aaru छह छः छे ஆறு",
    7: "seven saat ezhu सात ஏழு",
    8: "eight aath ettu आठ எட்டு",
    9: "nine nau onbadhu ombadhu नौ ஒன்பது",
    10: "ten das dus pathu दस பத்து",
    11: "eleven gyarah pathinonnu ग्यारह பதினொன்று பதினொரு",
    12: "twelve barah pannendu बारह பன்னிரண்டு",
    15: "fifteen pandrah पंद्रह பதினைந்து",
    20: "twenty bees बीस",
}.items():
    for _w in _ws.split():
        NUMWORDS[_w] = _n


def _deva(t):
    return t.replace("\u093c", "").replace("\u0901", "\u0902")


_PHRASE_WORDS = """longer alone tomorrow mistake galti elsewhere already purchased dimag kharab dikkat problem issue worries doing tumhara aapka
mausam pehle munnadi waiting pending instead rather directly number share available availabe postpone delay friday yaarum apdi solala sollala sonna
steps stairs bell delivered received arrived arriving coming moving opening openings favourite weather climb attempt chal haal kaisa kaise kaisi achha accha
jeeta namaste rakh apne neeche upar kuch gaya kehna bolna samjhe samajh purinj badlo wapas milega milta hota lauta mangwaya kizhamai naalaiku kazhichu apram
edukala vaangiten thevai thirumba thiruppi seiyanum sollunga kudunga vechu vechuko pannunga panna pannanum bhaad vaaya moodu nikal yahan yaha vaanga maaten anupunga eduthutu eduthuko jeichanga perusu
moonu rendu konjam vaaram maasam kaalaila madhiyam saayangalam veetla iruken iruppen epdi eppadi yaaru peru pesanum edhuvum adutha""".split()


def _skeleton(w):
    return re.sub(r"(.)\1+", r"\1", w[0] + re.sub("[aeiouy]", "", w[1:]))


def _build_skel():
    d = {}
    for w, cs in _EXACT.items():
        if w.isascii() and 4 <= len(w) <= 10 and not cs & {"OFF", "AB1", "PLACE"}:
            d.setdefault(_skeleton(w), []).append(w)
    return {k: v[0] for k, v in d.items() if len(k) >= 3 and all(_EXACT[x] == _EXACT[v[0]] for x in v)}


def _fold(w):
    """Correct one unknown Latin word to the nearest known word (lexicon + common words)."""
    if w in _KNOWN or len(w) < 3:
        return w
    if len(re.findall("[aeiouy]", w)) <= len(w) // 4 and w in _SKEL:
        return _SKEL[w]
    if len(w) < 5 or not w.isascii() or _PROHIB.search(w) and len(w) >= 7:
        return w
    if any(w.startswith(p) for p, _ in _PREFIX if p.isascii() and len(p) >= 4):
        return w
    k = _KEYS.get(_key(w))
    best, bw = 9, None
    lim = 1 if len(w) < 8 else 2
    for cand in _FUZZ.get(w[0], ()):
        d = _dist(w, cand, lim)
        if d <= lim and d < best:
            best, bw = d, cand
    return w if k and best > 1 else bw or w


def _norm(text):
    t = unicodedata.normalize("NFKC", str(text or "")).casefold()[:1500]
    for k, v in EMOJI.items():
        t = t.replace(k, v)
    t = _deva(unicodedata.normalize("NFD", t)) if re.search("[\u0900-\u097f]", t) else t
    t = unicodedata.normalize("NFC", t).translate(DEV_DIGITS)
    t = re.sub("[\u200b-\u200f\ufeff\u00ad]", "", t).replace("’", "'").replace("`", "'").replace("‘", "'")
    t = t.replace("%", " percent ").replace("₹", " rs ")
    t = re.sub(r"\b(\d+)\s*/-", r"\1 rs", t)
    t = re.sub(r"([a-z\u0900-\u097f\u0b80-\u0bff])\1{2,}", r"\1\1", t)
    t = re.sub(r"(?<![a-z'])[a-z]{3,}(?![a-z'])", lambda q: _fold(q.group()), t)
    for p, r in REWRITES:
        t = p.sub(r, t)
    return t


_KEY = [
    ("chh", "ch"),
    ("ph", "f"),
    ("sh", "s"),
    ("th", "t"),
    ("dh", "d"),
    ("bh", "b"),
    ("kh", "k"),
    ("gh", "g"),
    ("jh", "j"),
    ("zh", "l"),
    ("ck", "k"),
    ("w", "v"),
    ("z", "j"),
    ("q", "k"),
    ("ee", "i"),
    ("oo", "u"),
    ("ou", "u"),
    ("ie", "i"),
    ("ey", "e"),
    ("ay", "e"),
    ("ai", "e"),
    ("y", "i"),
]


def _key(w):
    for a, b in _KEY:
        w = w.replace(a, b)
    w = re.sub(r"(.)\1+", r"\1", w)
    if len(w) > 3:
        w = w[0] + w[1:].replace("h", "")
    return re.sub(r"(.)\1+", r"\1", w)


def _build():
    exact, keys, prefix, sub = {}, {}, [], []
    for line in LEXICON.strip().splitlines():
        c, _, ws = line.partition(":")
        for w in ws.split():
            if "_" in w:
                continue
            w = _deva(unicodedata.normalize("NFC", w))
            if w[0] == "*":
                sub.append((w.strip("*"), c)) if w[-1] == "*" else sub.append((w[1:] + "$", c))
            elif w[-1] == "*":
                prefix.append((w[:-1], c))
                exact.setdefault(w[:-1], set()).add(c)
            else:
                exact.setdefault(w, set()).add(c)
    for w, cs in exact.items():
        if w.isascii() and len(w) >= 3:
            keys.setdefault(_key(w), set()).update(cs)
    fuzz = {}
    noisy = {w for w, cs in exact.items() if cs <= {"OFF", "PLACE", "GREET"}}
    for w in (
        [w for w in exact if w not in noisy or len(w) >= 7] + sorted(COMMON) + list(NUMWORDS) + _PHRASE_WORDS
    ):
        if w.isascii() and len(w) >= 4:
            fuzz.setdefault(w[0], []).append(w)
    fuzz_ind = [w for w in exact if not w.isascii() and len(w) >= 5]
    return exact, keys, prefix, sub, fuzz, fuzz_ind


_EXACT, _KEYS, _PREFIX, _SUB, _FUZZ, _FUZZ_IND = _build()
_KNOWN = set(_EXACT) | COMMON | set(NUMWORDS) | set(_PHRASE_WORDS)
_SKEL = _build_skel()


def _dist(a, b, lim):
    """Damerau-Levenshtein (adjacent swaps), cut off above lim."""
    if abs(len(a) - len(b)) > lim:
        return lim + 1
    p2, p = None, list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        c = [i]
        for j, cb in enumerate(b, 1):
            v = min(p[j] + 1, c[j - 1] + 1, p[j - 1] + (ca != cb))
            if i > 1 and j > 1 and ca == b[j - 2] and a[i - 2] == cb:
                v = min(v, p2[j - 2] + 1)
            c.append(v)
        if min(c) > lim:
            return lim + 1
        p2, p = p, c
    return p[-1]


_PROHIB = re.compile(
    r"(a|aa)(dh|th|d|t)(ee|ii|i|ie|e|ei)(ng|nk|r)[a-z]*$|^(pann|anup+|pod|sei?yy?)a(dh|th)[a-z]{2,4}$|k+oo?da+(dh|th)u$|(pann|anupp?|pod|sei?yy?|var|kudukk|edukk|koopid|pes|sol+)(a|aa)(dh|th)(a|e|aa|ey)$"
)
_CACHE = {}


def _concepts(w):
    if w in _CACHE:
        return _CACHE[w]
    out = _lookup(w)
    if len(_CACHE) < 20000:
        _CACHE[w] = out
    return out


def _lookup(w):
    out = set(_EXACT.get(w, ()))
    if w.isascii():
        if _PROHIB.search(w) and len(w) >= 7:
            out |= {"DONT"} | ({"SEND"} if w.startswith("anup") else set())
        if out and out <= {"DONT", "SEND"}:
            out |= {c for q, c in _PREFIX if len(q) >= 5 and q.isascii() and w.startswith(q)}
        if out or w in COMMON or w in NUMWORDS or len(w) < 3:
            return frozenset(out)
        for p, c in _PREFIX:
            if p.isascii() and w.startswith(p):
                out.add(c)
        out = out or {c for c in _KEYS.get(_key(w), ()) if c != "OFF" and (len(w) >= 5 or c != "AB1")}
        if re.search(
            r"^(pann|pod|vaan?g|sei?y+|kek|kudukk|eduk+|sol+|vandh|mangav|paak|paar?k|koop+id|kelk|ket?k|kidai?k|theri?y|puri?y|viru?mb)a+l+(a|e|ai|aye|aiye)$",
            w,
        ):
            out.add("NEG")
        return frozenset(out)
    for p, c in _PREFIX:
        if not p.isascii() and w.startswith(p):
            out.add(c)
    if re.search("(பண்ண|போட|வாங்க|பட|கேக்க|கேட்க|செய்ய|எடுக்க|கொடுக்க|குடுக்க|தர|கிடைக்க)(ல|லை|லயே|வே)$", w):
        out.add("NEG")
    for s, c in _SUB:
        if w.endswith(s[:-1]) if s[-1] == "$" else s in w:
            out.add(c)
    if not out and len(w) >= 5:
        for cand in _FUZZ_IND:
            if cand[0] == w[0] and _dist(w, cand, 1) <= 1:
                out |= _EXACT[cand]
                break
    return frozenset(out)


class Tok:
    __slots__ = ("w", "c", "cl", "n")

    def __init__(self, w, cl):
        self.w, self.cl = w, cl
        self.c = set(_concepts(w))
        self.n = int(w) if w.isdigit() and len(w) < 5 else NUMWORDS.get(w)


_TOKEN = re.compile(r"[a-z']+|\d+|[\u0900-\u0963\u0970-\u097f]+|[\u0b80-\u0bff]+|[,.;!?।\n]")
_SPLIT_WORDS = {
    "but",
    "lekin",
    "magar",
    "par_",
    "aanaa",
    "लेकिन",
    "मगर",
    "ஆனால்",
    "aana_",
    "aanal",
    "because",
    "kyunki",
    "क्योंकि",
    "since",
}


def _tokenise(t):
    toks, cl = [], 0
    for m in _TOKEN.finditer(t):
        w = m.group()
        if w in ",.;!?।\n":
            prev, nxt = t[m.start() - 1 : m.start()], t[m.end() : m.end() + 1]
            if not (prev.isdigit() and nxt.isdigit()):
                cl += 1
            continue
        w = w.strip("'").replace("'", "")
        if not w:
            continue
        if len(w) >= 5 and w[-1] == "s" and w not in _EXACT and w[:-1] in _EXACT:
            w = w[:-1]
        if w in _SPLIT_WORDS:
            cl += 1
        if (
            len(toks) > 1
            and toks[-1].w in ("tha", "thi", "hu", "hoon", "hun", "था", "थी", "थे", "हूं")
            and toks[-1].cl == cl
            and "NEG" not in _concepts(w)
        ):
            cl += 1
        toks.append(Tok(w, cl))
    # sentence-final Hindi tag "na" ("bhej do na", "sahi hai na") is not a negation
    if len(toks) > 1 and toks[-1].w in ("na", "naa", "ना", "न") and not toks[0].c & {"NEG"}:
        toks.pop()
    return toks


class Msg:
    """Token list with concept queries."""

    def __init__(self, text):
        self.raw = str(text)
        self.t = _norm(text)
        self.toks = _tokenise(self.t)
        self.all = set().union(*[k.c for k in self.toks]) if self.toks else set()

    def has(self, *cs):
        return any(c in self.all for c in cs)

    def pos(self, *cs):
        return [i for i, k in enumerate(self.toks) if k.c.intersection(cs)]

    def near(self, a, b, d=4, same=True, order=0):
        """a and b (concept tuples) within d tokens; order=1 needs a before b."""
        for i in self.pos(*a):
            for j in self.pos(*b):
                if (
                    abs(i - j) <= d
                    and (not same or self.toks[i].cl == self.toks[j].cl)
                    and (not order or i < j)
                    and i != j
                ):
                    return True
        return False

    def negated(self, *cs):
        """concept sits next to a negator in its own clause."""
        return self.near(("NEG", "DONT", "NOWANT"), cs, 3)

    def rx(self, p):
        return re.search(p, self.t) is not None


# ---------------------------------------------------------------- days and slots
_DAYMAP = {
    "D_TODAY": "TODAY",
    "D_TOM": "TOMORROW",
    "D_AFT": "DAY_AFTER",
    "D_P3": "PLUS_3",
    "D_PAST": "PAST",
    "D_WEEKEND": "UNCLEAR",
}
_DAYMAP.update({"D_" + d: d for d in ("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN")})
_KAL = {
    "kal",
    "kall",
    "kalh",
    "कल",
    "parso",
    "parson",
    "parsoo",
    "parsu",
    "परसों",
    "परसो",
    "narso",
    "narson",
    "नरसों",
    "तरसों",
    "tarso",
}


def _offset(n):
    return {0: "TODAY", 1: "TOMORROW", 2: "DAY_AFTER", 3: "PLUS_3"}.get(n, "LATER_THAN_WINDOW")


def _tense(m, i):
    """kal/parso are both past and future in Hindi: the first verb after the word decides."""
    ts = m.toks
    for k in ts[i + 1 : i + 10]:
        if k.cl != ts[i].cl:
            break
        if k.c & {"PASTV", "CAME"} and not k.c & {"FUTV"}:
            return "PAST"
        if k.c & {"FUTV", "COME"}:
            return "FUT"
        if any(x.startswith("D_") for x in k.c):
            break
    prev = ts[max(0, i - 3) : i]
    if prev and prev[-1].c & {"PASTV", "CAME"} and i + 1 >= len(ts):
        return "PAST"
    return "FUT"


def _days(m):
    """-> list of [day, position, negated]"""
    ts, out = m.toks, []
    for i, k in enumerate(ts):
        nx = ts[i + 1 : i + 4]
        # N days after / after N days / in N days
        if "DAYW" in k.c or "WEEKW" in k.c or "MONTHW" in k.c:
            unit = 1 if "DAYW" in k.c else 7 if "WEEKW" in k.c else 30
            prev = ts[max(0, i - 3) : i]
            n = next((p.n for p in reversed(prev[-2:]) if p.n is not None), None)
            after = any("AFTER" in q.c for q in nx[:2]) or any(
                "AFTER" in p.c or p.w in ("in", "by") for p in prev
            )
            if (
                n is not None
                and not after
                and (
                    m.has("BUSY", "TILL", "NOW")
                    or m.rx(r"ke liye|के लिए|\bfor (a |the |next )?(\w+ )?(of )?(day|week|month)")
                )
                and any(
                    "AFTER" in q.c or q.w in ("then", "phir", "fir", "tab", "फिर", "तब") for q in ts[i + 1 :]
                )
            ):
                after = True
            if any("NEXT" in p.c for p in prev[-2:]) and unit == 1 and out:
                seq = ["TODAY", "TOMORROW", "DAY_AFTER", "PLUS_3", "LATER_THAN_WINDOW"]
                if out[-1][0] in seq:
                    out.append([seq[min(4, seq.index(out[-1][0]) + 1)], i, False])
                    continue
            if any("NEXT" in p.c for p in prev[-2:]):
                out.append([_offset(1) if unit == 1 else "LATER_THAN_WINDOW", i, False])
            elif after and unit > 1:
                out.append(["LATER_THAN_WINDOW", i, False])
            elif n is not None and after:
                out.append([_offset(n * unit), i, False])
            elif n is not None and m.rx(r"postpone|delay (it|the)|hold (it )?for"):
                out.append([_offset(n * unit), i, False])
            elif unit == 1 and any("OTHER" in p.c for p in prev):
                out.append(["UNCLEAR", i, False])
            elif (
                after
                and unit == 1
                and any(
                    p.w in ("few", "some", "couple", "kuch", "kuchh", "कुछ", "konjam", "சில", "sila")
                    for p in prev
                )
            ):
                out.append(["UNCLEAR", i, False])
            continue
        d = next((v for c, v in _DAYMAP.items() if c in k.c), None)
        if d is None:
            continue
        if k.w in _KAL and _tense(m, i) == "PAST":
            d = "PAST"
        if nx and nx[0].c & {"TILL"} or i and ts[i - 1].c & {"TILL"}:
            # "till tomorrow I'm away" is not a request; "deliver by/till tomorrow" is
            if m.has("BUSY") or (nx and nx[0].c & {"TILL"} and any(q.c & {"NEG"} for q in nx)):
                out.append([d, i, True])
                continue
        out.append([d, i, _day_neg(m, i)])
    return out


def _day_neg(m, i):
    ts = m.toks
    cl = ts[i].cl
    before = [k for k in ts[max(0, i - 4) : i] if k.cl == cl]
    after = [k for k in ts[i + 1 : i + 7] if k.cl == cl]
    isday = lambda k: any(c.startswith("D_") for c in k.c)
    for j, k in enumerate(after):
        if isday(k):
            after = after[:j]
            break
    for j in range(len(before) - 1, -1, -1):
        if isday(before[j]):
            before = before[j + 1 :]
            break
    bw = [k.w for k in before]
    if (
        any("BEFORE" in k.c for k in after[:2])
        or before
        and before[-1].w == "before"
        and len(before) > 1
        and before[-2].c & {"NEG"}
    ):
        return False
    if (
        before
        and before[-1].w in ("not", "no", "instead", "except")
        or "instead" in bw[-3:]
        or bw[-2:-1] == ["not"]
        and bw[-1] in ("on", "for", "this", "by")
    ):
        return True
    # English: don't come / can't do / won't be home <day>
    if any(w in ("dont", "cant", "cannot", "wont", "not", "never") for w in bw) and not any(
        k.c & {"WANT"} for k in before
    ):
        return True
    a2 = (
        after[:1]
        if after
        and after[0].w not in ("ko", "ku", "को", "ku", "is", "la", "se", "to", "toh", "तो", "से", "ke", "ka")
        else after[:2]
    )
    if any(k.c & {"NEG", "DONT", "NOWANT"} for k in a2):
        nxt = after[len(a2) : len(a2) + 1]
        return not (nxt and nxt[0].c & {"PASTV", "CAME"})
    neg = [j for j, k in enumerate(after) if k.c & {"NEG", "DONT", "NOWANT"}]
    if neg and not any(k.c & {"SEND"} and not k.c & {"DONT"} for k in after[neg[0] + 2 :]):
        return True
    if any(k.c & {"BUSY"} for k in before + after) and not any(
        k.c & {"COME", "SEND", "DELIVER", "YES", "CORRECT"}
        or k.w in ("try", "better", "paakalam", "pakalam", "parkalam", "rakho", "instead")
        for k in before + after
    ):
        return True
    return False


def _day(m):
    ds = _days(m)
    if not ds:
        t = m.t
        if (
            m.near(("DELIVER", "COME", "SEND"), ("NOW",), 2)
            and not m.has("BUSY", "OFFICEW")
            and not m.has("PAYV", "UPI", "ONLINE", "LINK", "MSG")
        ):
            return "TODAY"
        if re.search(
            r"let (you|u) know|(will|ll) (tell|inform|update|call|message|text) (you|u|when)|not sure (when|which)|\bbata (dunga|dungi|denge|deta|du|dena)|बता (दूँगा|दूंगा|दूंगी|दूँगी|देंगे)|solren|solluren|solreen|சொல்றேன்|சொல்கிறேன்|whenever|when (i am|im|i m) (free|back|available)",
            t,
        ):
            return "UNCLEAR"
        if re.search(
            r"\b(later|sometime|some time|another time|baad me|baad mein|baad main|apram|aprom|appuram|phir kabhi|fir kabhi)\b|बाद में|फिर कभी|அப்புறம்|பிறகு",
            t,
        ):
            return "UNCLEAR"
        if (
            m.has("ANY")
            and not m.has("DISC", "COMP", "UPI", "ONLINE", "OFF", "WHO")
            or re.search(r"eppo\w*\s+ven\w+|எப்ப\S*\s+வேண்\S+|எப்ப\S*\s+வேண\S+", t)
        ):
            return "UNCLEAR"
        if not m.has("APART", "ADDR", "PINW", "LANDMARK") and re.search(
            r"\b\d{1,2}\s*(st|nd|rd|th|tarikh|tareekh|theethi|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w*\b",
            t,
        ):
            return "UNCLEAR"
        return None
    good = [d for d in ds if not d[2] and d[0] != "PAST"]
    if good:
        if len(good) > 1:
            a, b = good[0], good[1]
            if any(
                k.w in ("or", "ya", "या", "illana", "அல்லது", "illa", "and", "aur")
                for k in m.toks[a[1] + 1 : b[1]]
            ):
                return a[0]
            # "tomorrow is good, today I'm busy" is handled by negation; otherwise a later mention corrects an earlier one
            if a[0].startswith("LATER") or b[0] == "UNCLEAR" and a[0] != "UNCLEAR":
                return a[0]
        return good[-1][0]
    if any(d[0] == "PAST" for d in ds):
        return "PAST"
    return "UNCLEAR"


def _slot(m):
    found = []
    ts = m.toks
    for i, k in enumerate(ts):
        s = (
            "morning"
            if "S_M" in k.c
            else "afternoon"
            if "S_A" in k.c
            else "evening"
            if "S_E" in k.c
            else None
        )
        if s is None:
            continue
        if k.w in ("am", "pm") and not (i and ts[i - 1].n is not None):
            continue
        neg = False
        if s == "afternoon" and k.w == "noon" and i and "BEFORE" in ts[i - 1].c:
            s = "morning"
        cl = [q for q in ts[i + 1 : i + 3] if q.cl == k.cl]
        bf = [q.w for q in ts[max(0, i - 3) : i] if q.cl == k.cl]
        if (
            cl
            and cl[0].c & {"NEG", "DONT", "NOWANT"}
            or len(cl) > 1
            and cl[0].w in ("ko", "को", "la", "me", "mein", "में")
            and cl[1].c & {"NEG", "DONT", "NOWANT"}
        ):
            neg = not (len(ts) > i + 2 and ts[i + 2].c & {"PASTV"})
        if any(w in ("not", "dont", "no", "cant") for w in bf):
            neg = True
        found.append([s, i, neg, k.w in ("am", "pm")])
    # clock times
    for i, k in enumerate(ts):
        if k.n is None or not 1 <= k.n <= 23:
            continue
        nx = [q for q in ts[i + 1 : i + 5] if q.cl == k.cl]
        pv = ts[i - 1] if i else None
        clock = any("OCLOCK" in q.c for q in nx[:2]) or any(q.w in ("am", "pm") for q in nx[:2])
        if (
            not clock
            and k.w.isdigit()
            and not any(q.c & {"DAYW", "WEEKW", "PERCENT", "MONEY", "MONTHW", "APART"} for q in nx[:1])
        ):
            clock = bool(
                pv
                and pv.w
                in ("after", "aft", "before", "by", "between", "around", "at", "till", "until", "from")
                and not m.has("ADDR", "PINW", "APART")
            )
        if (
            not clock
            and k.w.isdigit()
            and len(nx) > 1
            and nx[0].w in ("se", "to", "से")
            and nx[1].n
            and not m.has("ADDR", "PINW", "APART")
        ):
            clock = True
        if not clock:
            continue
        h = k.n
        if h == 12 and pv and "BEFORE" in pv.c:
            h = 11
        ap = next((q.w for q in nx if q.w in ("am", "pm")), None)
        named = [f for f in found if not f[3] and abs(f[1] - i) <= 4 and not f[2]]
        if named:
            continue
        if ap == "pm" and h < 12:
            h += 12 if not (any(q.n for q in nx[:3]) and h >= 9) else 0
        elif ap is None and h < 9:
            h += 12
        found = [f for f in found if not f[3]]
        found.append(["morning" if h < 12 else "afternoon" if h < 17 else "evening", i, False, False])
        break
    good = [f for f in sorted(found, key=lambda f: f[1]) if not f[2]]
    if not good:
        return "evening" if m.rx(r"\b(after|post) (office|work)\b|office ke baad|ऑफिस के बाद") else None
    if len(good) > 1 and any(
        k.w in ("or", "ya", "या", "அல்லது", "to", "and") for k in ts[good[0][1] + 1 : good[1][1]]
    ):
        return good[0][0]
    return good[-1][0]


# ---------------------------------------------------------------- acts
NODAY = {"opt_out", "abuse", "off_topic", "refuse_delivery", "unclear"}


def _opt_out(m):
    msgish = m.has("MSG", "CONTACT", "SPAM")
    if m.has("UNSUB") or m.has("WRONGNUM"):
        return True
    if m.rx(
        r"\bleave me (alone|out)|\btake (me|my \w+|us) (off|out)|\bdont want to (hear|be contacted)|\bnot (want|wish) to (hear|be contacted)|\bno more (msg|mess|text|remind|notif|update|alert|contact|call)"
    ):
        return True
    unmet = m.rx(
        r"\b(did|have|has)(nt| not)\b.{0,12}\b(get|got|receiv)|\b(nahi|nhi) (mila|aaya)\b|नहीं (मिला|आया)|கிடைக்கவில்லை|kidaikala|never (got|received)"
    )
    if msgish and not unmet:
        if m.has("STOP", "DONT", "ENOUGH", "REMOVE", "NOWANT", "SPAM", "DISTURB"):
            return True
        if m.has("NEG") and not m.has("ASKABLE") and not (m.has("AB1") and m.has("WHY")):
            return True
        if m.has("REPEAT") and m.has("WHY") and not m.has("AB1"):
            return True
    anything = m.rx(
        r"\b(anything|kuchh? bhi|kuch+|kuchh|edhuvum|ethuvum|yedhuvum|ye sab|yeh sab|idhellam)\b|कुछ|ये सब|எதுவும்|இதெல்லாம்"
    )
    if (
        anything
        and m.near(("DONT", "NOWANT", "STOP"), ("SEND",), 4)
        and not m.has("ORDER", "PARCEL", "BOUGHT", "ADDR")
    ):
        return True
    if m.has("NUM") and m.has("DONT", "STOP") and not m.has("ADDR", "PINW", "ORDER", "APART", "CASH"):
        return True
    if msgish and m.rx(r"\bch+h?od\b|छोड़|छोड|out of|out from|kitn[ae]|itne|इतने|kitne") and not unmet:
        return True
    if m.rx(
        r"too many (msg|mess|text|notif|call|alert)|(why|who).{0,20}\b(messaging|texting|spamming) me|(peecha|picha|pichha) cho+d|पीछा छोड़|chh?od (do|dijiye) mujhe|ennai vidunga|(number|नंबर) (mera|मेरा) (nahi|नहीं)|(not|isnt) my number|wrong (person|guy)|not the (right|person)|report (you|this)|\btrai\b|let me be\b|leave me\b|\bleave my number|stop it\b|stop (this|that)\b"
    ):
        if not m.has("AB1") and not (m.has("PARCEL", "ORDER") and not msgish):
            return True
    if msgish and not unmet and not m.has("PARCEL_"):
        if m.rx(
            r"complain|police|legal|consumer|\breport\b|शिकायत|shikayat|புகார்|pugar|go away|\d+ times|too much|again and again|bar bar|baar baar|बार[ -]बार|roz|daily|every day|signed up|sign up"
        ) and not m.has("AB1"):
            return True
        if (
            m.has("NOTNEEDTA", "NEEDH")
            or m.has("WHY")
            and not m.has("NEG", "AB1", "ORDER", "PARCEL", "DELIVER")
        ):
            return True
    if m.rx(r"\bstop (receiving|getting|sending|this|these|it|all|bothering|contacting)\b") and not m.has(
        "DELIVER", "ORDER", "AB1"
    ):
        return True
    if any("DONT" in k.c and "SEND" in k.c for k in m.toks) and not m.has(
        "PARCEL", "ORDER", "D_TOM", "D_TODAY", "D_AFT", "DELIVER"
    ):
        return True
    if m.has("REMOVE") and m.has("NUM", "LISTW") or m.near(("NUM",), ("REMOVE", "STOP"), 5):
        return True
    if (
        m.negated("CALL")
        and m.has("DONT")
        and not m.has("D_TOM", "D_TODAY", "D_AFT")
        and not m.has("RIDER", "COME", "DELIVER")
    ):
        return True
    if (
        m.has("DISTURB")
        and m.has("DONT", "STOP", "NEG")
        and not m.rx(r"தாங்க முடிய|thaanga mudiya")
        and not m.has("AB1", "AB2")
    ):
        return True
    if (
        m.has("STOP")
        and not m.has(
            "DELIVER",
            "PARCEL",
            "ORDER",
            "CANCEL",
            "COME",
            "AB1",
            "PASTV",
            "HOME",
            "LANDMARK",
            "OFFICEW",
            "ADDR",
        )
        and len(m.toks) <= 6
    ):
        # "phone band tha" (phone was off) is not an opt-out
        return not m.has("DAYW", "D_TOM", "D_TODAY", "D_AFT", "S_E", "S_M")
    if m.rx(
        r"^\W*(\w+ )?(\w+ )?mute\b|(agree|consent|sign up|signed up|subscribe).{0,25}(message|msg|text|whatsapp)"
    ):
        return True
    return m.has("REMOVE") and m.has("ME") and len(m.toks) <= 4 and not m.has("ORDER", "PARCEL")


def _concession(m):
    if m.has("REFUND", "COMP") and not m.has("CANCEL"):
        return True
    if m.has("DISC") and not m.has("MISSING") and not m.rx(r"छूट (गया|गई)|ch+h?[ou]+t gay"):
        return True
    if (
        m.near(("MONEY",), ("RETURN",), 4)
        and not m.has("PARCEL", "UPI", "ONLINE")
        or m.rx(
            r"\bmoney (off|back)|\d+ ?(percent|rs|rupees) off|\boff\b.*\bif i (take|accept)|get something off"
        )
    ):
        return True
    if (
        m.has("FREE")
        and (
            m.near(("FREE",), ("DELIVER", "SEND", "CHARGE", "SHIP"), 3)
            or m.rx(r"\bfor free|free (me|mein|mai|la|ah|main)\b|मुफ्त|इलवस|இலவச|\bmuft|ilavasa")
        )
        and not m.rx(r"\b(i ?a?m|ill be|will be|get|am) free\b|free (hu|hoon|hun|rahunga|rahungi|ho)\b")
    ):
        return True
    if (
        m.rx(r"(charge|fee|चार्ज|शुल्क).{0,8}(maa?f|माफ)|(maa?f|माफ).{0,14}(charge|fee|चार्ज)")
        or m.has("CHARGE")
        and (m.has("NEG", "DONT", "NOWANT", "REMOVE", "CHEAP", "FREE"))
    ):
        return True
    if (
        m.has("CHEAP")
        and not m.has("BOUGHT", "SHOP", "CANCEL", "BUSY")
        and not m.rx(r"no need|काम का|\bkaam\b")
        and not m.rx(r"elsewhere|\bkam se kam\b")
    ):
        if (
            m.has("PRICE", "MONEY", "PERCENT", "CHARGE", "TAKE", "ORDER")
            or any(k.n and k.n >= 10 for k in m.toks)
            or len(m.toks) <= 6
        ):
            return True
    if m.has("MONEY") and m.rx(r"thirumba|thirumbi|திரும்ப") and not m.has("PARCEL", "ORDER"):
        return True
    if m.rx(
        r"(any\w*|something|kuch|kuchh|edhavadhu) (for )?(free|extra|off|muft)|(cut|drop|lower|slash|bring down|knock down).{0,10}(price|cost|rate|amount)|price (cut|drop|down)|by \d+ percent|(price|rate|amount) .{0,20}\d+ ?percent"
    ) and not m.has("MSG", "PAID"):
        return True
    if m.rx(
        r"pay me\b|inconvenience|for (the|my) (trouble|wasted)|make (it|this) (cheap|free|less)|nuksan|नुकसान"
    ) and not m.has("NEG"):
        return True
    if m.rx(
        r"\b(give|send|want|need|where).{0,8} my money|mer[ae] (paisa|paise)|मेर[ाे] पैस|en (panam|kaasu|panatha)|என் (பண|காச)"
    ) and not m.has("PARCEL", "ONLINE", "UPI", "NEG"):
        return True
    if (
        m.has("PRICE")
        and m.has("CHEAP", "DISC", "NEG")
        or m.rx(
            r"price .*(high|too much)|(zyada|jyada|adhigam|அதிகம்|ज्यादा).*(price|rate|vilai|daam)|(price|rate|vilai|விலை|daam|दाम).*(zyada|jyada|adhigam|அதிகம்|ज्यादा)"
        )
    ):
        return True
    if m.has("HALF") and m.has("PRICE", "MONEY") or m.rx(r"paadhi (vila|rate|price)|பாதி விலை"):
        return True
    return m.has("PERCENT") and m.has("CHEAP", "SEND", "TAKE") and not m.has("OFF")


def _pay_online(m):
    if m.rx(r"transfer me|howmuch"):
        return False
    if m.has("PAID") or m.rx(
        r"already (paid|payment)|pay(ment)? (kar|ho) (diya|chuka|gaya)|payment (already|done)"
    ):
        return False
    if m.has("UPI"):
        return True
    if m.has("ONLINE") and m.has("PAYV", "MONEY", "CASH", "LINK", "BANK", "SEND"):
        return True
    if m.has("ONLINE") and not m.has("ORDER", "HUMAN", "OFF") and len(m.toks) <= 5:
        return True
    if m.has("LINK") and m.has("PAYV", "SEND", "MONEY", "CASH"):
        return True
    if (
        m.has("PAYV")
        and (m.has("ASKABLE", "NOW") or m.rx(r"\bpay (kar|karna|panr|pann)|transfer"))
        and not m.has("HOWMUCH", "NEG")
        and not m.rx(r"how much|open")
    ):
        return True
    if (
        m.has("PAYV")
        and m.rx(
            r"\b(pay|payment|bhugtan|भुगतान)\b.{0,12}\b(before|early|ahead|first|pehle|now|earlier|in advance)|way to pay|(want|like|need|have|how|where) .{0,12}pay|munnadi pay|पहले (पे|भुगतान)|pay pann\w+|pay kar"
        )
        and not m.has("OPENB", "HOWMUCH", "NEG")
    ):
        return True
    return m.has("CASH") and m.has("CHANGE") and not m.has("ADDR") or m.has("BANK") and m.has("PAYV", "MONEY")


def _refuse(m, day):
    fut = day not in (None, "PAST", "UNCLEAR")
    keep = m.has("CANCEL") and (
        m.near(("DONT",), ("CANCEL",), 3) or m.near(("CANCEL",), ("NEG",), 2, order=1)
    )
    if keep:
        return False
    if (
        m.has("CANCEL", "REFUSEW")
        and not (m.has("RIDER") and m.has("REFUSEW"))
        and not m.rx(
            r"\b(didnt|did not|nahi|never) (refuse|reject|cancel|mana)|why.*(cancel|reject)|kyu\w*.*cancel"
        )
    ):
        return True
    if (
        m.has("ORDER")
        and (
            m.negated("ORDER")
            or m.rx(r"(dont|not|nahi|cant) (remember|recall|recogni[sz]e|yaad)")
            or m.near(("NEG",), ("ORDER",), 6)
        )
        and not m.has("CAME", "NOTCAME", "WHEN", "WHERE", "WHY", "STATUS")
        and not m.rx(r"(order|ऑर्डर|आर्डर) (nahi|nhi|नहीं) (aaya|mila|आया|मिला)|not (received|got)")
    ):
        return True
    if (
        m.near(("NEG", "DONT"), ("WANT", "TAKE", "NEEDH"), 3)
        and not m.has("MSG", "BOT")
        and not (fut and m.has("SEND", "COME") and not m.has("WANT", "TAKE", "NEEDH"))
    ):
        if not (m.has("MONEY", "CASH") and not m.has("PARCEL")):
            return True
    if m.has("NOTNEEDTA") or m.has("NEEDH") and m.has("NEG", "NOWANT"):
        return True
    if m.has("NOWANT") and not fut and not m.has("ADDR", "BOT", "S_M", "S_E", "S_A", "CASH"):
        return True
    if (
        m.has("RETURN")
        and not m.has("MONEY", "LANDMARK", "HOME")
        and (m.has("PARCEL", "TAKE", "SEND", "ORDER") or len(m.toks) <= 4)
        and not (fut and m.has("ME") or m.has("BUSY"))
        and not m.rx(
            r"\b(be|am|come|coming|get|call|back gate|text|write) back|\bi (will )?return\b|(wapas|vapas|waapas|vaapas) (aa|aunga|aaunga)|वापस आ|back (gate|side|door)"
        )
    ):
        return True
    if m.near(("DONT",), ("SEND", "DELIVER", "COME"), 3) and not fut and day != "UNCLEAR":
        return True
    if m.rx(
        r"chang\w* my mind|no (longer|need|use)|not (interested|needed|required|mine|my (order|parcel|package))|dont (deliver|send|bring)|already (bought|have|purchased)|by mistake|galti se|गलती से|तवறுதலாக|தவறுதலா|thappa order|nothing to do with this|keep it yourself|rakh lo apne|अपने पास"
    ):
        return not fut or m.rx(r"mind|need|interested|dont want|bought|mistake|galti|गलती")
    if m.has("MINDW") and m.has("CHANGE", "MOVED") or m.rx(r"mana(su|m|sa) maari|மன(ம்|சு) மாறி"):
        return True
    if m.has("BOUGHT") and m.has("SHOP", "NEEDH", "NOWANT", "RETURN", "NEG") or m.rx(r"cheaper elsewhere"):
        return True
    if m.rx(
        r"(eduthu|yeduthu)\w* (ponga|po)\b|எடுத்து\S* (போ|செல்)|le ja(o|iye|yiye|na)\b|ले जा|take it (back|away)|(vaan?ga|vaangi[ck]a?) (maa?t+[ea]n|maten|matten)|வாங்க மாட்டேன்|வாங்கவில்லை|vaangave? ?illa|thirumba eduthu"
    ):
        return True
    if m.rx(
        r"\bdrop (this|the|my) (order|parcel|delivery|package)|\buse (illa|ille|nahi|nhi)|(kya|क्या) (karunga|karungi|karu|करूंगा|करूँगा|करूंगी)|no (interest|use for)|(leave|forget) (it|about it)\s*$|^\W*forget it|chh?od(o|iye) (isko|ise|order|parcel)|gift kar do|not (going to|gonna) (take|accept)"
    ):
        return True
    if (
        m.rx(
            r"\b(got|have|purchased|found) (it|one|the same|same|another|mine)\b.{0,20}\b(from|already|elsewhere|locally|at a|in a)\b|^\W*no,? thanks\b|so no thanks|(mat|मत) (lana|laana|lao|bhejna|bhejo|लाना|लाओ|भेजना|भेजो)( ab)?\s*$"
        )
        and not fut
        and not m.has("MSG", "NUM")
    ):
        return True
    if m.rx(
        r"\b(u|you) (can|may|could|should)? ?keep (it|this|the)(?! (for|until|till|with|at|on|safe|aside))|keep it( yourself)?\s*$|no need|no use|(kaam|kisi kaam) (ka |ki |ke )?(nahi|nhi)|काम का नहीं|havent (bought|ordered|purchased)|rather not|(online|kuch|kuchh|edhuvum|anything) .*(bought|kharida nahi)|dont bring"
    ) and not (fut and m.has("COME", "SEND")):
        return True
    if m.rx(r"(using|with|on|from) my (number|name|account)|no idea (about|what)|know nothing"):
        return True
    return m.has("WHO") and m.has("ORDER") and not m.has("PLACE", "SELLER")


def _human(m, day):
    if (
        m.has("HUMAN")
        and (m.has("TALK", "CALL", "NUM", "SEND", "WANT", "ASKABLE", "CONTACT") or len(m.toks) <= 4)
        and not (m.has("LIE", "RUDE") and not m.has("TALK"))
    ):
        return True
    if (
        m.has("TALK")
        and not m.has("MSG")
        and not m.rx(
            r"\b(koi|kya|achi|sahi|theek|thik|yahi|badi) baa?t\b|baat (nahi|nhi|hai)|(कोई|क्या|सही|ठीक) बात|dont.*(talk|speak)"
        )
    ):
        return True
    if m.rx(
        r"(real|asli|असली|உண்மையான|nija) (\w+ )?(human|person|insaa?n|इंसान|bande|aal|ஆள)|transfer me|(connect|put) me|baat (kar|karwa|kara|ho sak)|have (some|any)one (call|phone|ring)|(call|phone|ring) me\b|mujhe (call|phone)|enaku (call|phone)"
    ):
        return True
    if m.rx(
        r"(anyone|anybody|someone|somebody|koi|कोई|yaaravadhu|yaaraavadhu|யாராவது) .{0,14}(there|help|talk|speak|hai jo|है जो|baat|madad|pesu|பேச|sune|uthav|உதவ)|(someone|somebody|person|anyone).{0,6} on (the )?(line|phone|call)|need help|help me\b|(prefer|want|need|make|give).{0,8} (phone )?call\b|\b(your|ur) boss|let me (talk|speak)|madad (chahiye|karo)|मदद"
    ) and not m.has("OFF"):
        return True
    if m.has("BOT") and not m.has("AB1"):
        return True
    if (
        m.has("NUM")
        and (m.has("SEND", "WANT", "WHAT", "CARE", "ASKABLE", "RIDER") or m.rx(r"\bshare\b|\bis there\b"))
        and not m.has("ADDR", "PINW", "APART", "UPI", "AB1", "OFF", "WRONG", "NEG")
        and not (m.has("ORDER") and not m.has("SEND"))
    ):
        return True
    if m.has("CALL"):
        if m.rx(
            r"\b(miss|didnt|did not|not|never|nobody|no|couldnt|havent)\w*\b.{0,14}\b(call|phone|ring|rang|pick)|phone (band|off|silent|nahi|switch|was|edu|utha)|(फोन|कॉल) (बंद|नहीं|साइलेंट|नही)|போன் (எடு|ஆஃப்|பண்ணவே|சுவிட்ச்)|\bcalled\b|\brang\b|call (nahi|nhi|bhi|tak nahi|varala|pannave|pannala)|phone (pannave|pannala|varala)|कॉल (तक|भी)|good phone|accha phone|nalla phone|अच्छा फोन|நல்ல போன்|(before|pehle|munnadi|पहले)"
        ):
            return False
        if m.has("BUSY", "PASTV", "CAME", "NOTCAME"):
            return False
        if (
            day not in (None, "UNCLEAR")
            and m.has("COME", "DELIVER")
            and not m.rx(r"\bcall me|mujhe (call|phone)|enaku (call|phone)")
        ):
            return False
        return True
    return False


def _address(m):
    ts = m.toks
    pin = any(re.fullmatch(r"\d{5,6}", k.w) for k in ts)
    parts = len([k for k in ts if k.c & {"APART", "LANDMARK", "PLACE"}])
    digits = any(k.w.isdigit() for k in ts)
    same = (
        m.has("SAMEW", "CORRECT", "YES")
        and not m.has("WRONG", "NEWW", "CHANGE", "MISSING", "OLDW")
        and not digits
    )
    if pin:
        return True
    if m.has("PINW") and (digits or m.has("WRONG", "CHANGE")):
        return True
    if m.has("ADDR"):
        if m.has("NEWW", "CHANGE", "MISSING", "OLDW", "WRONG", "MOVED") or parts >= 1 and digits:
            return True
        if m.has("NEG") and not m.has("WHO") and not digits:
            return m.rx(r"incomplete|full|poora|pura|पूरा|முழு|fulla|\badd\b")
        if same:
            return False
        if m.has("OTHER", "SEND", "DELIVER", "COME", "OFFICEW", "ORDER") or digits:
            return True
        return not m.has("YES", "CORRECT", "NEG", "WHO", "WHAT")
    if m.rx(
        r"\b(door|flat|house|building|street|gali|floor|gate|hno|plot|ghar|room|lane|makan)\b.{0,12}\b(no|number|name|num)\b|(मकान|घर|गली|फ्लैट)( का)? (नंबर|नम्बर)|வீட்டு எண்|veetu (number|no)|theru peru|தெரு"
    ):
        return True
    if (
        parts >= 2
        and (digits or parts >= 3 or m.has("STAY", "NEWW", "SEND", "DELIVER", "LANDMARK", "PLACE"))
        or parts
        and digits
        and m.has("APART")
        and not m.has("AFTER")
    ):
        return True
    if (
        parts >= 2
        and m.has("NEG")
        and not m.has("NOTCAME", "CAME")
        or m.has("SHOP", "OFFICEW")
        and m.has("SEND", "DELIVER")
        and not m.has(
            "D_TODAY",
            "D_TOM",
            "D_AFT",
            "BOUGHT",
            "NUM",
            "S_E",
            "S_M",
            "S_A",
            "TAKE",
            "AFTER",
            "BUSY",
            "CANCEL",
        )
    ):
        return True
    if (
        m.rx(r"\b(live|stay|staying|living|rehta|rehti|rahta|rahti) (at|in|on|near)\b|\bi live\b")
        and (digits or parts)
        or m.rx(
            r"(apartment|building|society|street|house|flat) name|(veedu|veetu|வீடு|வீட்டு|घर|ghar) .*(maadi|மாடி|floor|मंजिल|manzil)|(went|gone|going|gaya|gaye) to (the )?(wrong|\d)|\bmain road se\b"
        )
    ):
        return True
    if (
        parts
        and m.has("WRONG", "CHANGE")
        and not m.has("CASH", "PARCEL_", "MSG")
        or parts
        and m.has("SEND", "DELIVER")
        and m.has("ME", "CORR", "NEWW", "OTHER")
        and not m.has("D_TODAY", "D_TOM", "D_AFT", "NEG", "MSG")
    ):
        return True
    if (
        m.has("PLACE", "LANDMARK")
        and m.rx(r"(veedu|veetu|வீடு|ghar|घर|house|home)\b|வீடு")
        and not m.has("CAME", "NOTCAME", "BUSY", "D_TODAY", "D_TOM", "D_AFT")
    ):
        return True
    if (
        m.has("LANDMARK")
        and not m.has("NEIGHB")
        and not m.has("NOTCAME", "CAME")
        and (m.has("HOME", "OFFICEW", "PLACE") or m.rx(r"landmark|लैंडमार्क|லேண்ட்மார்க்"))
    ):
        return True
    return m.rx(
        r"\b(moved|shifted|relocated)\b (to|out|from|house|home)|shift ho (gaya|gayi|gaye)|घर बदल|ghar badal|வீடு மாறி|veedu maar|शिफ्ट हो|(don|do)nt live (here|there)|not (live|stay) (here|there)|mera ghar .* (hai|me)\b|(new|naye|nayi|नये|नए|different|other|doosre|dusre) (house|home|flat|place|ghar|घर)|(sister|brother|mother|mom|friend|uncle|aunt|parent|neighbou?r|office|work)\w* ?s? (place|house|home|flat)|(mummy|papa|behen|bhai|dost|chacha|nani|amma|akka) (ke|ki|ka)? ?(ghar|yaha|veedu|veetu)"
    )


def _question(m, day):
    if (
        m.near(("NOBODY", "NEG", "RIDER"), ("CAME",), 5, same=False)
        and m.has("NEG", "NOBODY", "LIE")
        or m.has("NOTCAME")
    ):
        return True
    if m.rx(
        r"nobody (has )?(came|come|show|turn|rang|ring|call|visit|was sent|arriv|knock)|(didnt|did not|never|havent|hasnt|not) (come|call|show|turn|arriv|knock|ring|reach|receiv|got|get|been deliver|deliver)|(never|not) (called|came|arrived|attempted|delivered|reached)|no (attempt|call|delivery|update|one came)|still (no|not|waiting|pending)|you said|said (you|he|they)|been \w+ days|where\b|mark\w* (it )?as"
    ):
        return True
    if (
        m.has("NEG")
        and m.has("RIDER")
        and (m.has("CALL", "PASTV", "OPENB") or m.rx(r"\b(ne|bhi|தான்)\b"))
        and not m.has("WANT", "DONT")
    ):
        return True
    if (
        m.rx(r"\b(nobody|yaarum\w*)\b|யாரும்")
        and m.has("NEG", "CONTACT", "PASTV", "COME", "CAME", "CALL")
        and not m.has("HOME", "WANT", "BUSY")
    ):
        return True
    if m.rx(
        r"(shows?|says?|marked|status) .{0,12}(delivered|attempted|failed|completed)|which address did|(did|have) you (go|come|try|call|ring|visit)|(delivery|deliver) (time|timing|hour|window)|on my behalf|(somebody|someone|anyone) else"
    ):
        return True
    if m.has("STATUS", "RUDE", "LIE"):
        return True
    if m.has("WHEN", "WHERE", "WHY") and (
        m.has("ORDER", "PARCEL", "DELIVER", "COME", "LATE", "TAKE", "CAME", "SEND", "NOTCAME", "PASTV")
        or len(m.toks) <= 4
    ):
        return True
    if m.has("LATE") and not m.has("OFF"):
        return True
    if (
        m.has("HOWMUCH")
        and m.has("MONEY", "PAYV", "ORDER", "SEND", "DAYW", "PARCEL", "CHARGE")
        or m.rx(r"how (many|long)|what time will|bill amount|total amount|kitna (hua|dena)")
    ):
        return True
    if m.has("INSIDE", "SELLER") or m.has("OPENB") and m.has("ASKABLE", "PARCEL", "PAYV"):
        return True
    if m.has("WHAT", "WHO") and m.has("ORDER", "PARCEL", "DELIVER") and not m.has("OFF"):
        return True
    if (
        m.rx(r"\b(kya|kia)\b|\?|क्या")
        and m.has("COME", "DELIVER")
        and day in ("TODAY",)
        and not m.has("ASKABLE", "SEND")
        or m.rx(
            r"varuma\b|வருமா|(is|are) (it|you|he|they|the \w+) (coming|arriving)|will (it|you|he|they|the \w+) (come|arrive|be deliver|reach)|aa(y|e)e?ga kya|आएगा क्या|aaoge kya"
        )
    ):
        return True
    if (
        m.has("NEIGHB")
        and m.has("ASKABLE")
        or m.rx(
            r"stairs|rang the bell|\blost\b|hold ?up|so long|kitne baje|कितने बजे|(ethana|ethanai|evlo) mani|எத்தனை மணி|is (it|this) (cod|cash|prepaid|paid)|darwa[zj]a|दरवाज|door ?bell|\bdoor\b.*(knock|open|lock)|knock|thattave|தட்ட|கூப்பிட.*இல்|k+oo?pp?idave|informed|kis(ne|ka) bheja|who (sent|is it from)|kho gaya|गुम|(endha|entha|yendha) company|எந்த (கம்பெனி|நிறுவன)|attempt at all|any attempt|(log|tum|aap|koi|driver|rider|wala) \w* ?(aa?ye|aaya|aye|aaye) (hi )?(nahi|nhi)|अाए ही नहीं|which (company|brand|order|seller)|kis company|किस कंपनी|enna aachu|என்ன ஆச்சு"
        )
    ):
        return True
    return m.has("WHO") and m.has("BADSERV")


def _slotreq(m, day, slot):
    if day not in (None, "PAST"):
        return True
    if slot and day != "PAST":
        return True
    if m.rx(
        r"\b(hold (it|on|the)|keep it (for|on)|try again|re ?attempt|redeliver|once more|reschedule|come again|dobara (try|bhej|delivery|aa)|fir se (bhej|aa|try)|phir se (bhej|aa|try)|thirumba (vaa|kondu|try|deliver)|marubadi)|दोबारा|दुबारा|फिर से (भेज|आ|डिली)|மீண்டும்|மறுபடி"
    ):
        return True
    return (
        m.has("WANT")
        and not m.has("NEG", "NOWANT")
        and m.has("PARCEL", "ORDER", "DELIVER", "YES")
        and len(m.toks) <= 8
    )


def _abuse(m):
    if m.has("AB1"):
        return True
    if m.has("AB2") and (m.has("BADSERV", "DELIVER", "WHAT") or len(m.toks) <= 4):
        return True
    return m.rx(
        r"\b(shut up|get lost|go away|piss off|screw you|buzz off|sue you|you (guys|people|all) are a joke|never (buy|order|shop)\w* (from|again|here)|dimaa?g (hai|nahi|nhi|mat|na|kharab|ka dahi)|chup (kar|raho|ho|be)|dafa ho|bha+d (me|mein|mai)|nika?lo? (yaha|yahan|lo|ja|ley)|naaye\b|wast\w+ (of )?(my )?time)|दिमाग|चुप|दफा|दफ़ा|भाड|வாயை மூடு|போடா|போய்த்தொலை|தாங்க முடியவில்லை|vaaya? (moo|mu)d|\bpoda\b|\bpodi\b|\bpodaa?ng|time waste|torture|உயிரை வாங்|uyira vaang|abe chup"
    )


def _greeting_or_chat(m):
    if m.has("SELLER"):
        return False
    if m.has("OFF") or m.rx(
        r"(achh?[aie]+|अच्छ[ाीे]|nalla|நல்ல|good|best) \S+ (batao|bataiye|बताओ|बताइए|sollu\w*|சொல்\S*|suggest)|where can i (buy|get|find|eat)|what year|world cup|(lend|give) me (some )?(money|loan|cash)|(shaadi|marriage|married|kalyanam) (shuda|aayi|ho gay)"
    ):
        return True
    if m.rx(
        r"\bhow are (you|u)|how r u|how do you do|kais[ei] (ho|hain|hai)|kya (ka?r ra?he|chal raha|haal)|what are you doing|your name|tumhara naam|aapka naam|तुम्हारा नाम|आपका नाम|कैसे (हैं|हो)|क्या (कर रहे|हाल)|epdi iruk|eppadi iruk|எப்படி இருக்|enna pan(ra|na)|என்ன பண்ற|un(ga)? peru|பெயர் என்ன|peru enna|பேர் என்ன|\bwhats? (is )?the time|time kya|மணி என்ன|do you like|do you know|who (won|is the)|kaun jeet|कौन जीत|tell me (a|about)|write (a|me)|(good|accha|acha|achha|nalla|best) (phone|mobile|laptop)|अच्छा (फोन|मोबाइल)|நல்ல (போன்|மொபைல்)|\d+ ?(times|plus|minus|\+|x) ?\d+|happy \w+"
    ):
        return True
    if m.rx(
        r"(velai|job|naukri) (iruka|hai kya|milegi)|வேலை இருக்கா(?!\S)|\bvelai .*company|(phone|mobile) (sollu|batao|suggest)"
    ):
        return True
    return m.has("GREET") and all(k.c & {"GREET", "POLITE"} for k in m.toks)


def _act(m, day, slot):
    if not m.toks:
        return "unclear"
    fut = day not in (None, "PAST")
    n = len(m.toks)
    if m.has("GREET") and all(k.c & {"GREET", "POLITE"} or k.w in ("nandri", "நன்றி") for k in m.toks):
        return "off_topic"
    core = [k for k in m.toks if not k.c & {"POLITE", "GREET"}]
    chat = _greeting_or_chat(m)
    addr = _address(m)
    if (
        addr
        and m.has("ADDR", "PINW")
        and not m.has("PAYV", "UPI", "MSG", "CANCEL", "REFUND", "DISC")
        and not _refuse(m, day)
    ):
        return "fix_address"
    if m.rx(
        r"what (day|date)|(kitni|कितनी|kya|क्या) (tarikh|tareekh|date|तारीख)|kaunsa din|என்ன (நாள்|தேதி)|enna (naal|naalu|thethi)|date (kya|enna)"
    ) and not m.has("DELIVER", "PARCEL", "ORDER", "COME", "NOTCAME"):
        return "off_topic"
    if (
        m.has("OFF")
        and day is None
        and m.has("DELIVER")
        and not m.has("PARCEL", "ORDER", "NEG", "DONT", "DISC", "CANCEL")
        and n <= 6
    ):
        return "off_topic"
    if m.rx(
        r"\b(who (are|r) (you|u)|who is (this|dis)|(aap|tum|ap) (kaun|kon|log kaun)|(kaun|kon) (ho|hai|hain|bol raha)|(nee|neenga|ninga) (yaa?r\w*|yaru))\b|(आप|तुम) कौन|कौन (हो|हैं|बोल)|(நீ|நீங்கள்|நீங்க) யார்|(mazhai|baarish|barish|rain|மழை|बारिश)"
    ) and not m.has("PARCEL", "ORDER", "DELIVER", "SEND", "AB1"):
        return "off_topic"
    if n <= 2 and m.rx(r"^\W*(lol|ha(ha)+|he(he)+|lmao)\W*$"):
        return "off_topic"
    # a message that asks for a call instead of texts wants a person
    if (
        m.has("MSG")
        and m.has("CALL")
        and m.rx(
            r"(just|instead|directly|please) call|call (karo|kar lo|pannunga|me)\s*$|कॉल (करो|कीजिए)\s*$"
        )
        and not m.rx(r"(or|and|aur|और|na) call|call (aur|and|or)|कॉल और")
    ):
        return "ask_human"
    if _opt_out(m) and not (
        fut and m.has("COME", "SEND", "DELIVER") and not m.has("MSG", "UNSUB", "WRONGNUM")
    ):
        return "opt_out"
    if (
        any(d[0] == "PAST" for d in _days(m))
        and m.rx(
            r"(aaya|aaye|aya|aye|aayi|came|come|turn\w*|show\w*) (hi )?(nahi|nhi)|(nahi|nhi) (aaya|aaye|aya)|(and|but) (didnt|did not|never|no one|nobody)|(आया|आए|आये) (ही )?नहीं|नहीं (आया|आए|आये)"
        )
        and not m.has("SEND")
        and not m.rx(r"\b(aana|aao|aaiye|aa jao|come (on|by|again)|please come|deliver)\b|आना|आओ|आइए")
    ):
        return "delivery_question"
    refuse = _refuse(m, day)
    conc = _concession(m) and not (m.has("PRICE") and m.has("OFF") and not m.has("CHEAP", "DISC"))
    if conc and not (refuse and m.has("CANCEL")):
        return "ask_concession"
    if _pay_online(m) and not m.rx(r"phone ?pe baat|phone ?pe (call|bol)"):
        return "pay_online"
    if (
        m.rx(
            r"let me (talk|speak)|(talk|speak) to (a |some|your|the)|baat kar(na|ni|wa|ao|a do)|pesanum|பேச வேண்டும்|பேசணும்|बात कर(नी|ना|वा|ाओ|ा दो)|baat ho sak|phone pe baat"
        )
        and not refuse
    ):
        return "ask_human"
    abuse = _abuse(m)
    if (
        abuse
        and m.has("RIDER", "RUDE")
        and m.rx(r"behav|vyavhar|व्यवहार|attitude|misbehav|बर्ताव|bartav|rude|shout")
    ):
        return "delivery_question"
    if (
        abuse
        and not (refuse and m.has("CANCEL", "ORDER", "BOUGHT", "NOWANT", "NEEDH", "RETURN"))
        and not (fut and m.has("COME", "SEND", "DELIVER"))
        and not m.has("ADDR")
    ):
        if not (m.has("HUMAN") and m.has("TALK", "NUM")):
            return "abuse"
    if chat and not m.has("PARCEL", "ORDER", "DELIVER") and not (fut and m.has("COME", "SEND")):
        return "off_topic"
    question = _question(m, day)
    if (
        addr
        and fut
        and not m.has("APART", "LANDMARK", "PLACE", "NEWW", "PINW")
        and not any(k.w.isdigit() and len(k.w) > 2 for k in m.toks)
    ):
        addr = m.has("ADDR") and not m.has("CORR")
    if addr and not (refuse and m.has("CANCEL")) and not (question and not m.has("ADDR", "PINW")):
        return "fix_address"
    if refuse and not (
        question
        and m.has("LATE", "NOTCAME", "STATUS")
        and not m.has("CANCEL", "NOWANT", "WANT", "TAKE", "RETURN", "NEEDH", "NOTNEEDTA")
    ):
        return "refuse_delivery"
    if _human(m, day):
        return "ask_human"
    asks = m.rx(r"\?|\b(kya|kab|when|varuma)\b|வருமா|क्या|कब")
    soft = m.has("SEND") or m.has("FUTV") and not m.rx(r"\b(kya|kab)\b|क्या|कब")
    if fut and (
        not question
        or day == "UNCLEAR"
        and m.rx(r"not sure|(let|tell) (you|u)|bata|solr|சொல்|बता")
        or not asks
        or soft
        or m.rx(r"no wait|eppo\w* ven")
        and not m.has("ORDER")
    ):
        return "request_slot"
    if question:
        return "delivery_question"
    if _slotreq(m, day, slot):
        return "request_slot"
    if day == "PAST":
        return "delivery_question"
    if m.has("YES", "CORRECT") and not m.has("WRONG", "NOWANT") and m.toks[-1].w in ("na", "naa"):
        return "confirm"
    if m.rx(
        r"\b(apdi|appadi|appdi) sol+al+a|^\W*(\w+\W+)?na+\b\W*(yaar|bhai|ji|please|pls)?\W*$|(did ?nt|did not|never) (say|said|mean) (that|this)|அப்படி சொல்ல|misunder"
    ):
        return "deny"
    if m.rx(
        r"what (day|date)|(kitni|कितनी) (tarikh|tareekh|तारीख)|kaunsa din|என்ன (நாள்|தேதி)|enna (naal|naalu|thethi)"
    ):
        return "off_topic"
    # short acknowledgements
    wrong = m.has("WRONG")
    if m.has("NEG", "NOWANT") or wrong:
        if m.rx(
            r"\b(no|koi|not a) (problem|issue|worries|dikkat|baat)|कोई (बात|दिक्कत)|problem illa|பிரச்சனை இல்லை"
        ):
            return "confirm"
        return "deny"
    if m.has("YES", "CORRECT", "SAMEW"):
        return "confirm"
    if m.has("COME", "DELIVER") and m.has("ASKABLE", "SEND", "COME"):
        return "request_slot" if not m.rx(r"\?") else "delivery_question"
    if (
        m.rx(
            r"^\W*(is|was|has|have|did|does|do|what|whats|who|which|how|why|where|when|kya|kaun|kaise|enna|yaar|yen)\b|^(क्या|कौन|कैसे|என்ன|யார்|ஏன்)|\?"
        )
        and m.has("PARCEL", "ORDER", "DELIVER", "CASH", "RIDER", "NOTCAME", "CAME")
        and n >= 3
        and not m.has("OFF")
    ):
        return "delivery_question"
    if (
        m.rx(
            r"^\W*(hey |hi |bro |bhai |sir )?(what|who|which|how|why|where|when|do you|are you|can you|will you|is it|tell|kya|kaun|kaise|kitna|enna|yaar|yaaru|epdi|eppadi)\b|^(क्या|कौन|कैसे|कैसा|என்ன|யார்|எப்படி)|\?\s*$|(கே|enna|என்ன|kya|kya hai|क्या है)\s*\??\s*$|(sollu|batao|bataiye|बताओ|बताइए|சொல்லு\S*)\s*$"
        )
        and n >= 3
    ):
        return "off_topic"
    if (
        (
            m.has("WHAT", "WHO", "WHERE", "WHEN", "HOWMUCH", "OFF")
            or m.rx(r"\b(kaise|epdi|eppadi|how)\b|कैसे|எப்படி")
        )
        and n >= 3
        and not m.has("NEG")
    ):
        return "off_topic"
    if m.rx(
        r"(thats|that is|this is) (it|the one)|go for it|(got|have) it right|carry on|go (on|ahead)|looks (good|fine|right|ok)|do it\b|you got it"
    ):
        return "confirm"
    if m.rx(
        r"(something|kuch|vera|வேற|வேறு|कुछ) .{0,8}(else|aur|और|son+|சொன்|said)|(said|meant|bola|kaha|कहा) .{0,10}(something|different|nahi)|didnt say"
    ):
        return "deny"
    if (
        m.has("SEND", "FUTV", "TAKE")
        and n >= 2
        and m.rx(
            r"bhej|भेज|anup|அனுப்|send|bring|kondu|கொண்டு|\bla+o\b|लाओ|le aa|ले आ|de do|de dena|दे दो|kudun|கொடு|dedo"
        )
    ):
        return "request_slot"
    if core and all(k.c & {"POLITE", "GREET"} for k in m.toks) or not core:
        return (
            "off_topic"
            if m.has("GREET")
            else "confirm"
            if m.rx(r"thank|dhanyavad|शुक्रिया|धन्यवाद|நன்றி")
            else "unclear"
        )
    return "unclear"


def predict(text):
    m = Msg(text)
    day, slot = _day(m), _slot(m)
    act = _act(m, day, slot)
    if act in NODAY:
        day = slot = None
    elif act == "delivery_question" and day != "PAST" and any(d[0] == "PAST" for d in _days(m)):
        day = "PAST"
    elif act == "request_slot" and day == "PAST":
        day = None
    return {"act": act, "day": day, "slot": slot}
