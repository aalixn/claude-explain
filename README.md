<p align="center"><img src="assets/logo.svg" width="96" alt="Claude Explain logo"></p>

<h1 align="center">Claude Explain</h1>

An Anki add-on that explains your flashcards with Claude, right in the reviewer. It is built for students who make cards from lecture notes, especially with [AnkiPapers](https://ankiweb.net/shared/info/344934142).

By **Aalian Khan**.

## Features

- **Four explanation modes:** Simple, Exam, MCAT and Deep. Deep uses Opus, and the others use Sonnet. You can change the model for each mode.
- **Grounded in your notes:** if the card came from AnkiPapers, Claude reads that lecture's notes and treats them as the source of truth. It won't contradict them, and it checks any analogy against them before using it.
- **Follow-up questions** with short, direct answers.
- **Lecture quiz:** exam-style multiple-choice questions on the whole lecture. The wrong options are plausible, as on a real exam.
- **Diagrams:** `/gen diagram` draws a simple, low-token SVG diagram of the card. `/gen` also makes mnemonics and other short snippets.
- **Save to the card:** Save to field, Add to field and Save highlight write into the card's extra-info field (Supplement or Back Extra).
- **Auto-explain on Again:** when you miss a card, an explanation is ready by the time you look.
- **Leech helper:** when a card becomes a leech, Claude splits it into simpler cards from your notes. You review them before they're added, and the original is suspended.
- **Streaming:** answers appear as they're written, with a soft fade.
- **Compact UI:** a small centered bar. The follow-up box stays hidden until you need it.

## Install

1. Download the latest `.ankiaddon` from [Releases](../../releases).
2. Double-click it, or in Anki go to Tools → Add-ons → Install from file.
3. Restart Anki.
4. Get an API key at [console.anthropic.com](https://console.anthropic.com). Paste it into Tools → Add-ons → Claude Explain → Config → `api_key`.

## Use

Flip a card to the answer side. The Claude bar appears under it.

| Control | What it does |
| --- | --- |
| Simple / Exam / MCAT / Deep | Explain the card at that level |
| Diagram | Draw a simple diagram of the card |
| Quiz | Multiple-choice quiz on the whole lecture |
| Save icon (Shift+X) | Save the explanation to the card, replacing an earlier saved one |
| Plus icon (Shift+A) | Add what's on screen as an extra block |
| Speech-bubble icon | Show the follow-up box (`/gen mnemonic`, `/gen diagram`, or any question) |
| Marker icon (Shift+S) | Save only the text you highlighted |
| X | Explain with the default mode |

Every setting is documented in the add-on's Config screen ([`config.md`](claude_explain/config.md)).

## Privacy and cost

Card text, card images and, when available, your lecture notes are sent to the Anthropic API. The add-on uses your own API key and makes calls only when you click a button, or when auto-explain or the leech helper is on. The API key is stored in Anki's add-on config and never leaves your machine except in requests to Anthropic.

## AnkiPapers

Claude Explain reads AnkiPapers lecture notes through the `AnkiPapers_Source` field. To stop AnkiPapers' "Add Cards to Anki" from overwriting edits and saved Claude blocks, a small patch to AnkiPapers' `core/card_manager.py` is needed. It isn't part of this repository.

## License

[MIT](LICENSE)
