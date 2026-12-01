*Claude Explain — by Aalian Khan*

**api_key** – your Anthropic API key from console.anthropic.com (or set the `ANTHROPIC_API_KEY` environment variable instead).

**model** – `claude-sonnet-5-5` (best balance), `claude-haiku-5-5` (cheapest/fastest), or `claude-opus-5-5` (best, priciest).

**mode_models** – per-button model overrides, e.g. `{"deep": "claude-opus-5-5", "simple": "claude-haiku-5-5"}`. Buttons not listed use **model**. Follow-ups use the same model as the explanation they follow.

**default_mode** – what the shortcut uses: `simple`, `exam`, `mcat` or `deep`.

**shortcut** / **save_shortcut** – keys on the answer side. Set `save_shortcut` to `""` to disable.

**selection_shortcut** – key that saves whatever you've highlighted inside the Claude explanation (same as the Save highlight button). Set to `""` to disable.

**explanation_field** – list of fields "Save to field" tries, in order; the first one the card has is used. The explanation is added *below* whatever is already in that field (your own notes are kept), and saving again replaces the previous Claude explanation instead of stacking. AnkiPapers cards use **Supplement**, standard Cloze uses **Back Extra**.

**max_images** – how many images from the note are sent to Claude (0 = text only).

**show_bar** – show the Claude buttons under the answer.

**lecture_context** – for AnkiPapers cards, send the section of your lecture paper the card came from (heading to next heading), so explanations use your notes' wording. Labels show "your notes" when this was used. **lecture_context_lines** caps how many lines of the section are sent (centred on the card).

**lecture_scope** – `"paper"` (default) sends your whole lecture paper when it is under **lecture_paper_chars** (~15,000 characters, roughly 4,000 tokens, about a cent on Sonnet) so a mechanism explained earlier in your notes is available too; longer papers, or `"section"`, send only the part under the card's heading. Claude is told your notes are the source of truth: it can add background, but must not say anything that contradicts them.

**auto_explain_on_again** – when you press Again, quietly fetch an explanation in the background; it's waiting when the card comes back. **auto_again_mode** picks the style (`exam` by default). **auto_save_on_again** also saves it into Supplement / Back Extra automatically (off by default). **auto_skip_if_saved** skips cards that already have a saved explanation, so you aren't charged twice.

**ankipapers_addon** – folder name of the AnkiPapers add-on (only change this if AnkiPapers is installed under a different number).

**generate_model** / **gen_max_tokens** – the `/gen` command (type it in the follow-up box, e.g. `/gen mnemonic`, `/gen one-line example`, `/gen exam question`). It sends only the card's own text, no images and no lecture notes, and caps the reply at **gen_max_tokens** (~40 words), so each use costs a fraction of a cent. **Save to field** then adds the snippet under what's already on the card without replacing a saved explanation.

**/gen diagram** – type `/gen diagram` (or `/diagram`, or click the Diagram button) to get one small, simple diagram of the card drawn as an SVG, and `/gen diagram <hint>` to steer it, e.g. `/gen diagram flow of water from madreporite to tube feet`. It sends only the card's text plus a short slice (~2,500 characters) of your lecture notes around the card, so Claude draws what your notes say, and caps the reply at **diagram_max_tokens**. Set **diagram_use_notes** to `false` to send the card text alone (cheaper). **diagram_model** picks the model (`claude-haiku-5-5` is cheapest). **Save to field** then stores the diagram as an image file on the card (it syncs to your phone like any picture); saved diagrams, highlights and `/gen` snippets are kept when you later save a full explanation.

**add_shortcut** – key for the **Add to field** button (default Shift+A). It adds whatever is on screen (a follow-up answer, a `/gen` snippet, a diagram, or the full explanation) as an extra block under what's already on the card, so you can keep building up the card. **Save to field** instead swaps the previous full explanation for the one on screen. Set `add_shortcut` to `""` to disable.


**font_size** – text size of the Claude Explain panel in pixels, independent of your card font. Default 13. Try 12 for smaller or 15 for bigger.

**show_followup_box** – `false` (default) hides the follow-up text box until you click the speech-bubble icon in the bar. Set `true` to always show it.

**Leech helper** – when a card becomes a leech (Anki's own rule: the deck's leech threshold, 8 lapses by default), Claude splits it into simpler cards based on your lecture notes. You can edit or untick them, then add them to the same deck, tagged `leech-split`. Adding them suspends the original. If you skip, the original stays active and is suspended if it becomes a leech again.
- **leech_helper** – `true`/`false` to turn it on or off.
- **leech_model** – model used (blank = same as Exam mode).
- **leech_max_cards** – most cards to suggest (default 4).
- **leech_note_type** – note type for the new cards (default `Basic`; uses its first two fields).
- **leech_tag** – tag added to the new cards (default `leech-split`).

**stream** – `true` (default) shows explanations as Claude writes them, with a soft fade at the bottom edge. `false` waits for the full answer.

**Quiz** – the Quiz button writes exam-style multiple-choice questions on the whole lecture from your notes, with plausible wrong answers.
- **quiz_questions** – questions per quiz (default 5).
- **quiz_model** – model used (blank = same as Exam mode).
