# Model card: the reader's two small models

**Real accuracy is unknown.** No real reply to a delivery bot has ever been tested.

## What they are

| File | Does | Trained on | Fingerprint |
|---|---|---|---|
| `model.json.gz` | Sorts a message into one of 12 types | 5,116 rows | `b8cb8af06d41528c` |
| `language.json.gz` | Guesses the language of Roman-letter text | 2,418 of our own rows | `c069ec04209c53d8` |

The 12 types are `abuse`, `ask_concession`, `ask_human`, `confirm`, `delivery_question`, `deny`, `fix_address`,
`off_topic`, `opt_out`, `pay_online`, `refuse_delivery` and `request_slot`.

Both count pieces of 2 to 4 letters inside words, give rare pieces more weight, and are trained in plain Python
(12 passes, step 3, seed 1). Row order matters. A message takes about 1 ms on a laptop. The loader refuses a
file whose contents do not match its fingerprint.

## Licence

The two model files are offered under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The code is MIT.

Contains information from HINT3, which is made available here under the
[Open Database License (ODbL)](https://opendatacommons.org/licenses/odbl/1-0/).

Sources and their licences are listed in [THIRD_PARTY_DATA.md](../THIRD_PARTY_DATA.md). No lawyer has checked how
ODbL or the comment authors' own rights apply to a trained model.

## Use

Meant for reading a customer's reply after a failed delivery, together with the rules in `src/nlu/`, in an app
that reads back every change and writes only after a clear yes. The classifier alone settles only off-topic
messages. It is not a general intent classifier, and nothing should act on it without that read-back.

## Data

| Rows | Source | In the repo |
|---:|---|---|
| 4,028 | Our AI-written delivery replies | Yes |
| 611 | HINT3 training files, our labels | Yes |
| 177 | IndicVoices Tamil sheets | No, fetched |
| 300 | Public Hinglish YouTube and Tanglish comments | No, fetched |

There is no CoMuMDR, Swiggy or Customer_support text in the training rows.

## Cutoffs

They travel inside `model.json.gz`.

| Name | Value | Used when |
|---|---:|---|
| `off_topic_alone` | 0.80 | Rules found nothing, the classifier says off-topic |
| `off_topic_over_booking` | 0.98 | Rules read a booking type, the classifier says off-topic |
| `stop_hint` | 0.10 | A chance of "stop" at or above this pauses the chat |
| `clear_yes` | 0.90 | Both readers say yes, but it is not a plain yes |
| `stop_in_address` | 0.50 | An address reply looks like a stop. Not re-tested |

## Rebuild

```bash
python classifier/fetch_open.py
```

```bash
python classifier/train.py --check
```

Without `--check`, `train.py` writes both files. Compare fingerprints, never the `.gz` files, which differ
between Python versions.

## Limits

- The delivery rows and the 602 delivery tests are AI-written. No Hindi or Tamil speaker has checked any label.
- Its confidence is not a true probability.
- Cutoffs were chosen partly on held-back Swiggy and CoMuMDR rows, and the rules were tuned while reading some.
  None of that text is in the model or the repository.
- The Tamil score flatters it: 117 of the 176 Tamil tests come from the same sheets it learned from.
- The off-topic gain is mainly on familiar kinds of chat.
- Rules and classifier can be wrong together: both make the same mistake on 8 of the 602.
- A short Roman-letter reply keeps the chat's current language, even if the message is in another one.
- The optional AI fallback in the design is not in this repository and has never run live.

Scores for each version are in [RESULTS.md](RESULTS.md).
