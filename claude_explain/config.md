*Claude Explain — by Aalian Khan*

**api_key** – your Anthropic API key from console.anthropic.com (or set the `ANTHROPIC_API_KEY` environment variable instead).

**model** – `claude-sonnet-5-5` (best balance), `claude-haiku-5-5` (cheapest/fastest), or `claude-opus-5-5` (best, priciest).

**mode_models** – per-button model overrides, e.g. `{"deep": "claude-opus-5-5", "simple": "claude-haiku-5-5"}`. Buttons not listed use **model**. Follow-ups use the same model as the explanation they follow.

**default_mode** – what the shortcut uses: `simple`, `exam`, `mcat` or `deep`.

**shortcut** / **save_shortcut** – keys on the answer side. Set `save_shortcut` to `""` to disable.

**explanation_field** – list of fields "Save to field" tries, in order; the first one the card has is used. The explanation is added *below* whatever is already in that field (your own notes are kept), and saving again replaces the previous Claude explanation instead of stacking. AnkiPapers cards use **Supplement**, standard Cloze uses **Back Extra**.

**max_images** – how many images from the note are sent to Claude (0 = text only).

**show_bar** – show the Claude buttons under the answer.