"""Claude Explain by Aalian Khan — ask Claude why a card's answer is right, right inside the Anki reviewer.

On the answer side of a card you get a small bar of buttons (Simple / Exam / MCAT / Deep),
a follow-up box, and a "Save to field" button that writes the explanation into the note
so it syncs to AnkiMobile/AnkiDroid.

For AnkiPapers cards, the section of the lecture paper the card came from is sent along,
so explanations follow the student's own notes. Pressing Again on a card quietly fetches
an explanation in the background, ready the next time the card's answer is shown.
"""

import base64
import hashlib
import importlib
import sys
import json
import os
import random
import re
import time
import urllib.parse
from html import escape as _esc

import requests
from anki.utils import strip_html
from aqt import gui_hooks, mw
from aqt.operations.note import update_note
from aqt.reviewer import Reviewer
from aqt.utils import showInfo, tooltip

ADDON = __name__
API_URL = "https://api.anthropic.com/v1/messages"
IMG_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
}

MODES = {
    "simple": "Explain it simply, like to a smart first-year student. Add one everyday analogy only if it maps accurately. Max ~120 words.",
    "exam": "Explain it for a university biology exam: the key mechanism, why the answer is right, "
    "and the most common trap or confusion. Max ~200 words.",
    "mcat": "Explain it MCAT-style: the core concept, how it links to 1-2 related high-yield topics, "
    "then one short MCAT-style practice question with the answer hidden at the end in <i>italics</i>. Max ~250 words.",
    "deep": "Give a thorough explanation of the full mechanism step by step, including the why behind each step. Max ~400 words.",
}

SYSTEM = (
    "You are a tutor helping a university biology student understand an Anki flashcard. "
    "The student can see the answer already; your job is to explain WHY it is correct so it sticks. "
    "Accuracy matters more than cleverness: a wrong explanation is worse than none, so never invent details, "
    "and if you are unsure how something works, say so. "
    "Analogies are risky: use one only if every part maps correctly onto the real structure. State what each part "
    "stands for (for example 'bulb = ampulla') and say where the analogy breaks down; if it does not map cleanly, skip it. "
    "If the card itself looks wrong or misleading, say so briefly. "
    "Output ONLY an HTML fragment using <p>, <ul>, <ol>, <li>, <b>, <i>, <sub>, <sup>, <br>. "
    "No markdown, no code fences, no headings, no <script> or <style>."
)

DEFAULT_FIELDS = ["Explanation", "Supplement", "Back Extra", "Extra", "Extra Info"]
CE_BLOCK = re.compile(r'<div class="claude-explain">.*?</div>', re.S | re.I)
# Blocks saved as extras (highlights, /gen snippets, diagrams) carry this invisible marker, so saving a
# full explanation replaces only the earlier full explanation and leaves the extras alone.
CE_EXTRA = "<!--ce-extra-->"


def _strip_full_blocks(value: str) -> str:
    return CE_BLOCK.sub(lambda m: m.group(0) if CE_EXTRA in m.group(0) else "", value or "")

FOLLOWUP = (
    "The student is asking a quick follow-up question about this card. Answer ONLY what they asked, directly, "
    "in 1-3 short sentences, unless they clearly ask for more detail. Do not re-explain the card or add "
    "background they did not ask for. Question: "
)

GEN_RE = re.compile(r"^/(g|gen|generate|diagram|img)\b\s*(.*)$", re.I | re.S)
DIAGRAM_RE = re.compile(r"^(?:diagram|draw|sketch|image|picture|img)\b\s*(.*)$", re.I | re.S)
GEN_SYSTEM = (
    "You write tiny add-ons for a university biology student's Anki flashcards, to be saved on the card. "
    "Do exactly what the instruction asks, about this card only, in ONE short snippet of at most ~40 words. "
    "No preamble, no headings, no explanation of what you did. Plain HTML only (<b>, <i>, <br>, <sub>, <sup>). "
    "Be accurate and never contradict the card; if you are unsure of a fact, leave it out."
)

DIAGRAM_SYSTEM = (
    "You draw ONE very simple diagram for a university biology student's Anki flashcard, as SVG. "
    "Output ONLY the <svg> element, nothing before or after it.\n"
    "Rules:\n"
    "- viewBox=\"0 0 600 380\". No <style>, scripts, external images or fonts; presentation attributes only.\n"
    "- Keep it minimal: at most about 12 labelled parts and 25 elements in total. Boxes, circles, simple shapes and arrows. "
    "No decoration, no shading.\n"
    "- Draw only what the card is about, using only facts in the card or lecture notes given; never add facts or "
    "contradict the notes. Label parts with the card's own terms, 1-3 words each, font-size 16-20.\n"
    "- Every label sits on a light-filled shape (fill #f4f4f4 or a pale tint) with dark text (#222), so it is readable on "
    "both light and dark card backgrounds. Lines and arrows #666, stroke-width 2. No background rectangle.\n"
    "- Arrowheads via <marker> if needed. Make the arrow directions match the real flow or sequence.\n"
    "- If the card is not naturally visual, draw the simplest sensible relationship: parts of a whole, a sequence, or a comparison.\n"
    "- If the student gave a hint, follow it."
)

# card_id -> {"messages": [...], "html": str, "model": str}
_sessions: dict = {}
# card ids with a request in flight
_pending: set = set()
# card_id -> last /gen snippet (label + html), and the cards whose box is currently showing one
_gen: dict = {}
_showing_gen: set = set()
# card_id -> SVG source of the last /gen diagram (absent when the last /gen was a text snippet)
_gen_svg: dict = {}


def cfg() -> dict:
    return mw.addonManager.getConfig(ADDON) or {}


def _target_fields() -> list:
    f = cfg().get("explanation_field", DEFAULT_FIELDS)
    fields = [f] if isinstance(f, str) else list(f or [])
    return fields + [d for d in DEFAULT_FIELDS if d not in fields]


# ---------- card → prompt ----------

def _card_images(note, limit: int) -> list:
    blocks, seen = [], set()
    media_dir = mw.col.media.dir()
    for val in note.values():
        for src in re.findall(r'<img[^>]+src=["\']([^"\']+)["\']', val, re.I):
            src = urllib.parse.unquote(src)
            if src in seen or len(blocks) >= limit:
                continue
            seen.add(src)
            path = os.path.join(media_dir, os.path.basename(src))
            mtype = IMG_TYPES.get(os.path.splitext(path)[1].lower())
            if not mtype or not os.path.exists(path) or os.path.getsize(path) > 4_500_000:
                continue
            with open(path, "rb") as f:
                data = base64.b64encode(f.read()).decode()
            blocks.append({"type": "image", "source": {"type": "base64", "media_type": mtype, "data": data}})
    return blocks


# ---------- AnkiPapers lecture context ----------

_AP_MODULES = None
HEADING_LINE = re.compile(r"^\s{0,3}(#{1,6})\s+\S")


def _ankipapers():
    """(storage, card_manager) modules of the AnkiPapers add-on, or (None, None)."""
    global _AP_MODULES
    if _AP_MODULES is not None and _AP_MODULES[0] is not None:
        return _AP_MODULES
    names = [str(cfg().get("ankipapers_addon") or "344934142")]
    names += sorted({m.split(".")[0] for m in list(sys.modules) if m.endswith(".core.storage")})
    for name in names:
        try:
            st = importlib.import_module(f"{name}.core.storage")
            cm = importlib.import_module(f"{name}.core.card_manager")
        except Exception:
            continue
        if hasattr(st, "load_paper"):
            _AP_MODULES = (st, cm)
            return _AP_MODULES
    _AP_MODULES = (None, None)
    return _AP_MODULES


def _lecture_section(note, scope=None, max_chars=None, max_lines=None) -> str:
    """The heading section of the AnkiPapers paper this note came from, or ''.

    scope / max_chars / max_lines override the config (used by the cheap /gen diagram request).
    """
    c = cfg()
    if not c.get("lecture_context", True) or "AnkiPapers_Source" not in note:
        return ""
    m = re.match(r"^(.+):(\d+)$", strip_html(note["AnkiPapers_Source"]).strip())
    if not m:
        return ""
    st, cm = _ankipapers()
    if st is None:
        return ""
    try:
        paper = st.load_paper(m.group(1))
    except Exception:
        return ""
    content = getattr(paper, "content", "") if paper else ""
    if not content:
        return ""
    line = None
    try:
        line = cm.current_line_for_note(paper, note.id)
    except Exception:
        pass
    lines = content.split("\n")
    line = int(m.group(2)) if line is None else line
    line = max(0, min(line, len(lines) - 1))

    # From the nearest heading above the card to the next heading at the same or a higher level.
    start, level = 0, 7
    for i in range(line, -1, -1):
        h = HEADING_LINE.match(lines[i])
        if h:
            start, level = i, len(h.group(1))
            break
    end = len(lines)
    for i in range(line + 1, len(lines)):
        h = HEADING_LINE.match(lines[i])
        if h and len(h.group(1)) <= level:
            end = i
            break

    marked = list(lines)
    marked[line] = marked[line] + "   ◀ THIS CARD"
    limit = int(max_lines or c.get("lecture_context_lines", 80))
    cap = int(max_chars or 0)
    max_chars = cap or int(c.get("lecture_context_chars", 8000))
    if (scope or c.get("lecture_scope", "paper")) == "paper" and len(content) <= int(c.get("lecture_paper_chars", 15000)):
        # The whole lecture, so a mechanism explained earlier in the notes is available too.
        section = marked
        max_chars = int(c.get("lecture_paper_chars", 15000)) + 500
    elif end - start > limit:
        lo = max(start + 1, line - limit // 2)
        hi = min(end, lo + limit)
        section = [marked[start]] + (["…"] if lo > start + 1 else []) + marked[lo:hi] + (["…"] if hi < end else [])
    else:
        section = marked[start:end]

    text = "\n".join(section)
    text = re.sub(r"<!--ap:[^>]*-->", "", text)
    text = re.sub(r"!\[[^\]]*\]\(data:[^)]*\)", "[image]", text)
    text = re.sub(r"data:image/[^)\s\"']+", "[image]", text)
    title = getattr(paper, "title", "") or ""
    out = (f"Paper: {title}\n" if title else "") + text.strip()
    return out[:max_chars]


def _card_context(card) -> tuple:
    """(content blocks for the API, whether lecture notes were included)."""
    c = cfg()
    note = card.note()
    q = strip_html(CE_BLOCK.sub("", card.question())).strip()
    a = strip_html(CE_BLOCK.sub("", card.answer())).strip()
    fields = "\n".join(
        f"{name}: {strip_html(CE_BLOCK.sub('', val)).strip()}"
        for name, val in note.items()
        if strip_html(CE_BLOCK.sub("", val)).strip()
    )
    deck = mw.col.decks.name(card.did)
    text = (
        f"Deck: {deck}\n\n"
        f"FRONT (as shown):\n{q}\n\n"
        f"BACK (as shown):\n{a}\n\n"
        f"RAW FIELDS:\n{fields}"
    )
    lecture = _lecture_section(note)
    if lecture:
        text = (
            "LECTURE NOTES: the student's own notes for this lecture (the card's line is marked ◀ THIS CARD). "
            "They are the source of truth for what this course teaches. Base the explanation on them: use their "
            "terms and facts, connect the card to the points around it, and never contradict them. "
            "You may add helpful background, but it must be consistent with the notes: never state anything that "
            "contradicts them, and if something you would normally say conflicts with the notes, leave it out and "
            "follow the notes. Do not add a separate section or label for extra material; weave it in naturally. "
            "Check any analogy against the notes (which part does what) before using it, and skip it if you "
            "cannot map every part.\n"
            f"<notes>\n{lecture}\n</notes>\n\n" + text
        )
    return _card_images(note, int(c.get("max_images", 3))) + [{"type": "text", "text": text}], bool(lecture)


# ---------- API ----------

def _model_for(mode: str) -> str:
    c = cfg()
    per_mode = c.get("mode_models", {"deep": "claude-opus-5-5"}) or {}
    return per_mode.get(mode) or c.get("model", "claude-sonnet-5-5")


def _call_claude(messages: list, model: str, system: str = None, max_tokens: int = None, on_text=None) -> str:
    c = cfg()
    key = (c.get("api_key") or "").strip() or os.environ.get("ANTHROPIC_API_KEY", "")
    body = {
        "model": model,
        "max_tokens": int(max_tokens or c.get("max_tokens", 1200)),
        "system": system or SYSTEM,
        "messages": messages,
    }
    if on_text:
        body["stream"] = True
    r = requests.post(
        API_URL,
        headers={
            "x-api-key": key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        },
        json=body,
        timeout=90,
        stream=bool(on_text),
    )
    if r.status_code != 200:
        try:
            msg = r.json().get("error", {}).get("message", r.text)
        except Exception:
            msg = r.text
        raise RuntimeError(f"Claude API error {r.status_code}: {msg}")
    if not on_text:
        out = "".join(b.get("text", "") for b in r.json().get("content", []) if b.get("type") == "text")
        return _clean(out)
    parts, last = [], 0.0
    for raw in r.iter_lines():
        line = raw.decode("utf-8", "replace") if raw else ""
        if not line.startswith("data:"):
            continue
        try:
            ev = json.loads(line[5:].strip())
        except ValueError:
            continue
        if ev.get("type") == "content_block_delta" and ev.get("delta", {}).get("type") == "text_delta":
            parts.append(ev["delta"].get("text", ""))
            now = time.monotonic()
            if now - last > 0.12:
                last = now
                on_text("".join(parts))
        elif ev.get("type") == "error":
            raise RuntimeError(ev.get("error", {}).get("message", "stream error"))
    return _clean("".join(parts))


def _partial_html(text: str) -> str:
    """Clean half-written HTML so it can be shown mid-stream (drop a tag that isn't finished yet)."""
    return re.sub(r"<[^>]*$", "", _clean(text))


def _clean(html: str) -> str:
    html = re.sub(r"^```(?:html)?|```$", "", html.strip(), flags=re.M).strip()
    html = re.sub(r"<\s*(script|style|iframe)[^>]*>.*?<\s*/\s*\1\s*>", "", html, flags=re.S | re.I)
    html = re.sub(r"</?div[^>]*>", "", html, flags=re.I)
    html = re.sub(r"\son\w+\s*=\s*(\"[^\"]*\"|'[^']*')", "", html, flags=re.I)
    return html


# ---------- reviewer UI ----------

def _set_output(html: str, streaming: bool = False) -> None:
    js = (
        "(function(){var e=document.getElementById('ce-out');"
        f"if(e){{e.innerHTML={json.dumps(html)};e.style.display='block';e.classList.remove('ce-right');"
        f"e.classList.{'add' if streaming else 'remove'}('ce-streaming');}}}})()"
    )
    mw.reviewer.web.eval(js)


def _key_set() -> bool:
    return bool((cfg().get("api_key") or "").strip() or os.environ.get("ANTHROPIC_API_KEY"))


def _label(mode: str, model: str, notes: bool, auto: bool = False) -> str:
    short = model.replace("claude-", "").split("-")[0].title()
    parts = (["AUTO"] if auto else []) + [mode.upper(), short] + (["your notes"] if notes else [])
    return f"<p class='ce-label'>{' · '.join(parts)}</p>"


def _has_key() -> bool:
    if _key_set():
        return True
    showInfo(
        "Claude Explain needs an Anthropic API key.\n\n"
        "Get one at console.anthropic.com, then paste it into\n"
        "Tools → Add-ons → Claude Explain → Config → \"api_key\"."
    )
    return False


def _request(cid: int, messages: list, prefix_html: str, model: str,
             show: bool = True, after=None) -> None:
    """Ask Claude in the background and store the reply in _sessions[cid].

    show: put a "thinking" line in the reviewer now and the reply (or error) when it lands.
    Quiet requests (auto-explain) only update the reviewer if that card's answer is showing.
    after: called with the session on success, on the main thread.
    """
    if show:
        _showing_gen.discard(cid)
        _set_output(prefix_html + "<p class='ce-wait'><i>Asking Claude…</i></p>")
    _pending.add(cid)

    def on_done(fut):
        _pending.discard(cid)
        try:
            reply, err = fut.result(), None
        except Exception as e:  # noqa: BLE001
            reply, err = None, f"<p class='ce-err'>{e}</p>"
        sess = _sessions.setdefault(cid, {"messages": [], "html": ""})
        if reply is not None:
            sess["messages"] = messages + [{"role": "assistant", "content": reply}]
            sess["html"] = prefix_html + reply
            sess["model"] = model
            if after:
                try:
                    after(sess)
                except Exception as e:  # noqa: BLE001
                    print(f"[Claude Explain] {e}")
        elif not show:
            print(f"[Claude Explain] auto-explain failed: {err}")
        r = mw.reviewer
        if r.card and r.card.id == cid and (show or (reply is not None and r.state == "answer")):
            _set_output(sess["html"] if reply is not None else prefix_html + err)

    on_text = None
    if show and cfg().get("stream", True):
        def on_text(partial):  # background thread
            def ui():
                rr = mw.reviewer
                if cid in _pending and rr.card and rr.card.id == cid:
                    _set_output(prefix_html + _partial_html(partial), streaming=True)
            mw.taskman.run_on_main(ui)

    mw.taskman.run_in_background(lambda: _call_claude(messages, model, on_text=on_text), on_done)


def _run(card, messages: list, prefix_html: str, model: str) -> None:
    _request(card.id, messages, prefix_html, model, show=True)


def explain(mode: str) -> None:
    r = mw.reviewer
    if not r.card:
        return
    if r.state != "answer":
        tooltip("Show the answer first.")
        return
    if not _has_key():
        return
    instr = MODES.get(mode, MODES["exam"])
    content, notes = _card_context(r.card)
    content = content + [{"type": "text", "text": f"\n\nTask: {instr}"}]
    model = _model_for(mode)
    _run(r.card, [{"role": "user", "content": content}], _label(mode, model, notes), model)


def generate(instr: str) -> None:
    """/gen <what you want>: a short, card-only snippet, cheap on tokens, ready to save."""
    r = mw.reviewer
    card, c = r.card, cfg()
    dm = DIAGRAM_RE.match(instr.strip())
    if dm:
        _generate_diagram(card, dm.group(1).strip())
        return
    _gen_svg.pop(card.id, None)
    instr = instr.strip() or "a short memory hook (mnemonic or vivid image) for this card"
    q = strip_html(CE_BLOCK.sub("", card.question())).strip()
    a = strip_html(CE_BLOCK.sub("", card.answer())).strip()
    text = (a if q and q in a else f"{q}\n---\n{a}")[:1500]
    messages = [{"role": "user", "content": [{"type": "text", "text": f"CARD:\n{text}\n\nGENERATE: {instr}"}]}]
    model = c.get("generate_model") or "claude-sonnet-5-5"
    label = _label("gen", model, False)
    cid = card.id
    _set_output(label + "<p class='ce-wait'><i>Generating…</i></p>")

    def done(fut):
        try:
            reply, err = fut.result(), None
        except Exception as e:  # noqa: BLE001
            reply, err = None, f"<p class='ce-err'>{e}</p>"
        if reply is not None:
            _gen[cid] = label + reply
        rr = mw.reviewer
        if rr.card and rr.card.id == cid:
            if reply is not None:
                _showing_gen.add(cid)
            _set_output(_gen[cid] if reply is not None else label + err)

    mw.taskman.run_in_background(
        lambda: _call_claude(messages, model, system=GEN_SYSTEM, max_tokens=int(c.get("gen_max_tokens", 200))),
        done,
    )


def _finish_svg(svg: str) -> str:
    """Strip anything active or external from model-made SVG and give it a fixed, scalable frame."""
    svg = re.sub(r"<\s*(script|foreignObject|style|iframe|image)\b[^>]*>.*?<\s*/\s*\1\s*>", "", svg, flags=re.S | re.I)
    svg = re.sub(r"<\s*(script|foreignObject|style|iframe|image)\b[^>]*/\s*>", "", svg, flags=re.I)
    svg = re.sub(r"\son\w+\s*=\s*(\"[^\"]*\"|'[^']*')", "", svg, flags=re.I)
    svg = re.sub(r"\s(?:xlink:)?href\s*=\s*(\"[^\"]*\"|'[^']*')", "", svg, flags=re.I)
    m = re.match(r"<svg\b([^>]*)>", svg, re.I | re.S)
    attrs = m.group(1)
    vb = re.search(r"viewBox\s*=\s*[\"']([^\"']+)[\"']", attrs, re.I)
    nums = re.findall(r"-?\d+(?:\.\d+)?", vb.group(1)) if vb else []
    box = [float(n) for n in nums[:4]] if len(nums) >= 4 and float(nums[2]) > 0 and float(nums[3]) > 0 else [0, 0, 600, 380]
    for name in ("xmlns", "viewBox", "width", "height"):
        attrs = re.sub(rf"\s{name}\s*=\s*(\"[^\"]*\"|'[^']*')", "", attrs, flags=re.I)
    root = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="%g %g %g %g" width="%d" height="%d"%s>'
        % (box[0], box[1], box[2], box[3], box[2], box[3], attrs.rstrip("/ "))
    )
    return root + svg[m.end():]


def _generate_diagram(card, hint: str) -> None:
    """/gen diagram [hint]: one small SVG drawn from the card (and its lecture section), cheap on tokens."""
    c, cid = cfg(), card.id
    q = strip_html(CE_BLOCK.sub("", card.question())).strip()
    a = strip_html(CE_BLOCK.sub("", card.answer())).strip()
    text = (a if q and q in a else f"{q}\n---\n{a}")[:1500]
    notes = ""
    if c.get("diagram_use_notes", True):
        try:
            notes = _lecture_section(
                card.note(), scope="section", max_chars=int(c.get("diagram_notes_chars", 2500)), max_lines=30
            )
        except Exception:  # noqa: BLE001
            notes = ""
    prompt = f"CARD:\n{text}\n"
    if notes:
        prompt += f"\nLECTURE NOTES (the student's own; the diagram must agree with them):\n{notes}\n"
    prompt += "\nDRAW: " + (hint or "the simplest diagram that shows what this card is about")
    messages = [{"role": "user", "content": [{"type": "text", "text": prompt}]}]
    model = c.get("diagram_model") or c.get("generate_model") or "claude-sonnet-5-5"
    label = _label("diagram", model, bool(notes))
    _set_output(label + "<p class='ce-wait'><i>Drawing…</i></p>")

    def done(fut):
        svg, err = None, None
        try:
            out = fut.result()
            m = re.search(r"<svg\b.*?</svg>", out, re.S | re.I)
            if m:
                svg = _finish_svg(m.group(0))
            elif "<svg" in out.lower():
                err = "The diagram was too big and got cut off. Try again, or add a hint like /gen diagram just the 3 main parts."
            else:
                err = "Claude didn't return a diagram. Try again, or add a hint like /gen diagram flow of water."
        except Exception as e:  # noqa: BLE001
            err = str(e)
        rr = mw.reviewer
        if svg:
            _gen[cid] = label + svg + "<p class='ce-label'>Save to field (or Shift+X) adds this as an image on the card.</p>"
            _gen_svg[cid] = svg
            if rr.card and rr.card.id == cid:
                _showing_gen.add(cid)
        if rr.card and rr.card.id == cid:
            _set_output(_gen[cid] if svg else label + f"<p class='ce-err'>{err}</p>")

    mw.taskman.run_in_background(
        lambda: _call_claude(messages, model, system=DIAGRAM_SYSTEM, max_tokens=int(c.get("diagram_max_tokens", 1800))),
        done,
    )


def save_diagram(card, svg: str) -> None:
    """Write the SVG into the collection's media folder and add it to the card as an image."""
    name = f"claude_diagram_{card.nid}_{hashlib.md5(svg.encode('utf-8')).hexdigest()[:8]}.svg"
    try:
        try:
            fname = mw.col.media.write_data(name, svg.encode("utf-8"))
        except AttributeError:  # very old Anki
            with open(os.path.join(mw.col.media.dir(), name), "wb") as f:
                f.write(svg.encode("utf-8"))
            fname = name
    except Exception as e:  # noqa: BLE001
        showInfo(f"Couldn't save the diagram file: {e}")
        return
    _save_html(card, f'<img src="{fname}" style="max-width:100%;height:auto">', replace=False, what="Diagram")


def ask(question: str) -> None:
    r = mw.reviewer
    question = question.strip()
    if not r.card or not question or not _has_key():
        return
    g = GEN_RE.match(question)
    if g:
        cmd, rest = g.group(1).lower(), g.group(2)
        generate(("diagram " + rest) if cmd in ("diagram", "img") else rest)
        return
    sess = _sessions.get(r.card.id)
    if sess and sess["messages"]:
        messages = sess["messages"] + [{"role": "user", "content": FOLLOWUP + question}]
        prefix = sess["html"]
        model = sess.get("model") or _model_for("")
    else:
        content, _ = _card_context(r.card)
        messages = [{"role": "user", "content": content + [{"type": "text", "text": "\n\n" + FOLLOWUP + question}]}]
        prefix = ""
        model = _model_for("")
    # Show what was asked only when it is a real question (ends with "?"); plain requests like
    # "pronunciation" just get their answer.
    if question.rstrip().endswith("?"):
        safe_q = question.replace("&", "&amp;").replace("<", "&lt;")
        prefix += f"<p class='ce-q'><b>You:</b> {safe_q}</p>"
    _run(r.card, messages, prefix, model)


def _save_html(card, html: str, quiet: bool = False, replace: bool = True, what: str = None) -> bool:
    """Write an explanation into the card's extra-info field. True if a write was started.

    replace: swap out any earlier saved explanation (a full save). With replace=False the new
    block is added after what is there, so several highlighted snippets can pile up.
    """
    note = card.note()
    field = next((f for f in _target_fields() if f in note), None)
    if not field:
        if not quiet:
            showInfo(
                "This note type has none of these fields: " + ", ".join(_target_fields()) + ".\n\n"
                "Add one via Browse → Fields, or set \"explanation_field\" in the add-on config."
            )
        return False
    body = re.sub(r"<p class='ce-label'>.*?</p>", "", html)
    if not replace and body.strip() and body.strip() in note[field]:
        if not quiet:
            tooltip("That's already saved on this card.")
        return False
    existing = (_strip_full_blocks(note[field]) if replace else note[field]).rstrip()
    while existing.endswith("<br>"):
        existing = existing[:-4].rstrip()
    sep = "<hr>" if strip_html(existing).strip() else ""
    marker = "" if replace else CE_EXTRA
    note[field] = existing + f'<div class="claude-explain">{marker}{sep}{body}</div>'
    op = update_note(parent=mw, note=note)
    if not quiet:
        label = what or ("Explanation" if replace else "Highlight")
        op = op.success(lambda _: tooltip(f"{label} saved to {field}"))
    op.run_in_background()
    return True


def _has_saved_explanation(card) -> bool:
    note = card.note()
    return any(
        CE_EXTRA not in blk for f in _target_fields() if f in note for blk in CE_BLOCK.findall(note[f])
    )


def save_to_field() -> None:
    r = mw.reviewer
    if not r.card:
        return
    cid = r.card.id
    if cid in _showing_gen and _gen.get(cid):
        if _gen_svg.get(cid):
            save_diagram(r.card, _gen_svg[cid])
        else:
            _save_html(r.card, _gen[cid], replace=False, what="Snippet")
        return
    sess = _sessions.get(cid)
    if not sess or not sess.get("html"):
        tooltip("Nothing to save yet — get an explanation first.")
        return
    _save_html(r.card, sess["html"])


def add_to_field() -> None:
    """Add what is on screen (explanation, follow-up answer, snippet or diagram) as an extra block,
    keeping whatever is already saved on the card."""
    r = mw.reviewer
    if not r.card:
        return
    cid = r.card.id
    if cid in _showing_gen and _gen.get(cid):
        if _gen_svg.get(cid):
            save_diagram(r.card, _gen_svg[cid])
        else:
            _save_html(r.card, _gen[cid], replace=False, what="Snippet")
        return
    sess = _sessions.get(cid)
    if not sess or not sess.get("html"):
        tooltip("Nothing to add yet — get an explanation first.")
        return
    _save_html(r.card, sess["html"], replace=False, what="Added")


# ---------- save just a highlighted part ----------

# Runs in the reviewer page: the HTML of whatever is selected inside the Claude box ('' if none).
SEL_JS = """(function(){var s=window.getSelection();if(!s||s.isCollapsed||!s.rangeCount){return '';}var o=document.getElementById('ce-out');var r=s.getRangeAt(0);if(!o||!o.contains(r.commonAncestorContainer)){return '';}var d=document.createElement('div');d.appendChild(r.cloneContents());return d.innerHTML;})()"""


def save_selection(html) -> None:
    r = mw.reviewer
    if not r.card:
        return
    html = _clean((html or "").strip())
    if not strip_html(html).strip():
        tooltip("Highlight some text in the Claude explanation first.")
        return
    _save_html(r.card, html, replace=False)


def save_selection_from_page() -> None:
    if mw.reviewer.card:
        mw.reviewer.web.evalWithCallback(SEL_JS, save_selection)


# ---------- auto-explain on Again ----------

def on_answer(reviewer, card, ease: int) -> None:
    c = cfg()
    if ease != 1 or not c.get("auto_explain_on_again", True) or not _key_set():
        return
    sess = _sessions.get(card.id)
    if card.id in _pending or (sess and sess.get("html")):
        return
    if c.get("auto_skip_if_saved", True) and _has_saved_explanation(card):
        return
    mode = c.get("auto_again_mode", "exam")
    content, notes = _card_context(card)
    content = content + [{"type": "text", "text": f"\n\nThe student just got this card wrong. Task: {MODES.get(mode, MODES['exam'])}"}]
    model = _model_for(mode)
    after = None
    if c.get("auto_save_on_again", False):
        cid = card.id
        after = lambda sess: _save_html(mw.col.get_card(cid), sess["html"], quiet=True)
    _request(card.id, [{"role": "user", "content": content}], _label(mode, model, notes, auto=True),
             model, show=False, after=after)


# ---------- lecture quiz ----------

QUIZ_SYSTEM = (
    "You write multiple-choice questions like a university biology exam, from the student's lecture notes.\n"
    "- Cover the WHOLE lecture in the notes, not only the marked card; mix recall, comparison and application.\n"
    "- Exactly 4 options, exactly one correct, and the notes must support it. Never contradict the notes.\n"
    "- Every wrong option must be plausible: from the same category as the right answer (other structures, "
    "classes, processes or terms from this lecture), similar length and wording, ideally a common mix-up. "
    "No joke options, no 'all/none of the above', nothing obviously wrong.\n"
    "- why: 1-2 sentences, why the answer is right and why the most tempting wrong option is wrong.\n"
    "Return ONLY a JSON array: [{\"q\": \"...\", \"options\": [\"...\", \"...\", \"...\", \"...\"], "
    "\"answer\": 0, \"why\": \"...\"}]"
)
_quiz: dict = {}


def quiz() -> None:
    r = mw.reviewer
    if not r.card or not _has_key():
        return
    card, cid, c = r.card, r.card.id, cfg()
    n = int(c.get("quiz_questions", 5))
    content, notes = _card_context(card)
    content = content + [{"type": "text", "text": f"\n\nWrite {n} questions."}]
    model = c.get("quiz_model") or _model_for("exam")
    _showing_gen.discard(cid)
    _set_output("<p class='ce-label'>QUIZ</p><p class='ce-wait'><i>Writing your quiz…</i></p>")

    def on_done(fut):
        try:
            raw = fut.result()
            m = re.search(r"\[.*\]", raw, re.S)
            items = []
            for it in json.loads(m.group(0) if m else raw):
                opts, ans = it.get("options") or [], it.get("answer")
                if it.get("q") and len(opts) == 4 and isinstance(ans, int) and 0 <= ans < 4:
                    order = list(range(4))
                    random.shuffle(order)
                    items.append({"q": it["q"], "options": [opts[i] for i in order],
                                  "answer": order.index(ans), "why": it.get("why", "")})
            if not items:
                raise ValueError("no usable questions")
        except Exception as e:  # noqa: BLE001
            if mw.reviewer.card and mw.reviewer.card.id == cid:
                _set_output(f"<p class='ce-err'>Quiz failed: {_esc(str(e))}</p>")
            return
        _quiz[cid] = {"items": items[:n], "i": 0, "score": 0, "notes": notes}
        if mw.reviewer.card and mw.reviewer.card.id == cid:
            _quiz_show(cid)

    mw.taskman.run_in_background(
        lambda: _call_claude([{"role": "user", "content": content}], model, system=QUIZ_SYSTEM,
                             max_tokens=int(c.get("quiz_max_tokens", 2000))), on_done)


def _quiz_show(cid: int) -> None:
    st = _quiz[cid]
    n, i = len(st["items"]), st["i"]
    if i >= n:
        _set_output(f"<p class='ce-label'>QUIZ · DONE</p><p class='ce-final'>{st['score']} / {n}</p>"
                    "<button class='ce-next' onclick=\"pycmd('ce:quiz')\">New quiz</button>")
        return
    it = st["items"][i]
    opts = "".join(
        f"<button class='ce-opt' data-ok='{1 if j == it['answer'] else 0}' onclick='ceQz(this)'>"
        f"{'ABCD'[j]}. {_esc(str(o))}</button>" for j, o in enumerate(it["options"]))
    _set_output(
        f"<p class='ce-label'>QUIZ · QUESTION {i + 1} OF {n} · SCORE {st['score']}</p>"
        f"<p class='ce-qq'>{_esc(str(it['q']))}</p>{opts}"
        f"<p id='ce-why' style='display:none'>{_esc(str(it['why']))}</p>"
        "<button id='ce-next' class='ce-next' style='display:none' "
        "onclick=\"pycmd('ce:quiznext:'+this.dataset.ok)\">Next →</button>")


def quiz_next(ok: str) -> None:
    r = mw.reviewer
    st = r.card and _quiz.get(r.card.id)
    if not st:
        return
    st["score"] += 1 if ok == "1" else 0
    st["i"] += 1
    _quiz_show(r.card.id)


# ---------- leech helper ----------

LEECH_SYSTEM = (
    "You rewrite a flashcard a student keeps failing (a leech) into smaller, clearer cards.\n"
    "Rules: each new card tests ONE fact; short front (a direct question), short back (a few words). "
    "Use the student's lecture notes as the source of truth: same terms, never contradict them, add nothing they "
    "don't support. Cover everything the original card tests, nothing more. Avoid yes/no questions.\n"
    "Return ONLY a JSON array, no prose: [{\"front\": \"...\", \"back\": \"...\"}, ...]"
)
_leech_dialogs = []


def _leech_threshold(card) -> int:
    try:
        conf = mw.col.decks.config_dict_for_deck_id(card.odid or card.did)
        return int(conf["lapse"]["leechFails"])
    except Exception:
        return 8


def _leech_event(card) -> str:
    """'' if this answer didn't make the card a leech, 'first' for its first leech, 'again' for later ones."""
    th = _leech_threshold(card)
    if not th or card.lapses < th:
        return ""
    step = max(1, -(-th // 2))
    if (card.lapses - th) % step:
        return ""
    return "first" if card.lapses == th else "again"


def on_leech_check(reviewer, card, ease: int) -> None:
    c = cfg()
    if ease != 1 or not c.get("leech_helper", True):
        return
    card = mw.col.get_card(card.id)
    ev = _leech_event(card)
    if ev == "again":
        from aqt.operations.scheduling import suspend_cards
        suspend_cards(parent=mw, card_ids=[card.id]).run_in_background()
        tooltip("Leech again — original card suspended.", period=4000)
    elif ev == "first" and _key_set():
        _leech_suggest(card)


def _leech_suggest(card) -> None:
    c = cfg()
    content, _ = _card_context(card)
    n = int(c.get("leech_max_cards", 4))
    content = content + [{"type": "text", "text":
        f"\n\nThe student has failed this card {card.lapses} times. Split it into 2-{n} simpler cards."}]
    model = c.get("leech_model") or _model_for("exam")
    tooltip("Leech — Claude is preparing simpler cards…", period=3000)

    def on_done(fut):
        try:
            raw = fut.result()
            m = re.search(r"\[.*\]", raw, re.S)
            items = json.loads(m.group(0) if m else raw)
            items = [i for i in items if isinstance(i, dict) and i.get("front") and i.get("back")][:n]
        except Exception as e:
            tooltip(f"Leech helper failed: {e}", period=5000)
            return
        if items:
            _leech_dialog(card, items)

    mw.taskman.run_in_background(
        lambda: _call_claude([{"role": "user", "content": content}], model, system=LEECH_SYSTEM,
                             max_tokens=int(c.get("leech_max_tokens", 700))), on_done)


def _leech_dialog(card, items: list) -> None:
    from aqt.qt import (QCheckBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                        QVBoxLayout, QWidget)
    c = cfg()
    did = card.odid or card.did
    orig = strip_html(CE_BLOCK.sub("", card.question())).strip()
    dlg = QDialog(mw)
    dlg.setWindowTitle("Claude Explain — leech helper")
    dlg.setMinimumWidth(560)
    lay = QVBoxLayout(dlg)
    head = QLabel(f"<b>This card keeps slipping</b> — failed {card.lapses} times.<br>"
                  f"<span style='color:gray'>Original: {orig[:160]}</span><br>"
                  "<span style='color:gray'>Adding cards suspends the original. Skip keeps it active (it's suspended if it becomes a leech again).</span>")
    head.setWordWrap(True)
    lay.addWidget(head)
    rows = []
    for it in items:
        w = QWidget(); h = QHBoxLayout(w); h.setContentsMargins(0, 4, 0, 4)
        cb = QCheckBox(); cb.setChecked(True)
        f = QLineEdit(str(it["front"])); b = QLineEdit(str(it["back"]))
        f.setPlaceholderText("Front"); b.setPlaceholderText("Back")
        h.addWidget(cb); h.addWidget(f, 3); h.addWidget(b, 2)
        lay.addWidget(w)
        rows.append((cb, f, b))
    btns = QHBoxLayout(); btns.addStretch(1)
    skip = QPushButton("Skip"); add = QPushButton("Add cards and suspend original")
    add.setDefault(True)
    btns.addWidget(skip); btns.addWidget(add)
    lay.addLayout(btns)

    def do_add():
        name = c.get("leech_note_type", "Basic")
        model = mw.col.models.by_name(name)
        if not model:
            showInfo(f"Note type '{name}' not found. Set leech_note_type in the add-on config.")
            return
        tag = c.get("leech_tag", "leech-split")
        added = 0
        for cb, f, b in rows:
            if not cb.isChecked() or not f.text().strip() or not b.text().strip():
                continue
            note = mw.col.new_note(model)
            note.fields[0] = f.text().strip()
            note.fields[1] = b.text().strip()
            note.tags = [tag]
            mw.col.add_note(note, did)
            added += 1
        if added:
            from aqt.operations.scheduling import suspend_cards
            suspend_cards(parent=mw, card_ids=[card.id]).run_in_background()
        tooltip(f"Added {added} card{'s' if added != 1 else ''} tagged {tag}"
                + (" — original card suspended." if added else "."), period=5000)
        dlg.accept()

    add.clicked.connect(do_add)
    skip.clicked.connect(dlg.reject)
    dlg.finished.connect(lambda _: _leech_dialogs.remove(dlg) if dlg in _leech_dialogs else None)
    _leech_dialogs.append(dlg)
    dlg.show()


BAR = """
<div id="ce-wrap">
  <div id="ce-bar">
    <span class="ce-seg">
      <button onclick="ceSel(this);pycmd('ce:explain:simple')">Simple</button>
      <button onclick="ceSel(this);pycmd('ce:explain:exam')">Exam</button>
      <button onclick="ceSel(this);pycmd('ce:explain:mcat')">MCAT</button>
      <button onclick="ceSel(this);pycmd('ce:explain:deep')">Deep</button>
      <button onclick="ceSel(this);pycmd('ce:ask:'+encodeURIComponent('/diagram'))" title="Draw a simple diagram of this card (type /gen diagram <hint> to steer it)">Diagram</button>
      <button onclick="ceSel(this);pycmd('ce:quiz')" title="Exam-style multiple-choice quiz on this whole lecture">Quiz</button>
    </span>
    <span class="ce-sp"></span>
    <button class="ce-ib" aria-label="Save to field" onclick="pycmd('ce:save')" title="Save to field: replace the saved explanation (extras are kept)"><svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 4h10l4 4v12H4V4z"/><path d="M8 4v5h7V4"/><rect x="8" y="14" width="8" height="6"/></svg></button>
    <button class="ce-ib" aria-label="Add to field" onclick="pycmd('ce:add')" title="Add to field: add what's shown as an extra block"><svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg></button>
    <button class="ce-ib" aria-label="Ask a follow-up" onclick="ceAsk()" title="Ask a follow-up (or type /gen mnemonic, /gen diagram)"><svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 5h16v11H9l-5 4z"/></svg></button>
    <button class="ce-ib" aria-label="Save highlight" onmousedown="event.preventDefault()" onclick="pycmd('ce:savesel:'+encodeURIComponent(__SELJS__))" title="Save highlight: highlight part of the explanation, then click"><svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 20h6"/><path d="M14 4l6 6-8 8-6-6z"/><path d="M6 12l-2 8"/></svg></button>
  </div>
  <script>function ceQz(b){var o=b.parentNode.querySelectorAll('.ce-opt');if(o[0].disabled)return;var ok=b.dataset.ok==='1';for(var i=0;i<o.length;i++){o[i].disabled=true;if(o[i].dataset.ok==='1')o[i].classList.add('ok');}if(!ok)b.classList.add('bad');else document.getElementById('ce-out').classList.add('ce-right');var w=document.getElementById('ce-why');w.innerHTML=(ok?'<b class="ce-yes">✓ Correct.</b> ':'<b class="ce-no">Not quite.</b> ')+w.innerHTML;w.style.display='block';var n=document.getElementById('ce-next');n.dataset.ok=ok?'1':'0';n.style.display='inline-block';}function ceAsk(){var f=document.getElementById('ce-ask');var show=f.style.display==='none';f.style.display=show?'block':'none';if(show)document.getElementById('ce-in').focus();}function ceSel(b){var p=b.parentNode.querySelectorAll('button');for(var i=0;i<p.length;i++)p[i].classList.remove('on');b.classList.add('on');}</script>
  <div id="ce-out" style="display:none"></div>
  <form id="ce-ask" style="display:__ASK__" onsubmit="var i=document.getElementById('ce-in');if(i.value){pycmd('ce:ask:'+encodeURIComponent(i.value));i.value='';}return false;">
    <input id="ce-in" placeholder="Ask a follow-up…" autocomplete="off"
      onkeydown="event.stopPropagation()">
  </form>
</div>
<style>
#ce-wrap{margin:24px auto 8px;max-width:720px;text-align:left;font-size:__FS__;font-family:system-ui,sans-serif}
#ce-bar{display:flex;flex-wrap:wrap;gap:4px;align-items:center;justify-content:center}
#ce-bar .ce-sp{flex:none;width:12px}
#ce-bar button{-webkit-appearance:none;appearance:none;box-shadow:none;margin:0;min-height:0;font-size:inherit;font-family:inherit;font-weight:400;cursor:pointer;color:inherit;border:0;background:transparent;line-height:1}
.ce-seg{display:inline-flex;background:rgba(128,128,128,.16);border-radius:8px;padding:2px}
.ce-seg button{padding:5px 11px;border-radius:6px;box-shadow:none}
.ce-seg button:hover{background:rgba(128,128,128,.18)}
.ce-seg button.on{background:rgba(255,255,255,.16);box-shadow:0 0 0 .5px rgba(128,128,128,.55)}
#ce-bar .ce-ib{display:inline-flex;align-items:center;padding:6px;border-radius:6px;opacity:.7}
#ce-bar .ce-ib:hover{background:rgba(128,128,128,.18);opacity:1}
#ce-out{margin-top:10px;padding:10px 14px;border-left:3px solid #d97757;background:rgba(128,128,128,.08);border-radius:4px;line-height:1.45}
#ce-out .ce-label{font-size:.75em;letter-spacing:.08em;opacity:.6;margin:0 0 4px}
#ce-out .ce-q{margin-top:12px;opacity:.85}
#ce-out .ce-err{color:#d33}
#ce-out svg{max-width:100%;height:auto;display:block;margin:8px 0}
#ce-out{transition:border-color .4s}
#ce-out.ce-streaming{-webkit-mask-image:linear-gradient(to bottom,#000 calc(100% - 2.6em),transparent);mask-image:linear-gradient(to bottom,#000 calc(100% - 2.6em),transparent)}
#ce-out.ce-right{border-left-color:#2ea043}
#ce-out .ce-qq{margin:0 0 8px;font-weight:500}
#ce-out .ce-opt,#ce-out .ce-next{-webkit-appearance:none;appearance:none;box-shadow:none;font:inherit;color:inherit;cursor:pointer;background:transparent;border:1px solid rgba(128,128,128,.35);border-radius:6px}
#ce-out .ce-opt{display:block;width:100%;text-align:left;margin:5px 0;padding:7px 10px;transition:background .3s,border-color .3s}
#ce-out .ce-opt:hover:not(:disabled){background:rgba(128,128,128,.12)}
#ce-out .ce-opt:disabled{cursor:default;color:inherit}
#ce-out .ce-opt.ok{background:rgba(46,160,67,.2);border-color:#2ea043;animation:ce-pop .4s ease}
#ce-out .ce-opt.bad{background:rgba(218,54,51,.12);border-color:#da3633}
#ce-out .ce-yes{color:#2ea043}
#ce-out .ce-no{color:#da3633}
#ce-out .ce-next{margin-top:8px;padding:5px 12px}
#ce-out .ce-final{font-size:1.6em;margin:4px 0}
@keyframes ce-pop{50%{transform:scale(1.015)}}
#ce-ask{margin-top:8px}
#ce-in{-webkit-appearance:none;appearance:none;font-size:inherit;width:100%;box-sizing:border-box;padding:5px 10px;border-radius:6px;border:1px solid rgba(128,128,128,.45);background:transparent;color:inherit}
</style>
"""


def on_card_will_show(text: str, card, kind: str) -> str:
    if kind != "reviewAnswer" or not cfg().get("show_bar", True):
        return text
    _showing_gen.discard(card.id)
    html = text + BAR.replace("__ASK__", "block" if cfg().get("show_followup_box") else "none").replace("__SELJS__", SEL_JS).replace("__FS__", "%spx" % (cfg().get("font_size") or 13))
    sess = _sessions.get(card.id)
    if sess and sess.get("html"):
        html += (
            "<script>(function(){var e=document.getElementById('ce-out');"
            f"e.innerHTML={json.dumps(sess['html'])};e.style.display='block';}})()</script>"
        )
    return html


def on_js_message(handled, message: str, context):
    if not isinstance(context, Reviewer) or not message.startswith("ce:"):
        return handled
    parts = message.split(":", 2)
    if parts[1] == "explain":
        explain(parts[2])
    elif parts[1] == "ask":
        ask(urllib.parse.unquote(parts[2]))
    elif parts[1] == "savesel":
        save_selection(urllib.parse.unquote(parts[2]))
    elif parts[1] == "quiz":
        quiz()
    elif parts[1] == "quiznext":
        quiz_next(parts[2] if len(parts) > 2 else "0")
    elif parts[1] == "add":
        add_to_field()
    elif parts[1] == "save":
        save_to_field()
    return (True, None)


def on_shortcuts(state: str, shortcuts: list) -> None:
    if state != "review":
        return
    c = cfg()
    shortcuts.append((c.get("shortcut", "x"), lambda: explain(c.get("default_mode", "exam"))))
    if c.get("save_shortcut"):
        shortcuts.append((c["save_shortcut"], save_to_field))
    if c.get("add_shortcut"):
        shortcuts.append((c["add_shortcut"], add_to_field))
    if c.get("selection_shortcut"):
        shortcuts.append((c["selection_shortcut"], save_selection_from_page))


gui_hooks.card_will_show.append(on_card_will_show)
gui_hooks.webview_did_receive_js_message.append(on_js_message)
gui_hooks.state_shortcuts_will_change.append(on_shortcuts)
gui_hooks.reviewer_did_answer_card.append(on_answer)
gui_hooks.reviewer_did_answer_card.append(on_leech_check)
