"""Claude Explain by Aalian Khan — ask Claude why a card's answer is right, right inside the Anki reviewer.

On the answer side of a card you get a small bar of buttons (Simple / Exam / MCAT / Deep),
a follow-up box, and a "Save to field" button that writes the explanation into the note
so it syncs to AnkiMobile/AnkiDroid.
"""

import base64
import json
import os
import re
import urllib.parse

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
    "simple": "Explain it simply, like to a smart first-year student. Use one everyday analogy. Max ~120 words.",
    "exam": "Explain it for a university biology exam: the key mechanism, why the answer is right, "
    "and the most common trap or confusion. Max ~200 words.",
    "mcat": "Explain it MCAT-style: the core concept, how it links to 1-2 related high-yield topics, "
    "then one short MCAT-style practice question with the answer hidden at the end in <i>italics</i>. Max ~250 words.",
    "deep": "Give a thorough explanation of the full mechanism step by step, including the why behind each step. Max ~400 words.",
}

SYSTEM = (
    "You are a tutor helping a university biology student understand an Anki flashcard. "
    "The student can see the answer already; your job is to explain WHY it is correct so it sticks. "
    "If the card itself looks wrong or misleading, say so briefly. "
    "Output ONLY an HTML fragment using <p>, <ul>, <ol>, <li>, <b>, <i>, <sub>, <sup>, <br>. "
    "No markdown, no code fences, no headings, no <script> or <style>."
)

DEFAULT_FIELDS = ["Explanation", "Supplement", "Back Extra", "Extra", "Extra Info"]
CE_BLOCK = re.compile(r'<div class="claude-explain">.*?</div>', re.S | re.I)

# card_id -> {"messages": [...], "html": str}
_sessions: dict = {}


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


def _card_context(card) -> list:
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
    return _card_images(note, int(c.get("max_images", 3))) + [{"type": "text", "text": text}]


# ---------- API ----------

def _model_for(mode: str) -> str:
    c = cfg()
    per_mode = c.get("mode_models", {"deep": "claude-opus-5-5"}) or {}
    return per_mode.get(mode) or c.get("model", "claude-sonnet-5-5")


def _call_claude(messages: list, model: str) -> str:
    c = cfg()
    key = (c.get("api_key") or "").strip() or os.environ.get("ANTHROPIC_API_KEY", "")
    r = requests.post(
        API_URL,
        headers={
            "x-api-key": key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        },
        json={
            "model": model,
            "max_tokens": int(c.get("max_tokens", 1200)),
            "system": SYSTEM,
            "messages": messages,
        },
        timeout=90,
    )
    if r.status_code != 200:
        try:
            msg = r.json().get("error", {}).get("message", r.text)
        except Exception:
            msg = r.text
        raise RuntimeError(f"Claude API error {r.status_code}: {msg}")
    out = "".join(b.get("text", "") for b in r.json().get("content", []) if b.get("type") == "text")
    return _clean(out)


def _clean(html: str) -> str:
    html = re.sub(r"^```(?:html)?|```$", "", html.strip(), flags=re.M).strip()
    html = re.sub(r"<\s*(script|style|iframe)[^>]*>.*?<\s*/\s*\1\s*>", "", html, flags=re.S | re.I)
    html = re.sub(r"</?div[^>]*>", "", html, flags=re.I)
    html = re.sub(r"\son\w+\s*=\s*(\"[^\"]*\"|'[^']*')", "", html, flags=re.I)
    return html


# ---------- reviewer UI ----------

def _set_output(html: str) -> None:
    js = (
        "(function(){var e=document.getElementById('ce-out');"
        f"if(e){{e.innerHTML={json.dumps(html)};e.style.display='block';}}}})()"
    )
    mw.reviewer.web.eval(js)


def _has_key() -> bool:
    if (cfg().get("api_key") or "").strip() or os.environ.get("ANTHROPIC_API_KEY"):
        return True
    showInfo(
        "Claude Explain needs an Anthropic API key.\n\n"
        "Get one at console.anthropic.com, then paste it into\n"
        "Tools → Add-ons → Claude Explain → Config → \"api_key\"."
    )
    return False


def _run(card, messages: list, prefix_html: str, model: str) -> None:
    cid = card.id
    _set_output(prefix_html + "<p class='ce-wait'><i>Asking Claude…</i></p>")

    def on_done(fut):
        try:
            reply = fut.result()
        except Exception as e:  # noqa: BLE001
            reply = None
            err = f"<p class='ce-err'>{e}</p>"
        sess = _sessions.setdefault(cid, {"messages": [], "html": ""})
        if reply is not None:
            sess["messages"] = messages + [{"role": "assistant", "content": reply}]
            sess["html"] = prefix_html + reply
            sess["model"] = model
        if mw.reviewer.card and mw.reviewer.card.id == cid:
            _set_output(sess["html"] if reply is not None else prefix_html + err)

    mw.taskman.run_in_background(lambda: _call_claude(messages, model), on_done)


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
    content = _card_context(r.card) + [{"type": "text", "text": f"\n\nTask: {instr}"}]
    model = _model_for(mode)
    short = model.replace("claude-", "").split("-")[0].title()
    label = f"<p class='ce-label'>{mode.upper()} · {short}</p>"
    _run(r.card, [{"role": "user", "content": content}], label, model)


def ask(question: str) -> None:
    r = mw.reviewer
    question = question.strip()
    if not r.card or not question or not _has_key():
        return
    sess = _sessions.get(r.card.id)
    if sess and sess["messages"]:
        messages = sess["messages"] + [{"role": "user", "content": question}]
        prefix = sess["html"]
        model = sess.get("model") or _model_for("")
    else:
        messages = [{"role": "user", "content": _card_context(r.card) + [{"type": "text", "text": question}]}]
        prefix = ""
        model = _model_for("")
    safe_q = question.replace("&", "&amp;").replace("<", "&lt;")
    _run(r.card, messages, prefix + f"<p class='ce-q'><b>You:</b> {safe_q}</p>", model)


def save_to_field() -> None:
    r = mw.reviewer
    if not r.card:
        return
    sess = _sessions.get(r.card.id)
    if not sess or not sess.get("html"):
        tooltip("Nothing to save yet — get an explanation first.")
        return
    note = r.card.note()
    field = next((f for f in _target_fields() if f in note), None)
    if not field:
        showInfo(
            "This note type has none of these fields: " + ", ".join(_target_fields()) + ".\n\n"
            "Add one via Browse → Fields, or set \"explanation_field\" in the add-on config."
        )
        return
    body = re.sub(r"<p class='ce-label'>.*?</p>", "", sess["html"])
    existing = CE_BLOCK.sub("", note[field]).rstrip()
    while existing.endswith("<br>"):
        existing = existing[:-4].rstrip()
    sep = "<hr>" if strip_html(existing).strip() else ""
    note[field] = existing + f'<div class="claude-explain">{sep}{body}</div>'
    update_note(parent=mw, note=note).success(lambda _: tooltip(f"Saved to {field}")).run_in_background()


BAR = """
<div id="ce-wrap">
  <div id="ce-bar">
    <span class="ce-title">Claude</span>
    <button onclick="pycmd('ce:explain:simple')">Simple</button>
    <button onclick="pycmd('ce:explain:exam')">Exam</button>
    <button onclick="pycmd('ce:explain:mcat')">MCAT</button>
    <button onclick="pycmd('ce:explain:deep')">Deep</button>
    <button onclick="pycmd('ce:save')" title="Add to the card's extra-info field (Supplement / Back Extra)">Save to field</button>
  </div>
  <div id="ce-out" style="display:none"></div>
  <form id="ce-ask" onsubmit="var i=document.getElementById('ce-in');if(i.value){pycmd('ce:ask:'+encodeURIComponent(i.value));i.value='';}return false;">
    <input id="ce-in" placeholder="Ask a follow-up… (Enter)" autocomplete="off"
      onkeydown="event.stopPropagation()">
  </form>
</div>
<style>
#ce-wrap{margin:24px auto 8px;max-width:720px;text-align:left;font-size:0.85em;font-family:system-ui,sans-serif}
#ce-bar{display:flex;flex-wrap:wrap;gap:6px;align-items:center}
#ce-bar .ce-title{font-weight:600;opacity:.7;margin-right:4px}
#ce-bar button{padding:3px 10px;border-radius:6px;border:1px solid rgba(128,128,128,.45);background:transparent;color:inherit;cursor:pointer}
#ce-bar button:hover{background:rgba(128,128,128,.15)}
#ce-out{margin-top:10px;padding:10px 14px;border-left:3px solid #d97757;background:rgba(128,128,128,.08);border-radius:4px;line-height:1.45}
#ce-out .ce-label{font-size:.75em;letter-spacing:.08em;opacity:.6;margin:0 0 4px}
#ce-out .ce-q{margin-top:12px;opacity:.85}
#ce-out .ce-err{color:#d33}
#ce-ask{margin-top:8px}
#ce-in{width:100%;box-sizing:border-box;padding:6px 10px;border-radius:6px;border:1px solid rgba(128,128,128,.45);background:transparent;color:inherit}
</style>
"""


def on_card_will_show(text: str, card, kind: str) -> str:
    if kind != "reviewAnswer" or not cfg().get("show_bar", True):
        return text
    html = text + BAR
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


gui_hooks.card_will_show.append(on_card_will_show)
gui_hooks.webview_did_receive_js_message.append(on_js_message)
gui_hooks.state_shortcuts_will_change.append(on_shortcuts)
