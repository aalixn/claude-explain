# Changelog

Versions marked **(release)** have a downloadable `.ankiaddon` on the Releases page. The others were intermediate builds that weren't kept separately. Their changes are included in the next release.

## 1.0.0 (release)
- **Lecture quiz:** a new Quiz mode writes exam-style multiple-choice questions on the whole lecture from your notes. Wrong options come from the same category as the answer, so they're plausible. A correct answer turns green with a small animation, and the panel edge turns green. The score is shown at the end.
- **Streaming:** explanations appear as Claude writes them, with a soft fade at the bottom edge instead of a typing cursor. Set `stream` to `false` to turn it off.
- New settings: `stream`, `quiz_questions`, `quiz_model`, `quiz_max_tokens`.

## 0.9.1 (release)
- **Leech helper:** adding the split cards now suspends the original, and a notice tells you.

## 0.9.0
- **Leech helper:** when a card becomes a leech, Claude suggests 2–4 simpler cards based on your lecture notes. You can edit or untick each one, then add them to the same deck tagged `leech-split`. If the card becomes a leech again, it's suspended.

## 0.8.3 (release)
- The follow-up text box is hidden until you click the new speech-bubble icon (`show_followup_box`).

## 0.8.2
- The button row is centered.

## 0.8.1
- Flat buttons: Anki's raised default button style no longer applies.
- `font_size` (in pixels) replaces `font_scale`, so the panel size doesn't depend on the card font.

## 0.8.0
- **Redesigned bar:** the modes are in one segmented control, and Save, Add and Highlight are small icon buttons with tooltips.

## 0.7.2 (release)
- Larger panel text, with a new `font_scale` setting.

## 0.7.1
- **Add to field** button (Shift+A): adds whatever is on screen as an extra block without replacing what's already saved.

## 0.7.0 (release)
- **`/gen diagram`:** a simple, low-token SVG diagram of the card, saved to the card as an image. It's grounded in your notes.
- Saved highlights and snippets are marked as extras, so a later Save to field no longer deletes them.

## 0.6.0 (release)
- **`/gen` snippets:** short generated content such as mnemonics, from the follow-up box.
- **Save highlight** (Shift+S): save only the part of an explanation you highlighted.
- The "You: …" line is shown only when your follow-up is a question ending in "?".

## 0.4 – 0.5
- **Grounded in your AnkiPapers lecture notes:** explanations follow your notes and never contradict them, and analogies are checked against them.
- Follow-up answers are short and direct.
- **Auto-explain on Again**, with an optional auto-save.
- A "your notes" label shows when notes were used.

## 0.3.2 (release)
- **Save to field:** saves the explanation into the card's extra-info field (Supplement or Back Extra) without a "Claude:" header.
- A model per mode: Deep uses Opus, and the others use Sonnet.
- Author set to Aalian Khan.

## 0.1 – 0.3
- First version: Simple, Exam, MCAT and Deep explanations in the reviewer, and follow-up questions.
