#!/usr/bin/env python3
# Copyright Advanced Micro Devices, Inc.
#
# SPDX-License-Identifier: MIT

"""
Playbook Translation Script

Automatically translates a playbook's prose into one or more target locales,
writing mirrored locale overlays under `auto-translations/<locale>/`.

Design goals (see auto-translations/README.md):
1. English under `playbooks/` stays the single canonical, executable source.
2. Only PROSE is translated. Fenced code blocks and HTML comments (which carry
   the special @os/@device/@require/@setup/@test/@github-only tags) are MASKED
   with sentinels before translation and restored verbatim afterward, so they
   can never be altered by the model. Inline code, links, and image paths are
   additionally protected via the system prompt + a structural validation gate.
3. Only `title` and `description` from playbook.json are translated, into
   `auto-translations/<locale>/<category>/<id>/playbook.json`.
4. Reproducible: pinned model + temperature 0 + a content-hash manifest so
   unchanged English is never re-translated (idempotent).
5. Fully automatic gate: after translation, the number of masked segments
   (code fences + HTML comments) must match the source, every sentinel must be
   restored, and the lines that hold only protected content keep their order.
   The Markdown skeleton must match too: the same number of headings, with
   levels, marker lines, and blank lines around headings and protected-only
   lines (such as </details>) repaired to match English. On mismatch the file
   is skipped, and once it has had all its retries the run exits non-zero so CI
   can auto-open a tracking issue - no manual validation step. (A file whose
   retries the --time-budget-minutes deadline cut short is left out of date for
   the next run instead, unless the run wrote nothing.)

Model access is via an OpenAI-compatible or Anthropic-style endpoint, configured
with env vars so the same script works against any compatible LLM API (from a
self-hosted runner or a local machine):

    LLM_PROVIDER   anthropic (Messages API) or openai (chat/completions)
    LLM_BASE_URL   base URL of the LLM API, e.g. https://<endpoint>/v1
    LLM_MODEL      the model name to use for translation
    LLM_JUDGE_MODEL  independent model that scores each translation (optional)
    LLM_EXTRA_HEADERS  JSON map of extra request headers (e.g. an auth header)
    LLM_MAX_CONCURRENCY  most calls to one model in flight at once (default 30),
                   lowered automatically while the endpoint answers 429/503/529

Usage:
    python translate_playbook.py --playbook comfyui-image-gen \
        --locales zh-CN,es-LA,fr-FR

    # validate masking without calling the model:
    python translate_playbook.py --playbook comfyui-image-gen \
        --locales fr-FR --dry-run
"""

import argparse
import hashlib
import http.client
import io
import json
import os
import re
import ssl
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

# Ensure UTF-8 output on Windows
if sys.platform == "win32":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8")

SCRIPT_DIR = Path(__file__).parent
REPO_ROOT = SCRIPT_DIR.parent.parent
PLAYBOOKS_ROOT = REPO_ROOT / "playbooks"
DEPENDENCIES_DIR = PLAYBOOKS_ROOT / "dependencies"
TRANSLATIONS_ROOT = REPO_ROOT / "auto-translations"
GLOSSARY_PATH = SCRIPT_DIR / "glossary.json"
DISCLAIMER_PATH = SCRIPT_DIR / "disclaimers.json"
CATEGORIES = ["core", "supplemental"]

# Files whose prose is translated (kept in the mirrored tree).
PROSE_FILES = ["README.md", "platform.md"]

# Human-readable language names for the prompt - the 29 Lenovo languages plus
# fr-CA, added for the Canada launch (Quebec Bill 96 locale alignment).
LOCALE_NAMES = {
    "zh-CN": "Simplified Chinese (zh-CN)",
    "zh-TW": "Traditional Chinese (zh-TW)",
    "cs-CZ": "Czech (cs-CZ)",
    "da-DK": "Danish (da-DK)",
    "de-DE": "German (de-DE)",
    "el-GR": "Greek (el-GR)",
    "es-LA": "Latin American Spanish (es-LA)",
    "fi-FI": "Finnish (fi-FI)",
    "fr-FR": "French (fr-FR)",
    # Spelled out so the model produces genuinely Canadian French rather than a
    # near-copy of fr-FR - these two are the closest pair in the locale set.
    "fr-CA": "Canadian French (fr-CA, Quebec/OQLF conventions)",
    "hu-HU": "Hungarian (hu-HU)",
    "it-IT": "Italian (it-IT)",
    "ja-JP": "Japanese (ja-JP)",
    "ko-KR": "Korean (ko-KR)",
    "nl-NL": "Dutch (nl-NL)",
    "nb-NO": "Norwegian Bokmal (nb-NO)",
    "pl-PL": "Polish (pl-PL)",
    "pt-BR": "Brazilian Portuguese (pt-BR)",
    "pt-PT": "European Portuguese (pt-PT)",
    "ru-RU": "Russian (ru-RU)",
    "sv-SE": "Swedish (sv-SE)",
    "th-TH": "Thai (th-TH)",
    "tr-TR": "Turkish (tr-TR)",
    "uk-UA": "Ukrainian (uk-UA)",
    "ar": "Arabic (ar)",
    "he": "Hebrew (he)",
    "ro-RO": "Romanian (ro-RO)",
    "sr-Latn": "Serbian in Latin script (sr-Latn)",
    "sk-SK": "Slovak (sk-SK)",
    "sl-SI": "Slovenian (sl-SI)",
}

# ---------------------------------------------------------------------------
# Masking: protect code fences and HTML comments (which hold the @-tags)
# ---------------------------------------------------------------------------
# Fenced code blocks: ``` or ~~~ ... closing fence. Multiline, non-greedy.
# Capture the trailing newline (not just look ahead) so a restored code block is
# always line-terminated. Otherwise, if the model attaches translated prose to the
# closing-fence line (common in ja/ko/fi/tr where the verb follows the code
# reference), the fence stops closing and re-masking merges it with the next block.
FENCE_RE = re.compile(r"(^|\n)(```|~~~).*?\n\2[ \t]*(?:\n|$)", re.DOTALL)
# GitHub-only notices, masked as a single span so the block passes through in
# English. The website strips these blocks outright, so GitHub is the only place
# they ever render and there is nothing to gain from translating them - while a
# model rewrite risks corrupting the very markers the website's strip keys on.
# Must run before HTML_COMMENT_RE, which would otherwise protect only the two
# marker comments and leave the prose between them translatable.
GITHUB_ONLY_RE = re.compile(r"<!-- @github-only -->.*?<!-- @github-only:end -->", re.DOTALL)
# Same block, but anchored to the start of the marker's line so that repairing an
# existing translation also removes any stray prefix a model prepended to it.
GITHUB_ONLY_LINE_RE = re.compile(
    r"^[^\n]*?<!-- @github-only -->.*?<!-- @github-only:end -->",
    re.DOTALL | re.MULTILINE,
)
# HTML comments (covers copyright header + every @tag such as <!-- @os:windows -->)
HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
# Individual raw HTML tags (opening, closing, or self-closing). Masking each tag
# on its own - rather than a whole <p>...</p> block - keeps prose between tags
# translatable and is robust to malformed/unclosed tags in the source.
HTML_TAG_RE = re.compile(
    r"</?(?:p|div|table|thead|tbody|tr|td|th|img|br|hr|h[1-6]|a|span|sup|sub|details|summary)\b[^>]*/?>",
    re.IGNORECASE,
)
# Leading license/copyright HTML comment - stripped before translation and
# re-attached verbatim, so the model can never drop or alter it.
LICENSE_HEADER_RE = re.compile(r"^\ufeff?\s*<!--.*?SPDX-License-Identifier.*?-->\s*", re.DOTALL)
# Runs of non-BMP characters (emoji, U+10000 and above). These are literal UI
# glyphs rather than translatable prose, so masking them costs nothing and
# guarantees they survive byte-for-byte. It is also required: the LLM gateway
# returns HTTP 500 whenever the model's *response* contains a non-BMP character
# (a request carrying one is fine), which otherwise makes any playbook with an
# emoji impossible to translate.
NON_BMP_RE = re.compile(r"[^\u0000-\uffff]+")

SENTINEL = "\u2402L10N{}\u2403"  # unlikely to appear in prose or be altered
SENTINEL_FIND = re.compile(r"\u2402L10N(\d+)\u2403")

# Machine-translation disclaimer, injected at the top of each translated prose
# file (outside @github-only so it renders on GitHub and the website). Wrapped in
# a marker so it can be inserted/refreshed idempotently.
DISCLAIMER_MARKER = "auto-translated-disclaimer"
DISCLAIMER_BLOCK_RE = re.compile(
    r"[ \t]*<!-- " + re.escape(DISCLAIMER_MARKER) + r"\b.*?"
    r"<!-- " + re.escape(DISCLAIMER_MARKER) + r":end -->[ \t]*\n?",
    re.DOTALL,
)


def mask_protected(text):
    """Replace protected spans with sentinels. Returns (masked, mapping)."""
    mapping = []

    def _sub(m):
        idx = len(mapping)
        mapping.append(m.group(0))
        return SENTINEL.format(idx)

    # Order matters: whole github-only blocks, then comments (may contain '<'),
    # then fences, then HTML tags. Emoji last, so ones already inside a masked
    # span are not masked twice.
    masked = GITHUB_ONLY_RE.sub(_sub, text)
    masked = HTML_COMMENT_RE.sub(_sub, masked)
    masked = FENCE_RE.sub(_sub, masked)
    masked = HTML_TAG_RE.sub(_sub, masked)
    masked = NON_BMP_RE.sub(_sub, masked)
    return masked, mapping


def unmask(text, mapping):
    def _restore(m):
        return mapping[int(m.group(1))]
    # Restore iteratively: a masked span can itself contain sentinels (e.g. a
    # fenced ```markdown example that embeds HTML comments or nested fences), and
    # a single pass would leave those inner sentinels unrestored.
    for _ in range(len(mapping) + 1):
        new_text = SENTINEL_FIND.sub(_restore, text)
        if new_text == text:
            break
        text = new_text
    return text


def count_protected(text):
    masked, mapping = mask_protected(text)
    return len(mapping)


# ---------------------------------------------------------------------------
# Model client (OpenAI-compatible /chat/completions)
# ---------------------------------------------------------------------------
# Per-locale preferred renderings, populated by load_glossary(). Keyed by locale
# so build_system_prompt() can look them up without threading another argument
# through every translate/produce/process call.
_PREFERRED_TERMS = {}

# Per-locale style/register conventions, populated by load_glossary() alongside
# _PREFERRED_TERMS and looked up the same way.
_STYLE_RULES = {}


def load_glossary():
    data = json.loads(GLOSSARY_PATH.read_text(encoding="utf-8"))
    _PREFERRED_TERMS.clear()
    _PREFERRED_TERMS.update(data.get("preferred_terms", {}))
    _STYLE_RULES.clear()
    _STYLE_RULES.update(data.get("style_rules", {}))
    return data.get("do_not_translate", []), str(data.get("prompt_version", "1"))


_DISCLAIMERS = None


def load_disclaimers():
    global _DISCLAIMERS
    if _DISCLAIMERS is None:
        _DISCLAIMERS = json.loads(DISCLAIMER_PATH.read_text(encoding="utf-8"))
    return _DISCLAIMERS


def disclaimer_block(locale):
    """The localized machine-translation admonition, wrapped in the idempotency
    marker. Body falls back to English when a locale has no curated string."""
    data = load_disclaimers()
    version = str(data.get("version", "1"))
    text = (data.get("locales", {}).get(locale) or data.get("en", "")).strip()
    quoted = "\n".join((f"> {line}" if line else ">") for line in text.split("\n"))
    return (
        f"<!-- {DISCLAIMER_MARKER} v{version} -->\n"
        f"> [!WARNING]\n"
        f"{quoted}\n"
        f"<!-- {DISCLAIMER_MARKER}:end -->"
    )


def ensure_disclaimer(text, locale):
    """Insert (or refresh) the disclaimer block right after the license header,
    before any content. Idempotent: an existing block is removed first, so this is
    safe to run repeatedly and to re-run after bumping the disclaimer version."""
    text = DISCLAIMER_BLOCK_RE.sub("", text)
    block = disclaimer_block(locale)
    m = LICENSE_HEADER_RE.match(text)
    if m:
        # Normalize whitespace around the insertion point so re-running is a no-op.
        header = text[:m.end()].rstrip()
        rest = text[m.end():].lstrip("\n")
        return f"{header}\n\n{block}\n\n{rest}"
    return f"{block}\n\n{text.lstrip(chr(10))}"


def build_system_prompt(locale, glossary_terms):
    lang = LOCALE_NAMES.get(locale, locale)
    terms = ", ".join(glossary_terms)
    return (
        f"You are a professional technical translator localizing AMD developer "
        f"documentation into {lang}.\n"
        "Translate ONLY natural-language prose. Follow these rules exactly:\n"
        "1. Preserve the Markdown structure: headings (#), lists, tables, blockquotes, "
        "emphasis, and line breaks must stay in the same positions.\n"
        "2. NEVER translate or modify: code (fenced or inline `like this`), URLs, file "
        "paths, image paths, HTML, YAML/JSON keys, command names, flags, or environment "
        "variables.\n"
        "3. Any token of the form \u2402L10N<number>\u2403 is a placeholder for protected "
        "content. Copy every such placeholder verbatim and keep it in its original "
        "position. Do not add, remove, reorder, or renumber placeholders.\n"
        "4. Keep the following terms untranslated (verbatim): "
        f"{terms}.\n"
        "5. Translate Markdown link TEXT and image ALT text, but keep the target "
        "(the part in parentheses) unchanged.\n"
        "6. Do not add explanations, notes, or extra content. Return only the translated "
        "document."
        + _preferred_terms_rule(locale)
        + _style_rules_rule(locale)
    )


def _style_rules_rule(locale):
    """Rule 8: locale-specific style/register the regional team has settled on.

    Distinct from preferred_terms, which maps an English term to a fixed
    rendering. These are whole-document conventions - zh-CN addresses the reader
    as 你, not 您 - that no term mapping can express."""
    rules = _STYLE_RULES.get(locale)
    if not rules:
        return ""
    joined = " ".join(rules)
    return f"\n8. Follow these conventions for this locale: {joined}"


def _preferred_terms_rule(locale):
    """Rule 7: locale-specific renderings that reviewers have already corrected.

    Without this the model keeps re-introducing terms the regional team has
    rejected (zh-CN 'agent' -> 代理 rather than 智能体), so every new playbook
    needs the same manual fix again."""
    prefs = _PREFERRED_TERMS.get(locale)
    if not prefs:
        return ""
    pairs = "; ".join(f'"{en}" -> {tgt}' for en, tgt in prefs.items())
    return (
        "\n7. Use these established renderings for the following terms, in preference "
        f"to any other translation: {pairs}."
    )


def _http_post_json(url, payload, headers):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=300) as resp:
        return json.load(resp)


def _call_openai(system_prompt, user_text, cfg, temperature):
    url = cfg["base_url"].rstrip("/") + "/chat/completions"
    payload = {
        "model": cfg["model"],
        "temperature": temperature,
        # Without an explicit cap the endpoint picks its own output limit, which
        # can cut a long playbook short; the anthropic path sends the same value.
        "max_tokens": cfg["max_tokens"],
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_text},
        ],
    }
    headers = {"Content-Type": "application/json", **cfg["extra_headers"]}
    body = _http_post_json(url, payload, headers)
    choice = body["choices"][0]
    if choice.get("finish_reason") == "length":
        raise TruncatedOutputError(
            f"{cfg['model']} reply was cut off at max_tokens={cfg['max_tokens']}")
    content = choice["message"]["content"]
    if content is None:
        # A content filter or a refusal answers with no text at all. The same
        # request would get the same answer, so this is not retried either.
        raise ValueError(
            f"{cfg['model']} returned no text (finish_reason {choice.get('finish_reason')!r})")
    return content


def _call_anthropic(system_prompt, user_text, cfg, temperature):
    url = cfg["base_url"].rstrip("/") + "/v1/messages"
    payload = {
        "model": cfg["model"],
        "temperature": temperature,
        "max_tokens": cfg["max_tokens"],
        "system": system_prompt,
        "messages": [{"role": "user", "content": user_text}],
    }
    headers = {
        "content-type": "application/json",
        "anthropic-version": "2023-06-01",
        **cfg["extra_headers"],
    }
    body = _http_post_json(url, payload, headers)
    if body.get("stop_reason") == "max_tokens":
        raise TruncatedOutputError(
            f"{cfg['model']} reply was cut off at max_tokens={cfg['max_tokens']}")
    # Concatenate text blocks from the Anthropic response.
    return "".join(b.get("text", "") for b in body.get("content", []) if b.get("type") == "text")


# ---------------------------------------------------------------------------
# Concurrency limiter: never send the endpoint more parallel calls than it takes
# ---------------------------------------------------------------------------
# A run over many locales queues hundreds of (playbook x locale) tasks: all 30
# locales x every playbook is about 900. Every model call goes through a limiter
# per model, so at most LLM_MAX_CONCURRENCY calls to that model are in flight and
# the rest wait their turn. The cap adapts to the endpoint: it halves when the
# endpoint answers 429/503/529 and creeps back up after a run of successful calls.
DEFAULT_MAX_CONCURRENCY = 30


class AdaptiveLimiter:
    """Caps the calls to one model that are in flight at once (AIMD, as in TCP).

    Halves the cap when the endpoint answers 429, 503 or 529, at most once per
    `cooldown` seconds, because every call already in flight runs into the same
    limit and one burst should cost one cut. Raises the cap by one after `limit`
    calls in a row succeed, up to `max_limit`."""

    def __init__(self, max_limit, name="", cooldown=30.0):
        self.max_limit = max(1, int(max_limit))
        self.limit = self.max_limit
        self.name = name
        self.cooldown = cooldown
        self._in_flight = 0
        self._streak = 0
        self._last_cut = None
        self._cond = threading.Condition()

    def acquire(self):
        with self._cond:
            while self._in_flight >= self.limit:
                self._cond.wait()
            self._in_flight += 1

    def release(self):
        with self._cond:
            self._in_flight -= 1
            self._cond.notify()

    def record_success(self):
        with self._cond:
            self._streak += 1
            if self.limit < self.max_limit and self._streak >= self.limit:
                self.limit += 1
                self._streak = 0
                self._cond.notify()

    def record_rate_limit(self):
        """Lower the cap after a 429/503/529. Returns the new cap, or None if this
        call did not change it (already 1, or a cut happened within `cooldown`)."""
        with self._cond:
            self._streak = 0
            now = time.monotonic()
            if self.limit == 1 or (self._last_cut is not None and now - self._last_cut < self.cooldown):
                return None
            self._last_cut = now
            self.limit = max(1, self.limit // 2)
            return self.limit


_LIMITERS = {}
_LIMITERS_LOCK = threading.Lock()


def _limiter_for(cfg):
    """The limiter shared by every call to this endpoint + model. The judge model
    gets its own, since it is usually limited separately."""
    key = (cfg.get("base_url", ""), cfg["model"])
    with _LIMITERS_LOCK:
        limiter = _LIMITERS.get(key)
        if limiter is None:
            limiter = _LIMITERS[key] = AdaptiveLimiter(
                cfg.get("max_concurrency", DEFAULT_MAX_CONCURRENCY), name=cfg["model"])
        return limiter


class TruncatedOutputError(ValueError):
    """The model stopped because it reached max_tokens, so its reply is cut short.

    Sending the same request again cannot help, so call_model does not retry it.
    It is a ValueError so that _translate_chunk falls back to translating the
    chunk in smaller pieces, as it does for a placeholder mismatch."""


class RejectedRequestError(RuntimeError):
    """The endpoint rejected the request with a 4xx that no retry can fix (a bad
    parameter, auth, an unknown model). A RuntimeError, so a caller that catches
    the error after the last retry catches this one too; judge_translation also
    skips its second attempt for it."""


# How every RejectedRequestError message starts. judge_translation returns the
# message in its issues, and produce_markdown looks for it there.
REJECTED_MESSAGE = "Model call rejected"


# 4xx answers that a later attempt can succeed on. Any other 4xx (400 for a bad
# parameter, 401/403 auth, 404 unknown model, 413 too large) fails the same way
# every time, so the call fails at once instead of backing off for two minutes.
_RETRYABLE_4XX = {408, 409, 425, 429}
# Answers that mean "too much at once": 429 rate limited, 503 unavailable, 529
# overloaded (the Anthropic API). They lower the concurrency cap (AdaptiveLimiter)
# and get the longer backoff.
_SLOW_DOWN = {429, 503, 529}


def _http_error_detail(e, limit=300):
    """The start of an HTTP error's response body, for the log."""
    try:
        return e.read(limit).decode("utf-8", "replace").strip()
    except Exception:  # the body is optional; reading it must never hide the error
        return ""


def call_model(system_prompt, user_text, cfg, temperature=0, max_retries=6):
    fn = _call_anthropic if cfg["provider"] == "anthropic" else _call_openai
    limiter = _limiter_for(cfg)
    last_err = None
    for attempt in range(max_retries):
        is_rate = False
        retry_after = 0
        limiter.acquire()
        try:
            result = fn(system_prompt, user_text, cfg, temperature)
            limiter.record_success()
            return result
        except urllib.error.HTTPError as e:
            rejected = 400 <= e.code < 500 and e.code not in _RETRYABLE_4XX
            detail = _http_error_detail(e) if rejected else ""
            e.close()  # it holds the connection open until garbage collected
            if rejected:
                raise RejectedRequestError(
                    f"{REJECTED_MESSAGE} with HTTP {e.code} ({cfg['model']}): "
                    f"{detail or e.reason}") from e
            last_err = e
            # Rate limiting / overload: back off harder and honor Retry-After when
            # the server provides it.
            is_rate = e.code in _SLOW_DOWN
            if is_rate:
                try:
                    retry_after = int(e.headers.get("Retry-After", "0"))
                except (ValueError, TypeError, AttributeError):
                    retry_after = 0
        # Also retried: a reply that breaks off mid-body (http.client.IncompleteRead,
        # or ssl.SSLError when the TLS stream ends early) or has a garbled status
        # line, and a 200 whose body is not JSON (a proxy page).
        except (urllib.error.URLError, ConnectionError, TimeoutError, KeyError, IndexError,
                http.client.HTTPException, ssl.SSLError, json.JSONDecodeError) as e:
            last_err = e
        finally:
            limiter.release()
        if is_rate:
            new_limit = limiter.record_rate_limit()
            if new_limit is not None:
                print(f"  [limit] {cfg['model']}: the endpoint is rate limiting; at most "
                      f"{new_limit} call(s) in flight from now on", flush=True)
        base = 5 if is_rate else 2
        wait = max(retry_after, min(90, base * (2 ** attempt)))
        tag = "rate-limited" if is_rate else "failed"
        print(f"  [warn] model call {tag} (attempt {attempt + 1}): {last_err}; retrying in {wait}s", flush=True)
        time.sleep(wait)
    raise RuntimeError(f"Model call failed after {max_retries} attempts: {last_err}")


# ---------------------------------------------------------------------------
# Translation of a single markdown document
# ---------------------------------------------------------------------------

# Large docs are translated section-by-section. A single giant request makes the
# model elide long runs of adjacent placeholder tokens (dense @-tag / code-fence
# clusters), dropping them and failing the structural gate. Splitting at headings
# keeps each request small so nothing gets dropped, and a failed section is
# isolated. Docs at/under this masked size stay single-shot (unchanged behavior).
MAX_CHUNK_CHARS = 6000
HEADING_RE = re.compile(r"^#{2,6} ", re.MULTILINE)


def _pack_sections(masked):
    """Split masked text at markdown headings (h2-h6) and pack the sections into
    chunks of at most MAX_CHUNK_CHARS. '\\n'.join(result) == masked exactly, so
    reassembly is lossless."""
    lines = masked.split("\n")
    sections = []
    cur = []
    for line in lines:
        if HEADING_RE.match(line) and cur:
            sections.append("\n".join(cur))
            cur = [line]
        else:
            cur.append(line)
    if cur:
        sections.append("\n".join(cur))

    chunks = []
    buf = ""
    for sec in sections:
        if buf and len(buf) + 1 + len(sec) > MAX_CHUNK_CHARS:
            chunks.append(buf)
            buf = sec
        else:
            buf = sec if not buf else buf + "\n" + sec
    if buf:
        chunks.append(buf)
    return chunks


# A line made up solely of placeholder tokens (+ whitespace) is a whole-line
# structural marker - a masked @os/@device/@require/@github-only comment, a fenced
# code block, etc. These carry no translatable prose, and some models drop such
# bare-token lines when translating the surrounding text. They are passed through
# verbatim in the segmented fallback so they can never be dropped.
_SENTINEL_ONLY_LINE = re.compile(r"^\s*(?:\u2402L10N\d+\u2403\s*)+$")


# ---------------------------------------------------------------------------
# Markdown structure: make the translation's skeleton match the English one
# ---------------------------------------------------------------------------
# The placeholder gate proves every protected span came back, but not that the
# Markdown around them did. Models also:
#   - drop blank lines, above all the one at the end of a reply. A long file is
#     sent in chunks that end just before a heading, so the blank line above
#     that heading went missing where the chunks were joined. After an HTML
#     block line such as </details>, GitHub then keeps the heading inside the
#     HTML block and prints it as text (zh-CN microduck-rl, fixed by hand in
#     #1262 and broken again by the re-translation in #1432);
#   - put Markdown in front of such a line: a stray '# ' before the
#     @github-only marker becomes an empty heading on the website;
#   - change a heading's level (an H3 comes back as an H2), or drop a heading.
# Every reply gets back the leading and trailing newlines of the text it
# translates (_with_edge_newlines_of). Placeholders tie each protected line to its
# English counterpart and headings pair up by position, so the rest is repaired
# here without asking the model again. A lost or added heading cannot be
# repaired, so it fails the gate and the text is re-translated.
#
# FENCE_RE takes the newline before and after a fenced code block into its
# placeholder, so in masked text a fence shares a line with the text around it,
# and a heading right after a fence does not start a line. The checks and repairs
# therefore look at a view with every fence on a line of its own (repair_and_check).
ATX_HEADING_RE = re.compile(r"^(#{1,6})(?=[ \t])")
# Anything a reader would call words. A line that holds a placeholder plus only
# punctuation or whitespace (no letters or digits) is a marker line a model
# decorated, not prose that belongs next to the marker.
_WORD_CHAR = re.compile(r"[^\W_]")
# A thematic break (---, ***, ___) or a setext heading's underline (===, ---).
_BREAK_OR_UNDERLINE = re.compile(r" {0,3}(?:([-*_])(?:[ \t]*\1){2,}|=+|-+)[ \t]*")


def heading_levels(masked):
    """Levels of the ATX headings in masked text, in order. Code blocks and HTML
    are placeholders by now, so a '#' inside them is never counted."""
    return [len(m.group(1)) for m in map(ATX_HEADING_RE.match, masked.split("\n")) if m]


def heading_mismatch(src_masked, out_masked):
    """A message when the translation has a different number of headings than the
    English it came from, else None."""
    want, got = len(heading_levels(src_masked)), len(heading_levels(out_masked))
    if want != got:
        return f"heading count changed: expected {want}, got {got}"
    return None


def _marker_order(view):
    """The placeholders on lines that hold nothing else, in order."""
    return [i for line in view.split("\n") if _SENTINEL_ONLY_LINE.match(line)
            for i in SENTINEL_FIND.findall(line)]


def order_mismatch(src_view, out_view):
    """A message when the lines that hold only protected content (@os/@device
    markers, code blocks, </details>) are in a different order than in English,
    else None. A swapped pair of @os markers would put the Windows steps under
    Linux. Placeholders inside a sentence may move with the word order, so only
    those on lines of their own in both texts are compared."""
    src, out = _marker_order(src_view), _marker_order(out_view)
    both = set(src) & set(out)
    if [i for i in src if i in both] != [i for i in out if i in both]:
        return "protected lines out of order"
    return None


def _restore_marker_lines(src_masked, out_masked):
    """A line that holds only placeholders in English must hold only them in the
    translation: drop the Markdown punctuation a model wrapped around them. One
    exception: a thematic break or setext underline that English has on the line
    right above or below. A model can run it into the placeholder ("<code
    block>---"), and it goes back on a line of its own. Returns (lines, number of
    lines restored)."""
    src_lines = src_masked.split("\n")
    marker_lines, breaks = {}, {}
    for i, line in enumerate(src_lines):
        if _SENTINEL_ONLY_LINE.match(line):
            key = tuple(SENTINEL_FIND.findall(line))
            marker_lines[key] = line
            breaks[key] = {d: src_lines[i + d].strip() for d in (-1, 1)
                           if 0 <= i + d < len(src_lines)
                           and _BREAK_OR_UNDERLINE.fullmatch(src_lines[i + d])}
    lines, restored = [], 0
    for line in out_masked.split("\n"):
        ids = tuple(SENTINEL_FIND.findall(line))
        if (ids in marker_lines and not _SENTINEL_ONLY_LINE.match(line)
                and not _WORD_CHAR.search(SENTINEL_FIND.sub("", line))):
            around = SENTINEL_FIND.split(line)[::2]  # the text between the placeholders
            before, after = around[0].strip(), around[-1].strip()
            if before and before == breaks[ids].get(-1):
                lines.append(before)
            lines.append(marker_lines[ids])
            if after and after == breaks[ids].get(1):
                lines.append(after)
            restored += 1
        else:
            lines.append(line)
    return lines, restored


def repair_masked_structure(src_masked, out_masked):
    """Repair a masked translation against the masked English it came from.

    Returns (repaired, stats); stats counts each kind of repair. Running it again
    on its own output changes nothing."""
    stats = {"marker_lines": 0, "heading_levels": 0, "blank_lines": 0}
    src_lines = src_masked.split("\n")

    # 1. Lines that hold only placeholders (see _restore_marker_lines).
    out_lines, stats["marker_lines"] = _restore_marker_lines(src_masked, out_masked)

    # 2. With as many headings as English, each heading takes the English level.
    #    (A different number is a lost or invented heading: see heading_mismatch.)
    src_levels = heading_levels(src_masked)
    heading_rows = [i for i, line in enumerate(out_lines) if ATX_HEADING_RE.match(line)]
    if len(heading_rows) == len(src_levels):
        for i, level in zip(heading_rows, src_levels):
            hashes = ATX_HEADING_RE.match(out_lines[i]).group(1)
            if len(hashes) != level:
                out_lines[i] = "#" * level + out_lines[i][len(hashes):]
                stats["heading_levels"] += 1

    # 3. Where English has a blank line before or after a placeholder-only line or
    #    a heading, the translation gets one too. Placeholder-only lines pair up
    #    by their placeholders, headings by position (only when the counts match).
    def blank_around(lines, i):
        return (i > 0 and not lines[i - 1].strip(),
                i + 1 < len(lines) and not lines[i + 1].strip())

    want = {}
    for i, line in enumerate(src_lines):
        if _SENTINEL_ONLY_LINE.match(line):
            want[tuple(SENTINEL_FIND.findall(line))] = blank_around(src_lines, i)
    src_heads = [i for i, line in enumerate(src_lines) if ATX_HEADING_RE.match(line)]
    out_heads = {}
    if len(src_heads) == len(heading_rows):
        for n, (i, j) in enumerate(zip(src_heads, heading_rows)):
            want[("heading", n)] = blank_around(src_lines, i)
            out_heads[j] = ("heading", n)
    result = []
    for j, line in enumerate(out_lines):
        if _SENTINEL_ONLY_LINE.match(line):
            key = tuple(SENTINEL_FIND.findall(line))
        else:
            key = out_heads.get(j)
        before, after = want.get(key, (False, False))
        if before and result and result[-1].strip():
            result.append("")
            stats["blank_lines"] += 1
        result.append(line)
        if after and j + 1 < len(out_lines) and out_lines[j + 1].strip():
            result.append("")
            stats["blank_lines"] += 1
    return "\n".join(result), stats


def fence_edges(mapping):
    """{placeholder id: (starts with a newline, ends with one)} for the placeholders
    of fenced code blocks, from mask_protected's mapping. Only fences take in the
    newlines around them; every other protected span starts and ends on its line."""
    return {
        i: (span.startswith("\n"), span.endswith("\n"))
        for i, span in enumerate(mapping)
        if span.lstrip("\n").startswith(("```", "~~~"))
    }


def _unglue(masked, fences):
    """Masked text with each fence placeholder on a line of its own: add back, as a
    line break, every newline the placeholder took in. _reglue undoes it."""
    def sub(m):
        lead, trail = fences.get(int(m.group(1)), (False, False))
        return ("\n" if lead else "") + m.group(0) + ("\n" if trail else "")
    return SENTINEL_FIND.sub(sub, masked) if fences else masked


def _reglue(view, fences):
    """Undo _unglue. The repairs only add lines, so the newline _unglue put next to
    a fence placeholder is still right next to it."""
    for i, (lead, trail) in fences.items():
        token = SENTINEL.format(i)
        if lead:
            view = view.replace("\n" + token, token, 1)
        if trail:
            view = view.replace(token + "\n", token, 1)
    return view


def repair_and_check(src_masked, out_masked, fences=None):
    """repair_masked_structure, heading_mismatch and order_mismatch on the real line
    structure, with `fences` (from fence_edges) saying which placeholders are code
    blocks. Returns (repaired masked text, stats, mismatch message or None)."""
    fences = fences or {}
    # In the fence view, Markdown a model put in front of a code block's placeholder
    # ("- <fence>") lands on a line of its own, out of reach of the marker-line
    # repair, so that repair runs on the real lines first.
    out_lines, glued = _restore_marker_lines(src_masked, out_masked)
    src_view = _unglue(src_masked, fences)
    fixed, stats = repair_masked_structure(src_view, _unglue("\n".join(out_lines), fences))
    stats["marker_lines"] += glued
    mismatch = heading_mismatch(src_view, fixed) or order_mismatch(src_view, fixed)
    return _reglue(fixed, fences), stats, mismatch


def _has_words(masked):
    """Whether masked text holds anything to translate (letters outside placeholders)."""
    return bool(re.search(r"[^\W\d_]", SENTINEL_FIND.sub("", masked)))


def _with_edge_newlines_of(src, out):
    """`out` with the leading and trailing newlines of `src`. Models trim them, and
    a chunk's trailing newlines are the blank line above the next chunk's heading."""
    lead = len(src) - len(src.lstrip("\n"))
    trail = len(src) - len(src.rstrip("\n"))
    return "\n" * lead + out.strip("\n") + "\n" * trail


def _translate_text_block(text, base_prompt, cfg, quality_retry, fences=None):
    """Translate one masked text, preserving its placeholder subset and its
    headings exactly. Raises ValueError if they can't be reproduced, and
    TruncatedOutputError (a ValueError) if the reply is cut off. `fences` comes
    from fence_edges."""
    expected = sorted(int(x) for x in SENTINEL_FIND.findall(text))
    # Nothing translatable (only placeholders/whitespace/punctuation): return as is.
    if not _has_words(text):
        return text

    problem = detail = None
    for i in range(2):
        system_prompt = base_prompt
        temperature = 0.4 if quality_retry else 0
        if problem == "placeholders":
            system_prompt = base_prompt + (
                "\nCRITICAL: The previous attempt lost or duplicated some "
                "\u2402L10N<number>\u2403 placeholder tokens. Reproduce EVERY placeholder "
                "exactly once, in the same order, byte-for-byte. Do not omit any."
            )
        elif problem == "headings":
            system_prompt = base_prompt + (
                "\nCRITICAL: The previous attempt lost or added a Markdown heading. Keep "
                "every heading line (#, ##, ###, ...) as a heading, and do not turn any "
                "other line into one."
            )
        elif problem == "order":
            system_prompt = base_prompt + (
                "\nCRITICAL: The previous attempt moved lines that hold only "
                "\u2402L10N<number>\u2403 placeholder tokens. Keep every such line where "
                "it is in the input, in the same order."
            )
        if i > 0:
            temperature = 0.6 if quality_retry else 0.3
        candidate = _with_edge_newlines_of(
            text, call_model(system_prompt, text, cfg, temperature=temperature))
        seen = sorted(int(x) for x in SENTINEL_FIND.findall(candidate))
        if seen != expected:
            problem = "placeholders"
            detail = f"placeholder mismatch in section: expected {expected}, got {seen}"
            continue
        if not _has_words(candidate):
            # An empty reply (some gateways answer a filtered request with "")
            # would otherwise pass every check and silently drop the text.
            problem, detail = "empty", "empty reply for section"
            continue
        candidate, _, mismatch = repair_and_check(text, candidate, fences)
        if mismatch is None:
            return candidate
        problem = "order" if mismatch == "protected lines out of order" else "headings"
        detail = f"{mismatch} in section"
    raise ValueError(detail)


def _halves_at_blank_line(text):
    """Split text at the blank line nearest its middle that has text on both sides,
    as (first, second) with first + '\\n' + second == text. None if there is none."""
    lines = text.split("\n")
    starts, pos = [], 0
    for line in lines:
        starts.append(pos)
        pos += len(line) + 1
    filled = [bool(line.strip()) for line in lines]
    blanks = [i for i in range(1, len(lines) - 1)
              if not filled[i] and any(filled[:i]) and any(filled[i + 1:])]
    if not blanks:
        return None
    cut = min(blanks, key=lambda i: abs(starts[i] - len(text) / 2))
    return "\n".join(lines[:cut]), "\n".join(lines[cut:])


def _translate_segment(text, base_prompt, cfg, quality_retry, fences, cut_off=False):
    """Translate one segment of a chunk. When the reply is cut off at max_tokens
    (or `cut_off` says the same request already was), translate its two halves,
    split at a blank line, separately instead."""
    if not cut_off:
        try:
            return _translate_text_block(text, base_prompt, cfg, quality_retry, fences)
        except TruncatedOutputError:
            pass
    halves = _halves_at_blank_line(text)
    if halves is None:
        raise TruncatedOutputError(
            f"{cfg['model']} reply was cut off at max_tokens={cfg['max_tokens']}, "
            "and the text has no blank line to split it at")
    return "\n".join(
        _translate_segment(half, base_prompt, cfg, quality_retry, fences) for half in halves)


def _translate_chunk(masked_chunk, base_prompt, cfg, quality_retry, fences=None):
    """Translate one masked chunk. Fast path: a single request for the whole
    chunk. If that drops placeholders - some models omit whole-line structural
    markers (paired @tag comments around admonitions, etc.) - or fails another
    check, fall back to translating only the prose segments and passing the
    marker lines through verbatim, so they cannot be dropped. A segment whose
    reply is cut off is translated in halves (_translate_segment)."""
    try:
        return _translate_text_block(masked_chunk, base_prompt, cfg, quality_retry, fences)
    except TruncatedOutputError:
        cut_off = True
    except ValueError:
        cut_off = False  # fall through to the segmented, marker-safe path

    lines = masked_chunk.split("\n")
    out = []
    i, n = 0, len(lines)
    while i < n:
        if _SENTINEL_ONLY_LINE.match(lines[i]):
            out.append(lines[i])  # structural marker line: kept verbatim, never sent
            i += 1
            continue
        j = i
        while j < n and not _SENTINEL_ONLY_LINE.match(lines[j]):
            j += 1
        segment = "\n".join(lines[i:j])
        # A cut-off chunk without marker lines is a single segment, the very
        # request that was just cut off: go straight to its halves.
        out.append(_translate_segment(segment, base_prompt, cfg, quality_retry, fences,
                                      cut_off=cut_off and segment == masked_chunk))
        i = j
    return "\n".join(out)


def translate_markdown(text, locale, cfg, glossary_terms, quality_retry=False):
    # Pull the license/copyright header out so the model can't drop or alter it;
    # it is re-attached verbatim after translation.
    header = ""
    m = LICENSE_HEADER_RE.match(text)
    body = text
    if m:
        header = m.group(0)
        body = text[m.end():]

    masked, mapping = mask_protected(body)
    fences = fence_edges(mapping)
    n_protected = len(mapping)
    expected = list(range(n_protected))

    if cfg["dry_run"]:
        # Round-trip only: prove masking/unmasking is lossless.
        translated = masked
    else:
        base_prompt = build_system_prompt(locale, glossary_terms)
        if quality_retry:
            base_prompt += (
                "\nProduce the most natural, fluent phrasing a native professional would use, "
                "while preserving meaning and every placeholder exactly."
            )
        # Small docs: one request. Large docs: split at headings so the model
        # never sees a payload big enough to drop placeholder runs.
        chunks = _pack_sections(masked) if len(masked) > MAX_CHUNK_CHARS else [masked]
        translated = "\n".join(
            _translate_chunk(chunk, base_prompt, cfg, quality_retry, fences) for chunk in chunks
        )

    # Validate every placeholder survived before restoring (also covers dry-run).
    out_sentinels = sorted(int(x) for x in SENTINEL_FIND.findall(translated))
    if out_sentinels != expected:
        raise ValueError(
            f"placeholder mismatch: expected {n_protected} placeholders "
            f"(0..{n_protected - 1}), got {out_sentinels}"
        )

    # Repair the Markdown skeleton against English across the whole document (each
    # chunk was repaired on its own; this also covers the joins between chunks),
    # then require the same number of headings.
    translated, _, mismatch = repair_and_check(masked, translated, fences)
    if mismatch:
        raise ValueError(mismatch)

    restored = unmask(translated, mapping)

    # Structural gate: protected-span count must match the original source.
    if count_protected(restored) != n_protected:
        raise ValueError("protected-span count changed after restore")

    return header + restored


# ---------------------------------------------------------------------------
# Automated quality scoring (GEMBA/MQM style) - no human review required.
# A defensible 0-100 adequacy/fluency score is produced for every file by an
# independent judge model (ideally stronger than the translator, e.g. Opus
# judging Sonnet) and stored in the manifest + quality report.
# ---------------------------------------------------------------------------
def _judge_cfg(cfg):
    c = dict(cfg)
    c["model"] = cfg.get("judge_model") or cfg["model"]
    return c


def judge_translation(src_text, translated, locale, cfg):
    """Returns (score:int 0-100, issues:str). 100 on dry-run."""
    if cfg["dry_run"]:
        return 100, ""
    lang = LOCALE_NAMES.get(locale, locale)
    system = (
        "You are a professional translation quality evaluator using the MQM/GEMBA method. "
        f"Score the {lang} translation of the English source from 0 to 100 "
        "(100=flawless professional; 90-99=publishable, minor nits; 75-89=good, light edit; "
        "60-74=understandable but needs edits; <60=serious errors). Judge adequacy, fluency, "
        "terminology, and that code blocks, numbers, URLs, and brand terms are intact. "
        "Reply as strict JSON only: {\"score\": <int>, \"issues\": \"<=25 words\"}."
    )
    user = f"SOURCE (English):\n{src_text}\n\nTRANSLATION ({lang}):\n{translated}"
    # Try up to twice: judge models sometimes wrap the JSON in prose/fences, so
    # we extract the first {...} object rather than parsing the whole reply.
    last_err = None
    for attempt in range(2):
        try:
            raw = call_model(system, user, _judge_cfg(cfg), temperature=0).strip()
            d = _extract_json_obj(raw)
            if not isinstance(d, dict) or "score" not in d:
                raise ValueError(f"judge reply has no score: {raw[:80]!r}")
            score = int(d["score"])
            return max(0, min(100, score)), str(d.get("issues", ""))[:200]
        except RejectedRequestError as e:
            # The same request would be rejected again: score 0 without a second try.
            last_err = e
            break
        except (ValueError, RuntimeError, json.JSONDecodeError, KeyError, TypeError) as e:
            last_err = e
    return 0, f"judge error: {last_err}"


def _extract_json_obj(text):
    """Parse a JSON object from a model reply that may include code fences or
    trailing commentary. Falls back to the first {...} block."""
    t = text.strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else t
        if "```" in t:
            t = t[: t.rfind("```")]
        t = t.strip()
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", t, re.DOTALL)
        if not m:
            raise
        return json.loads(m.group(0))


def produce_markdown(src_text, locale, cfg, glossary_terms):
    """Translate + score a markdown file. If the score is below threshold, make
    one higher-temperature quality retry and keep whichever scores higher.
    Returns (text, score, issues)."""
    text = translate_markdown(src_text, locale, cfg, glossary_terms)
    score, issues = judge_translation(src_text, text, locale, cfg)
    # A judge the endpoint rejects (an unknown LLM_JUDGE_MODEL, say) rejects the
    # retry too, so translating the file again would be wasted.
    judge_rejected = issues.startswith(f"judge error: {REJECTED_MESSAGE}")
    if (not cfg["dry_run"]) and score < cfg["quality_threshold"] and not judge_rejected:
        try:
            alt = translate_markdown(src_text, locale, cfg, glossary_terms, quality_retry=True)
            a_score, a_issues = judge_translation(src_text, alt, locale, cfg)
            if a_score > score:
                text, score, issues = alt, a_score, a_issues
        except (ValueError, RuntimeError):
            pass  # keep the first (structurally valid) translation
    return text, score, issues


def judge_id_of(cfg):
    """The judge model currently in effect (falls back to the translator model)."""
    return cfg.get("judge_model") or cfg["model"]


def translation_is_current(entry, src_hash, prompt_version, cfg, out_path):
    """True when the existing translation still matches the source, prompt, and
    translator model (i.e. it does NOT need re-translating). Judge model is checked
    separately, since a judge change only needs a re-score, not a re-translation."""
    return (
        entry.get("source_sha256") == src_hash
        and entry.get("prompt_version") == prompt_version
        and entry.get("model") == cfg["model"]
        and out_path.exists()
    )


def translate_playbook_json(src_json_path, locale, cfg, glossary_terms):
    meta = json.loads(src_json_path.read_text(encoding="utf-8"))
    out = {"id": meta.get("id")}
    for field in ("title", "description"):
        val = meta.get(field)
        if not isinstance(val, str) or not val.strip():
            continue  # nothing to translate; the model would answer "" (see below)
        if cfg["dry_run"]:
            out[field] = val
        else:
            system_prompt = build_system_prompt(locale, glossary_terms) + (
                "\nTranslate the following short UI string. Return only the translation, "
                "no quotes or extra text."
            )
            out[field] = call_model(system_prompt, val, cfg).strip()
            if not out[field]:
                # Some gateways answer a filtered request with "". Recorded as
                # current, an empty title would never be translated again.
                raise ValueError(f"empty reply for the {field}")
    # Flag so the website / consumers can tell this metadata is machine-translated.
    out["auto_translated"] = True
    return out


# ---------------------------------------------------------------------------
# Manifest / staleness
# ---------------------------------------------------------------------------
def sha256(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# Per-locale record of translation provenance + accuracy score for every file.
ACCURACY_FILE = "translation_accuracy.json"


def load_manifest(locale):
    path = TRANSLATIONS_ROOT / locale / ACCURACY_FILE
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {"locale": locale, "files": {}}


def write_text_atomic(path, text):
    """Write a file through a temp file and a rename. A run killed mid-write (the
    step timeout, or a newer push cancelling the run) then leaves the old file or
    the new one, never part of one for the push step to commit. .gitignore
    ignores the temp files. Each path has one writer at a time."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def save_manifest(locale, manifest):
    path = TRANSLATIONS_ROOT / locale / ACCURACY_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(path, json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")


def record_file(locale, manifest, lock, rel, entry):
    """Set a file's manifest entry (drop it when `entry` is None) and save the
    manifest, under the locale's lock: the tasks of a locale share its manifest.
    Called right after the file is written, so a run stopped part-way (the step
    timeout, or a newer push cancelling it) still records the files it finished,
    and the next run does not translate those again. An entry is replaced, never
    changed in place."""
    with lock:
        if entry is None:
            manifest["files"].pop(rel, None)
        else:
            manifest["files"][rel] = entry
        save_manifest(locale, manifest)


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------
def find_playbook_dir(playbook_id):
    for cat in CATEGORIES:
        d = PLAYBOOKS_ROOT / cat / playbook_id
        if d.is_dir():
            return cat, d
    return None, None


def process_locale(playbook_id, cat, pb_dir, locale, cfg, glossary_terms, prompt_version, manifest, lock):
    print(f"\n=== {playbook_id} -> {locale} ===", flush=True)
    changed = 0
    failures = []

    # Prose files
    for fname in PROSE_FILES:
        src = pb_dir / fname
        if not src.exists():
            continue
        rel = f"playbooks/{cat}/{playbook_id}/{fname}"
        src_text = src.read_text(encoding="utf-8")
        src_hash = sha256(src_text)
        entry = manifest["files"].get(rel, {})
        # Output tree mirrors playbooks/ WITHOUT the extra "playbooks" layer:
        # auto-translations/<locale>/<cat>/<id>/<file>
        out_path = TRANSLATIONS_ROOT / locale / cat / playbook_id / fname
        judge_id = judge_id_of(cfg)

        if translation_is_current(entry, src_hash, prompt_version, cfg, out_path) and not cfg["force"]:
            if entry.get("judge_model") == judge_id:
                print(f"  [skip] {rel} (up to date)", flush=True)
                continue
            # Translation is still valid but the judge model changed: re-score the
            # existing translation (no re-translation needed).
            score, issues = judge_translation(src_text, DISCLAIMER_BLOCK_RE.sub("", out_path.read_text(encoding="utf-8")), locale, cfg)
            record_file(locale, manifest, lock, rel,
                        dict(entry, quality_score=score, quality_issues=issues, judge_model=judge_id))
            changed += 1
            print(f"  [rescore] {rel}  (score {score}, judge {judge_id})", flush=True)
            continue

        # OSError too: a file that cannot be written fails on its own, and the task
        # still counts the files it did write.
        try:
            translated, score, issues = produce_markdown(src_text, locale, cfg, glossary_terms)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            # Prepend the machine-translation disclaimer (after scoring, so it never
            # affects the quality score). Not applied to shared dependency files.
            write_text_atomic(out_path, ensure_disclaimer(translated, locale))
            record_file(locale, manifest, lock, rel, {
                "source_sha256": src_hash,
                "prompt_version": prompt_version,
                "model": cfg["model"],
                "judge_model": cfg.get("judge_model") or cfg["model"],
                "quality_score": score,
                "quality_issues": issues,
            })
        except (ValueError, RuntimeError, OSError) as e:
            print(f"  [FAIL] {rel}: {e}", flush=True)
            failures.append((rel, str(e)))
            continue
        changed += 1
        print(f"  [ok]   {rel}  (score {score})", flush=True)

    # Metadata (title/description from playbook.json)
    pj = pb_dir / "playbook.json"
    if pj.exists():
        rel = f"playbooks/{cat}/{playbook_id}/playbook.json"
        src_text = pj.read_text(encoding="utf-8")
        src_hash = sha256(src_text)
        entry = manifest["files"].get(rel, {})
        # Mirror the source layout: translated title/description go into a
        # playbook.json inside the playbook's own folder (not a separate metadata/).
        out_path = TRANSLATIONS_ROOT / locale / cat / playbook_id / "playbook.json"
        judge_id = judge_id_of(cfg)
        if translation_is_current(entry, src_hash, prompt_version, cfg, out_path) and not cfg["force"] and entry.get("judge_model") == judge_id:
            print(f"  [skip] {rel} metadata (up to date)", flush=True)
        elif translation_is_current(entry, src_hash, prompt_version, cfg, out_path) and not cfg["force"]:
            # Translation still valid but the judge model changed: re-score only.
            try:
                meta_src = json.loads(src_text)
                meta_out = json.loads(out_path.read_text(encoding="utf-8"))
                src_join = "\n".join(str(meta_src.get(f, "")) for f in ("title", "description"))
                tgt_join = "\n".join(str(meta_out.get(f, "")) for f in ("title", "description"))
                score, issues = judge_translation(src_join, tgt_join, locale, cfg)
                record_file(locale, manifest, lock, rel,
                            dict(entry, quality_score=score, quality_issues=issues, judge_model=judge_id))
                changed += 1
                print(f"  [rescore] {rel} (title/description)  (score {score}, judge {judge_id})", flush=True)
            except (RuntimeError, ValueError, OSError) as e:
                print(f"  [FAIL] {rel} metadata rescore: {e}", flush=True)
                failures.append((rel, str(e)))
        else:
            try:
                meta_out = translate_playbook_json(pj, locale, cfg, glossary_terms)
                # Score the user-visible title + description before writing, as the
                # prose path does: a run stopped during the judge call then leaves
                # the old file, not a new one that is missing from the manifest.
                meta_src = json.loads(src_text)
                src_join = "\n".join(str(meta_src.get(f, "")) for f in ("title", "description"))
                tgt_join = "\n".join(str(meta_out.get(f, "")) for f in ("title", "description"))
                score, issues = judge_translation(src_join, tgt_join, locale, cfg)
                out_path.parent.mkdir(parents=True, exist_ok=True)
                write_text_atomic(out_path, json.dumps(meta_out, indent=2, ensure_ascii=False) + "\n")
                record_file(locale, manifest, lock, rel, {
                    "source_sha256": src_hash,
                    "prompt_version": prompt_version,
                    "model": cfg["model"],
                    "judge_model": cfg.get("judge_model") or cfg["model"],
                    "quality_score": score,
                    "quality_issues": issues,
                })
                changed += 1
                print(f"  [ok]   {rel} (title/description)  (score {score})", flush=True)
            # ValueError too: a cut-off reply (TruncatedOutputError) or unreadable
            # JSON must fail this file, not crash the whole run; OSError: a file
            # that cannot be written.
            except (RuntimeError, ValueError, OSError) as e:
                print(f"  [FAIL] {rel} metadata: {e}", flush=True)
                failures.append((rel, str(e)))

    return changed, failures


def rendered_dependency_docs(playbooks_root=PLAYBOOKS_ROOT):
    """Dependency docs a reader can reach: @require'd by a playbook or linked from one.
    @prereq-only docs are CI-only and never rendered, so they are not translated."""
    deps_dir = playbooks_root / "dependencies"
    deps = json.loads((deps_dir / "registry.json").read_text(encoding="utf-8")).get("dependencies", {})
    names = set()
    for doc in (d for cat in CATEGORIES for d in playbooks_root.glob(f"{cat}/*/*.md")):
        text = doc.read_text(encoding="utf-8")
        for ids in re.findall(r"<!--\s*@require:([a-z0-9,\-]+)\s*-->", text):
            names.update(deps[d]["file"] for d in ids.split(",") if deps.get(d, {}).get("file"))
        names.update(re.findall(r"\]\([^)]*dependencies/([\w\-]+\.md)", text))
    return sorted(p for p in (deps_dir / n for n in names) if p.parent == deps_dir and p.is_file())


def process_dependencies(locale, cfg, glossary_terms, prompt_version, manifest, lock):
    """Translate the shared dependency docs readers can reach (see rendered_dependency_docs)
    into auto-translations/<locale>/dependencies/, and drop translations of docs no longer shown."""
    print(f"\n=== dependencies -> {locale} ===", flush=True)
    changed = 0
    failures = []
    sources = rendered_dependency_docs()

    out_dir = TRANSLATIONS_ROOT / locale / "dependencies"
    keep = {src.name for src in sources}
    for stale in sorted(out_dir.glob("*.md")) if out_dir.is_dir() else []:
        if stale.name not in keep:
            stale.unlink()
            record_file(locale, manifest, lock, f"playbooks/dependencies/{stale.name}", None)
            changed += 1
            print(f"  [drop] {stale.name} (not shown on the website)", flush=True)

    for src in sources:
        rel = f"playbooks/dependencies/{src.name}"
        src_text = src.read_text(encoding="utf-8")
        src_hash = sha256(src_text)
        entry = manifest["files"].get(rel, {})
        out_path = TRANSLATIONS_ROOT / locale / "dependencies" / src.name
        judge_id = judge_id_of(cfg)

        if translation_is_current(entry, src_hash, prompt_version, cfg, out_path) and not cfg["force"]:
            if entry.get("judge_model") == judge_id:
                print(f"  [skip] {rel} (up to date)", flush=True)
                continue
            # Translation still valid but the judge model changed: re-score only.
            score, issues = judge_translation(src_text, DISCLAIMER_BLOCK_RE.sub("", out_path.read_text(encoding="utf-8")), locale, cfg)
            record_file(locale, manifest, lock, rel,
                        dict(entry, quality_score=score, quality_issues=issues, judge_model=judge_id))
            changed += 1
            print(f"  [rescore] {rel}  (score {score}, judge {judge_id})", flush=True)
            continue

        try:
            translated, score, issues = produce_markdown(src_text, locale, cfg, glossary_terms)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            write_text_atomic(out_path, translated)
            record_file(locale, manifest, lock, rel, {
                "source_sha256": src_hash,
                "prompt_version": prompt_version,
                "model": cfg["model"],
                "judge_model": cfg.get("judge_model") or cfg["model"],
                "quality_score": score,
                "quality_issues": issues,
            })
        except (ValueError, RuntimeError, OSError) as e:  # as in process_locale
            print(f"  [FAIL] {rel}: {e}", flush=True)
            failures.append((rel, str(e)))
            continue
        changed += 1
        print(f"  [ok]   {rel}  (score {score})", flush=True)

    return changed, failures


def apply_disclaimers(locales):
    """Insert/refresh the machine-translation disclaimer on existing translated
    README.md/platform.md files, and set auto_translated=true in each translated
    playbook.json - without re-translating. Idempotent; safe to re-run and to run
    after bumping the disclaimer version. Returns the number of files changed.

    Only touches auto-translations/ (TRANSLATIONS_ROOT). Human-authored
    localized-playbooks/ are intentionally never given the disclaimer - and since
    they take precedence at render time, a human-localized file is served without
    it."""
    if not TRANSLATIONS_ROOT.exists():
        print("No auto-translations/ tree found; nothing to do.", flush=True)
        return 0
    changed = 0
    for locale in locales:
        loc_dir = TRANSLATIONS_ROOT / locale
        if not loc_dir.is_dir():
            continue
        for fname in PROSE_FILES:
            for f in sorted(loc_dir.rglob(fname)):
                original = f.read_text(encoding="utf-8")
                updated = ensure_disclaimer(original, locale)
                if updated != original:
                    f.write_text(updated, encoding="utf-8")
                    changed += 1
        for pj in sorted(loc_dir.rglob("playbook.json")):
            data = json.loads(pj.read_text(encoding="utf-8"))
            if data.get("auto_translated") is not True:
                data["auto_translated"] = True
                pj.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                changed += 1
    print(f"\nDone. Disclaimer/flag applied: {changed} file(s) updated across {len(locales)} locale(s).", flush=True)
    return changed


def sync_github_only(locales):
    """Restore the verbatim English @github-only block in existing translations,
    dropping any stray prefix a model prepended to the opening marker. Brings
    files translated before these blocks were masked into the same state a fresh
    run now produces, without re-translating. Returns the number of files changed.

    A stray prefix is not cosmetic: the website strips from '<!--' to the end
    marker, so anything the model put ahead of the marker survives the strip and
    renders on the page (a lone '#' becomes an empty heading)."""
    if not TRANSLATIONS_ROOT.exists():
        print("No auto-translations/ tree found; nothing to do.", flush=True)
        return 0
    changed = 0
    for locale in locales:
        loc_dir = TRANSLATIONS_ROOT / locale
        if not loc_dir.is_dir():
            continue
        for fname in PROSE_FILES:
            for f in sorted(loc_dir.rglob(fname)):
                src = PLAYBOOKS_ROOT / f.relative_to(loc_dir)
                if not src.exists():
                    continue
                src_blocks = GITHUB_ONLY_RE.findall(src.read_text(encoding="utf-8"))
                original = f.read_text(encoding="utf-8")
                matches = list(GITHUB_ONLY_LINE_RE.finditer(original))
                if not matches:
                    continue
                if len(matches) != len(src_blocks):
                    print(f"  [warn] {f.relative_to(TRANSLATIONS_ROOT)}: "
                          f"{len(matches)} block(s) vs {len(src_blocks)} in source; skipped", flush=True)
                    continue
                parts, last = [], 0
                for m, block in zip(matches, src_blocks):
                    parts.append(original[last:m.start()])
                    parts.append(block)
                    last = m.end()
                parts.append(original[last:])
                updated = "".join(parts)
                if updated != original:
                    f.write_text(updated, encoding="utf-8")
                    changed += 1
    print(f"\nDone. GitHub-only blocks synced: {changed} file(s) updated across {len(locales)} locale(s).", flush=True)
    return changed


def repair_existing_translation(src_text, out_text, locale):
    """Apply repair_masked_structure to an existing translated file against the
    English it was translated from, without calling the model.

    Returns (text, stats, warning). The warning is set when the file cannot be
    fully repaired: its protected spans differ from English (so placeholders
    cannot tie its lines to the English ones; the file is returned unchanged), or
    it has a different number of headings (levels are then left as they are)."""
    had_disclaimer = bool(DISCLAIMER_BLOCK_RE.search(out_text))
    text = DISCLAIMER_BLOCK_RE.sub("", out_text)
    m = LICENSE_HEADER_RE.match(text)
    header, body = (text[:m.end()], text[m.end():]) if m else ("", text)
    sm = LICENSE_HEADER_RE.match(src_text)
    src_masked, src_map = mask_protected(src_text[sm.end():] if sm else src_text)
    out_masked, out_map = mask_protected(body)
    if src_map != out_map:
        return out_text, None, "protected spans differ from English; not repaired"
    fixed, stats, warning = repair_and_check(src_masked, out_masked, fence_edges(src_map))
    if fixed == out_masked:
        return out_text, stats, warning
    repaired = header + unmask(fixed, out_map)
    if had_disclaimer:
        repaired = ensure_disclaimer(repaired, locale)
    return repaired, stats, warning


def repair_structure(locales):
    """Repair the Markdown structure of existing translations (see
    repair_masked_structure) against their English, without re-translating.
    Covers README.md/platform.md and the shared dependency docs. Only files that
    are current (translation_accuracy.json records the hash of today's English)
    are repaired: a file translated from older English has an older structure,
    and the next re-translation replaces it anyway. Idempotent. Returns the
    number of files changed."""
    if not TRANSLATIONS_ROOT.exists():
        print("No auto-translations/ tree found; nothing to do.", flush=True)
        return 0
    changed = stale = 0
    for locale in locales:
        loc_dir = TRANSLATIONS_ROOT / locale
        if not loc_dir.is_dir():
            continue
        recorded = load_manifest(locale)["files"]
        files = {f for name in PROSE_FILES for f in loc_dir.rglob(name)}
        files.update((loc_dir / "dependencies").glob("*.md"))
        for f in sorted(files):
            src = PLAYBOOKS_ROOT / f.relative_to(loc_dir)
            if not src.exists():
                continue
            src_text = src.read_text(encoding="utf-8")
            entry = recorded.get("playbooks/" + f.relative_to(loc_dir).as_posix(), {})
            if entry.get("source_sha256") != sha256(src_text):
                stale += 1
                continue
            rel = f.relative_to(TRANSLATIONS_ROOT).as_posix()
            original = f.read_text(encoding="utf-8")
            updated, stats, warning = repair_existing_translation(src_text, original, locale)
            if updated != original:
                f.write_text(updated, encoding="utf-8")
                changed += 1
                done = ", ".join(f"{n} {kind.replace('_', ' ')}" for kind, n in stats.items() if n)
                print(f"  [repair] {rel}: {done}", flush=True)
            if warning:
                print(f"  [warn] {rel}: {warning}", flush=True)
    print(f"\nDone. Structure repaired: {changed} file(s) updated across {len(locales)} locale(s); "
          f"{stale} file(s) translated from older English left for re-translation.", flush=True)
    return changed


def run_task_queue(tasks, workers, deadline=None):
    """Run task thunks, at most `workers` at a time, in order.

    A task that has not started when `deadline` (a time.monotonic() value) passes
    is skipped, so a long run ends cleanly instead of being killed by the job
    timeout. Returns (results, skipped_tasks). Tasks must catch their own errors
    (see guarded_task): an exception from one is raised here when its result is
    reached in order, and the results of the others are lost."""
    skipped = object()

    def run_one(task):
        if deadline is not None and time.monotonic() >= deadline:
            return skipped
        return task()

    if workers > 1 and len(tasks) > 1:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=workers) as ex:
            outcomes = list(ex.map(run_one, tasks))
    else:
        outcomes = [run_one(t) for t in tasks]
    results = [r for r in outcomes if r is not skipped]
    not_run = [t for t, r in zip(tasks, outcomes) if r is skipped]
    return results, not_run


def guarded_task(run, locale, where):
    """A task for run_task_queue: calls run() -> (changed, [(rel, error), ...]) and
    returns (changed, [(locale, rel, error), ...]). run() fails a file it cannot
    translate or write on its own. An error it does not catch (a reply in a shape
    no endpoint should send, a bug) fails the rest of this task only, reported
    under `where` (playbooks/<cat>/<id> or playbooks/dependencies), so the other
    tasks still run and the retry rounds can re-run this one. Such a task counts
    no file as written; the files it did write are current, so a retry skips them."""
    def task():
        try:
            changed, failures = run()
        except Exception as e:  # noqa: BLE001 - see the docstring
            err = f"{type(e).__name__}: {e}"
            print(f"  [FAIL] {where} ({locale}): {err}", flush=True)
            return 0, [(locale, where, err)]
        return changed, [(locale, rel, err) for rel, err in failures]
    task.locale = locale
    return task


def write_quality_report():
    """Aggregate quality_score across all locale manifests into a single report
    at translations/_quality_report.json (+ .md) - the defensible accuracy record."""
    if not TRANSLATIONS_ROOT.exists():
        return
    per_locale = {}
    low = []
    for loc_dir in sorted(TRANSLATIONS_ROOT.iterdir()):
        man = loc_dir / ACCURACY_FILE
        if not man.is_dir() and man.exists():
            data = json.loads(man.read_text(encoding="utf-8"))
            scores = []
            for rel, e in data.get("files", {}).items():
                s = e.get("quality_score")
                if isinstance(s, int):
                    scores.append(s)
                    if s < 85:
                        low.append({"locale": loc_dir.name, "file": rel, "score": s,
                                    "issues": e.get("quality_issues", "")})
            if scores:
                per_locale[loc_dir.name] = {
                    "files_scored": len(scores),
                    "mean": round(sum(scores) / len(scores), 1),
                    "min": min(scores),
                    "judge_model": next(iter(data.get("files", {}).values()), {}).get("judge_model"),
                }
    report = {"per_locale": per_locale, "below_threshold": sorted(low, key=lambda x: x["score"])}
    write_text_atomic(TRANSLATIONS_ROOT / "_quality_report.json",
                      json.dumps(report, indent=2, ensure_ascii=False) + "\n")

    lines = ["# Translation quality report",
             "",
             "Automated MQM/GEMBA adequacy+fluency scores (0-100) per locale. No human review.",
             "",
             "| Locale | Files | Mean | Min | Judge |",
             "|--------|-------|------|-----|-------|"]
    for loc, s in sorted(per_locale.items()):
        lines.append(f"| {loc} | {s['files_scored']} | {s['mean']} | {s['min']} | {s['judge_model']} |")
    if low:
        lines += ["", f"## Files below 85 ({len(low)})", "",
                   "| Locale | File | Score | Issues |", "|--------|------|-------|--------|"]
        for x in sorted(low, key=lambda x: x["score"]):
            lines.append(f"| {x['locale']} | {x['file']} | {x['score']} | {x['issues']} |")
    write_text_atomic(TRANSLATIONS_ROOT / "_quality_report.md", "\n".join(lines) + "\n")
    print(f"\nWrote translations/_quality_report.md ({len(per_locale)} locales)", flush=True)


def _paths_for_rel(locale, rel):
    """Map a manifest key (source path under playbooks/) to (source, output)."""
    src = REPO_ROOT / rel
    out = TRANSLATIONS_ROOT / locale / "/".join(rel.split("/")[1:])  # drop leading 'playbooks/'
    return src, out


def remediate(locales, cfg, glossary_terms, min_score):
    """Ongoing quality remediation (no human review). For each file recorded
    below `min_score`:
      - if the low score was a judge/parse error, just RE-SCORE the existing
        translation (the translation itself was fine);
      - otherwise RE-TRANSLATE with escalation (higher temperature + naturalness
        hint) and keep whichever version scores higher.
    Repeatable and safe to run after every generation pass."""
    total_fixed = 0
    for locale in locales:
        manifest = load_manifest(locale)
        changed = False
        for rel, entry in list(manifest["files"].items()):
            score = entry.get("quality_score")
            if not isinstance(score, int) or score >= min_score:
                continue
            src, out = _paths_for_rel(locale, rel)
            if not src.exists() or not out.exists():
                continue
            is_meta = rel.endswith("playbook.json")
            is_error = str(entry.get("quality_issues", "")).startswith("judge error")
            src_text = src.read_text(encoding="utf-8")
            try:
                if is_error:
                    # Translation is fine; only the score failed to parse. Re-score.
                    if is_meta:
                        ms, mo = json.loads(src_text), json.loads(out.read_text(encoding="utf-8"))
                        s = "\n".join(str(ms.get(f, "")) for f in ("title", "description"))
                        t = "\n".join(str(mo.get(f, "")) for f in ("title", "description"))
                    else:
                        s, t = src_text, out.read_text(encoding="utf-8")
                    ns, ni = judge_translation(s, t, locale, cfg)
                    entry["quality_score"], entry["quality_issues"] = ns, ni
                elif is_meta:
                    mo = translate_playbook_json(src, locale, cfg, glossary_terms)
                    ms = json.loads(src_text)
                    s = "\n".join(str(ms.get(f, "")) for f in ("title", "description"))
                    t = "\n".join(str(mo.get(f, "")) for f in ("title", "description"))
                    ns, ni = judge_translation(s, t, locale, cfg)
                    if ns > score:
                        out.write_text(json.dumps(mo, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                        entry["quality_score"], entry["quality_issues"] = ns, ni
                else:
                    nt = translate_markdown(src_text, locale, cfg, glossary_terms, quality_retry=True)
                    ns, ni = judge_translation(src_text, nt, locale, cfg)
                    if ns > score:
                        out.write_text(nt, encoding="utf-8")
                        entry["quality_score"], entry["quality_issues"] = ns, ni
                changed = True
                if entry["quality_score"] >= min_score:
                    total_fixed += 1
                print(f"  [remediate] {locale} {rel}: {score} -> {entry['quality_score']}", flush=True)
            except (ValueError, RuntimeError) as e:
                print(f"  [FAIL] {locale} {rel}: {e}", flush=True)
        if changed:
            save_manifest(locale, manifest)
    print(f"\nRemediation done. {total_fixed} file(s) now >= {min_score}.", flush=True)


def main():
    ap = argparse.ArgumentParser(description="Translate a playbook (and/or shared dependencies) into target locales.")
    ap.add_argument("--playbook", help="Playbook id (folder name)")
    ap.add_argument("--playbooks", help="Comma-separated playbook ids, e.g. comfyui-image-gen,n8n-automation-gpt-oss")
    ap.add_argument("--all-playbooks", action="store_true", help="Translate every core + supplemental playbook")
    ap.add_argument("--dependencies", action="store_true", help="Translate the shared playbooks/dependencies/*.md files")
    ap.add_argument("--remediate", action="store_true", help="Re-score judge errors and re-translate sub-threshold files, then exit")
    ap.add_argument("--apply-disclaimers", action="store_true", help="Insert/refresh the machine-translation disclaimer on existing translated README/platform files and set auto_translated in playbook.json, without re-translating. Idempotent. Defaults to all present locales when --locales is omitted.")
    ap.add_argument("--sync-github-only", action="store_true", help="Restore the verbatim English @github-only block (which the website strips and never shows) in existing translations, without re-translating. Idempotent. Defaults to all present locales when --locales is omitted.")
    ap.add_argument("--repair-structure", action="store_true", help="Repair the Markdown structure of existing translations against the English (blank lines around headings and around lines that hold only protected content such as </details>, heading levels, stray Markdown in front of marker lines and code blocks), without re-translating. Idempotent. Defaults to all present locales when --locales is omitted.")
    ap.add_argument("--min-score", type=int, default=None, help="Remediation threshold (default: LLM_QUALITY_THRESHOLD or 85)")
    ap.add_argument("--locales", help="Comma-separated locale codes, e.g. zh-CN,es-LA,fr-FR (required except for --apply-disclaimers, --sync-github-only and --repair-structure)")
    ap.add_argument("--jobs", type=int, default=1, help="Concurrent (playbook x locale) translation tasks, capped at LLM_MAX_CONCURRENCY (default 30); the rest wait in a queue. Each locale's manifest is shared in-memory under a lock, so tasks for different playbooks in the same locale are race-free.")
    ap.add_argument("--time-budget-minutes", type=float, default=0, help="Start no new task, in the main pass or a retry round, after this many minutes (0 = no limit). Running tasks finish. Tasks not started, and failed files that did not get all their retries, stay out of date, so the next run with the same locales picks them up; those failures do not fail the run unless it wrote nothing at all. Lets a large run end cleanly before a job timeout.")
    ap.add_argument("--retries", type=int, default=2, help="After the main pass, automatically re-attempt files that failed the structural gate this many times (failures are usually stochastic). Set 0 to disable.")
    ap.add_argument("--force", action="store_true", help="Retranslate even if up to date")
    ap.add_argument("--dry-run", action="store_true", help="Mask/round-trip only; do not call the model")
    args = ap.parse_args()

    if not args.playbook and not args.playbooks and not args.all_playbooks and not args.dependencies and not args.remediate and not args.apply_disclaimers and not args.sync_github_only and not args.repair_structure:
        print("ERROR: specify --playbook <id>, --playbooks <id,id>, --all-playbooks, --dependencies, --remediate, --apply-disclaimers, --sync-github-only, and/or --repair-structure.", file=sys.stderr)
        sys.exit(2)

    # These backfills need no model/secrets - handle them up front and exit.
    if args.apply_disclaimers or args.sync_github_only or args.repair_structure:
        if args.locales:
            apply_locales = [x.strip() for x in args.locales.split(",") if x.strip()]
        elif TRANSLATIONS_ROOT.exists():
            apply_locales = sorted(d.name for d in TRANSLATIONS_ROOT.iterdir() if d.is_dir())
        else:
            apply_locales = []
        if args.apply_disclaimers:
            apply_disclaimers(apply_locales)
        if args.sync_github_only:
            sync_github_only(apply_locales)
        if args.repair_structure:
            repair_structure(apply_locales)
        return

    extra_headers = {}
    raw_headers = os.environ.get("LLM_EXTRA_HEADERS", "")
    if raw_headers:
        try:
            extra_headers = json.loads(raw_headers)
        except json.JSONDecodeError:
            print("ERROR: LLM_EXTRA_HEADERS is not valid JSON.", file=sys.stderr)
            sys.exit(2)

    # An empty variable means "not set" (the workflow passes every LLM_* setting,
    # set or not). A provider other than these two is a typo, not a third format.
    provider = (os.environ.get("LLM_PROVIDER") or "openai").strip().lower()
    if provider not in ("openai", "anthropic"):
        print(f"ERROR: LLM_PROVIDER must be 'openai' or 'anthropic', not {provider!r}.", file=sys.stderr)
        sys.exit(2)
    try:
        max_concurrency = int(os.environ.get("LLM_MAX_CONCURRENCY") or DEFAULT_MAX_CONCURRENCY)
    except ValueError:
        max_concurrency = 0
    if max_concurrency < 1:
        print("ERROR: LLM_MAX_CONCURRENCY must be a whole number of 1 or more.", file=sys.stderr)
        sys.exit(2)

    cfg = {
        "provider": provider,
        "base_url": os.environ.get("LLM_BASE_URL", ""),
        "model": os.environ.get("LLM_MODEL", "dry-run-model" if args.dry_run else ""),
        "extra_headers": extra_headers,
        "max_tokens": int(os.environ.get("LLM_MAX_TOKENS", "8192")),
        # Independent judge for quality scoring; default to a stronger model when
        # set (e.g. Opus judging Sonnet) to reduce self-evaluation bias.
        "judge_model": os.environ.get("LLM_JUDGE_MODEL", "").strip() or None,
        "quality_threshold": int(os.environ.get("LLM_QUALITY_THRESHOLD", "85")),
        # Most calls to one model in flight at once; see AdaptiveLimiter.
        "max_concurrency": max_concurrency,
        "force": args.force,
        "dry_run": args.dry_run,
    }
    if not args.dry_run and (not cfg["base_url"] or not cfg["model"]):
        print("ERROR: set LLM_BASE_URL and LLM_MODEL (or use --dry-run).", file=sys.stderr)
        sys.exit(2)
    if not args.dry_run and not cfg["judge_model"]:
        print("WARNING: LLM_JUDGE_MODEL is not set, so each translation is scored by "
              "the model that wrote it.", flush=True)

    glossary_terms, prompt_version = load_glossary()
    if not args.locales:
        print("ERROR: --locales is required for translation/remediation.", file=sys.stderr)
        sys.exit(2)
    locales = [x.strip() for x in args.locales.split(",") if x.strip()]

    if args.remediate:
        min_score = args.min_score if args.min_score is not None else cfg["quality_threshold"]
        remediate(locales, cfg, glossary_terms, min_score)
        write_quality_report()
        return

    # Build the list of (playbook_id, category, dir) to translate.
    targets = []
    if args.all_playbooks:
        for c in CATEGORIES:
            cdir = PLAYBOOKS_ROOT / c
            if cdir.is_dir():
                for d in sorted(cdir.iterdir()):
                    if d.is_dir():
                        targets.append((d.name, c, d))
    else:
        ids = []
        if args.playbook:
            ids.append(args.playbook)
        if args.playbooks:
            ids.extend(x.strip() for x in args.playbooks.split(",") if x.strip())
        for pid in ids:
            pcat, pdir = find_playbook_dir(pid)
            if not pdir:
                print(f"ERROR: playbook '{pid}' not found under playbooks/{{core,supplemental}}/", file=sys.stderr)
                sys.exit(2)
            targets.append((pid, pcat, pdir))

    # One manifest dict per locale, shared across all tasks for that locale and
    # guarded by a per-locale lock. Loading once (instead of per task) is what
    # lets us fan out over (playbook x locale) without tasks clobbering each
    # other's manifest: each task only writes keys under its own playbook prefix,
    # and the lock serializes just the in-memory dict update (never the API call).
    manifests = {loc: load_manifest(loc) for loc in locales}
    locks = {loc: threading.Lock() for loc in locales}

    # Flatten to independent (playbook x locale) tasks - plus one dependencies
    # task per locale when requested. This is the unit of parallelism: at most
    # `workers` tasks run at once and the rest wait in a queue, so a run over all
    # 30 locales (~900 tasks) works through them at the pace the endpoint allows
    # (the per-model limiter in call_model slows calls further on 429/503/529). Each
    # task is a thunk returning (changed, [(locale, rel, err), ...]); its key,
    # (locale, playbook id or None for the dependencies), lets a retry rebuild
    # just the tasks that failed.
    target_dirs = {pid: (pcat, pdir) for (pid, pcat, pdir) in targets}

    def make_task(locale, pid):
        if pid is None:
            task = guarded_task(
                lambda: process_dependencies(locale, cfg, glossary_terms, prompt_version,
                                             manifests[locale], locks[locale]),
                locale, "playbooks/dependencies")
        else:
            pcat, pdir = target_dirs[pid]
            task = guarded_task(
                lambda: process_locale(pid, pcat, pdir, locale, cfg, glossary_terms,
                                       prompt_version, manifests[locale], locks[locale]),
                locale, f"playbooks/{pcat}/{pid}")
        task.key = (locale, pid)
        return task

    def task_key(locale, rel):
        """The task that handles `rel` in `locale`: a manifest key, or the path a
        task reports a failure of its own under (see guarded_task)."""
        parts = rel.split("/")  # playbooks/<cat>/<id>[/<file>] or playbooks/dependencies[/<file>]
        return (locale, None if parts[1] == "dependencies" else parts[2])

    def build_tasks(locs):
        tasks = []
        for loc in locs:
            if args.dependencies:
                tasks.append(make_task(loc, None))
            for (pid, _pcat, _pdir) in targets:
                tasks.append(make_task(loc, pid))
        return tasks

    workers = max(1, min(args.jobs, cfg["max_concurrency"]))
    deadline = time.monotonic() + args.time_budget_minutes * 60 if args.time_budget_minutes > 0 else None

    tasks = build_tasks(locales)
    print(f"Running {len(targets)} playbook(s) x {len(locales)} locale(s) "
          f"with up to {workers} concurrent task(s) ({len(tasks)} queued)...", flush=True)
    results, not_started = run_task_queue(tasks, workers, deadline)
    total_changed = sum(r[0] for r in results)
    all_failures = [x for r in results for x in r[1]]

    # Structural-gate failures (placeholder mismatch / span-count) are usually
    # stochastic - a fresh attempt on the same file almost always succeeds. Retry
    # only the (playbook, locale) tasks that failed; their already-written files
    # are "up to date" and skip, so each round re-attempts just the failures.
    # Retry tasks, like the others, start only before the deadline: after it, the
    # run leaves its failures to the next run (they are still out of date) rather
    # than overrun the step's own timeout.
    retries = max(0, args.retries)
    attempt = 0
    unretried = []  # failed files the deadline kept from some of their retries
    while all_failures and attempt < retries:
        if deadline is not None and time.monotonic() >= deadline:
            unretried, all_failures = all_failures, []
            break
        attempt += 1
        failed = sorted({task_key(loc, rel) for (loc, rel, _err) in all_failures}, key=str)
        print(
            f"\nRetry {attempt}/{retries}: re-attempting {len(all_failures)} failed "
            f"file(s) in {len(failed)} task(s)...",
            flush=True,
        )
        round_results, skipped = run_task_queue([make_task(loc, pid) for loc, pid in failed],
                                                workers, deadline)
        total_changed += sum(r[0] for r in round_results)
        # A task the deadline skipped still has the failures it had before.
        skipped_keys = {t.key for t in skipped}
        kept = [x for x in all_failures if task_key(x[0], x[1]) in skipped_keys]
        all_failures = [x for r in round_results for x in r[1]]
        if skipped:
            # This round's failures had all their retries only if it was the last.
            if attempt < retries:
                kept, all_failures = all_failures + kept, []
            unretried = kept
            break
    # all_failures now holds only files that failed every attempt.

    # Persist each locale's shared manifest once more, after all tasks (and
    # retries) have finished mutating it in memory.
    for loc in locales:
        save_manifest(loc, manifests[loc])

    print(f"\nDone. {total_changed} file(s) written.", flush=True)
    write_quality_report()
    if not_started or unretried:
        held_back = []
        if not_started:
            left = ", ".join(sorted({t.locale for t in not_started}))
            held_back.append(f"{len(not_started)} of {len(tasks)} task(s) were not started ({left})")
        if unretried:
            held_back.append(f"{len(unretried)} failed file(s) did not get all their retries")
        msg = (f"Time budget of {args.time_budget_minutes:g} min reached: {'; '.join(held_back)}. "
               f"Those files are still out of date; run the workflow again with the same "
               f"locales to continue.")
        print(f"\n{msg}", flush=True)
        if os.environ.get("GITHUB_ACTIONS") == "true":
            print(f"::warning::{msg}", flush=True)
        if os.environ.get("GITHUB_STEP_SUMMARY"):
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
                fh.write(msg + "\n")
    # A file that failed every attempt fails the run. Failures the deadline kept
    # from their retries go to the next run instead, but only if the run wrote
    # something: a run that wrote nothing at all points at the endpoint or a
    # setting, and the tracking issue should say so.
    if all_failures:
        print(f"{len(all_failures)} file(s) FAILED after {retries} retr(y/ies):", flush=True)
        for locale, rel, err in all_failures:
            print(f"  - [{locale}] {rel}: {err}", flush=True)
    if unretried:
        if total_changed:
            print(f"{len(unretried)} file(s) failed and are left for the next run:", flush=True)
        else:
            print(f"{len(unretried)} file(s) FAILED, and the run wrote nothing, so the time "
                  f"budget is not the cause; check the endpoint and the LLM_* settings:", flush=True)
        for locale, rel, err in unretried:
            print(f"  - [{locale}] {rel}: {err}", flush=True)
    if all_failures or (unretried and not total_changed):
        sys.exit(1)


if __name__ == "__main__":
    main()
