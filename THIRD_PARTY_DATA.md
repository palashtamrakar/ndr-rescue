# Data used by the reader, and its licences

`LICENSE` (MIT) covers the code only. Data keeps its own licence, listed here. The licence of the two model
files is named in [classifier/MODEL_CARD.md](classifier/MODEL_CARD.md).

## In this repository

| Data | Where | Licence |
|---|---|---|
| 4,028 delivery replies, used for training | `classifier/data/ours/` | CC BY 4.0 |
| 602 test replies and 275 test cases | `tests/nlu/data/` | CC BY 4.0 |
| 611 HINT3 rows selected and relabelled, used for training | `classifier/data/hint3/` | ODbL 1.0, contents DbCL 1.0 |
| 922 HINT3 gaming-chat messages, used only for a test | `tests/nlu/hint3_offtopic/` | ODbL 1.0, contents DbCL 1.0 |

**Our rows and tests** were written for this project, the rows and replies by an AI model. No Hindi or Tamil
speaker has checked them. None is a real customer's message. 44 of the 4,028 rows are the same as one of the organisers'
sample messages, if capitals and punctuation are ignored. We do not offer those rows under our licence.

**HINT3**, by Haptik: <https://github.com/hellohaptik/HINT3>. We selected 611 rows from its training files,
gave them our own types and hid links, emails, handles and long numbers. The test messages come from its
Powerplay11 test file, masked the same way. Both folders are Derivative Databases offered under the
[Open Database License 1.0](https://opendatacommons.org/licenses/odbl/1-0/), with individual contents under the
[Database Contents License 1.0](https://opendatacommons.org/licenses/dbcl/1-0/).

`classifier/mix.csv` holds only the source, row number and our type of each training row. It has no text.

## The font

**Anek Latin**, by Ek Type: `src/core/web/anek-latin.woff2` and `anek-latin-ext.woff2`, under the SIL Open Font License 1.1.
The licence text is beside them, in [OFL.txt](src/core/web/OFL.txt)..

## Fetched, not included

`classifier/fetch_open.py` downloads these pinned versions into `classifier/data/fetched/`, which git ignores.
The addresses and checksums are in `classifier/sources.json`.

| Data | Rows used | Licence as stated by the source |
|---|---:|---|
| [IndicVoices](https://github.com/AI4Bharat/IndicVoices), AI4Bharat: two Tamil text sheets | 177 | CC BY 4.0 according to the paper. The repository states none |
| [Hinglish YouTube comments](https://huggingface.co/datasets/shae2977/hinglish-youtube-sentiments-dataset), shae2977 | 150 | CC BY 4.0 as labelled. Commenters keep their own rights |
| [Tanglish-Corpus-185k](https://huggingface.co/datasets/vishnu-n/Tanglish-Corpus-185k), vishnu-n | 150 | CC BY 4.0 as labelled. Commenters keep their own rights |

The committed model learned from these rows. It stores weights for pieces of 2 to 4 letters, not messages.
