"""Ask an OpenAI-compatible chat API for {folder, filename, summary}.

One client covers local llama.cpp / Ollama / LM Studio / vLLM and hosted OpenAI, Gemini, Groq, OpenRouter.
Settings come from the dashboard (config.json), then ORGANIZER_API_BASE / ORGANIZER_API_KEY / ORGANIZER_MODEL.
Blank address = use the first local server found; blank model = the server's first model.
"""
import json
import os
import re
import threading
import urllib.error
import urllib.request
from pathlib import Path

# id -> dashboard preset. "local" providers never send anything off the computer.
PROVIDERS = {
    "auto":       {"name": "Local AI (auto-detect)", "base": "", "model": "", "local": True},
    "ollama":     {"name": "Ollama", "base": "http://127.0.0.1:11434/v1", "model": "gemma3:4b", "local": True,
                   "help": "https://ollama.com/download"},
    "lmstudio":   {"name": "LM Studio", "base": "http://127.0.0.1:1234/v1", "model": "", "local": True,
                   "help": "https://lmstudio.ai"},
    "llamacpp":   {"name": "llama.cpp server", "base": "http://127.0.0.1:8080/v1", "model": "", "local": True,
                   "help": "https://github.com/ggml-org/llama.cpp"},
    "openai":     {"name": "OpenAI", "base": "https://api.openai.com/v1", "model": "gpt-4.1-mini",
                   "key_url": "https://platform.openai.com/api-keys"},
    "gemini":     {"name": "Google Gemini", "base": "https://generativelanguage.googleapis.com/v1beta/openai",
                   "model": "gemini-2.5-flash", "key_url": "https://aistudio.google.com/apikey",
                   "note": "On the free tier Google may use what you send to improve its products."},
    "groq":       {"name": "Groq", "base": "https://api.groq.com/openai/v1",
                   "model": "meta-llama/llama-4-scout-17b-16e-instruct", "key_url": "https://console.groq.com/keys"},
    "openrouter": {"name": "OpenRouter", "base": "https://openrouter.ai/api/v1", "model": "google/gemini-2.5-flash",
                   "key_url": "https://openrouter.ai/keys"},
    "custom":     {"name": "Other (OpenAI-compatible address)", "base": "", "model": ""},
}
LOCAL_SERVERS = [  # tried in order by "Local AI (auto-detect)"
    "http://127.0.0.1:11434/v1",  # Ollama
    "http://127.0.0.1:1234/v1",   # LM Studio
    "http://127.0.0.1:8080/v1",   # llama.cpp llama-server, LocalAI
    "http://127.0.0.1:8081/v1",   # llama.cpp (second instance)
    "http://127.0.0.1:8090/v1",   # llama.cpp on a nearby port
    "http://127.0.0.1:8000/v1",   # vLLM
    "http://127.0.0.1:5001/v1",   # KoboldCpp
    "http://127.0.0.1:5000/v1",   # text-generation-webui
    "http://127.0.0.1:1337/v1",   # Jan
]

_settings = {"base": "", "key": "", "model": ""}
_resolved = None  # settings with auto-detected address/model filled in
last_error = ""  # why the last real file failed; listing models can work while every request fails
_lock = threading.Lock()


def configure(cfg: dict):
    global _settings, _resolved, last_error
    last_error = ""
    provider = cfg.get("provider") or ("custom" if cfg.get("api_base") else "auto")
    _settings = {
        "base": cfg.get("api_base") or os.environ.get("ORGANIZER_API_BASE", ""),
        "key": cfg.get("keys", {}).get(provider) or os.environ.get("ORGANIZER_API_KEY", ""),
        "model": cfg.get("model") or os.environ.get("ORGANIZER_MODEL", ""),
    }
    _resolved = None


configure({})


def _request(url, key, body=None, timeout=180):
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None, headers={
        "Content-Type": "application/json", "Authorization": f"Bearer {key or 'none'}"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


# models that can't read a file and answer in text (speech, audio, image/video generation, embeddings)
_NOT_CHAT = re.compile(r"embed|tts|audio|speech|whisper|transcri|realtime|imagen|image-generation|-image|dall-e|"
                       r"veo|lyria|moderation|aqa|rerank", re.I)


def list_models(base, key, timeout=10) -> list:
    data = _request(base.rstrip("/") + "/models", key, timeout=timeout)
    ids = sorted(m["id"] for m in data.get("data", data.get("models", [])) if "id" in m)
    return [i for i in ids if not _NOT_CHAT.search(i)] or ids  # never filter a local server down to nothing


def resolve(conn=None) -> dict:
    """Fill in a blank address (first local server answering) and blank model (server's first)."""
    global _resolved
    if conn is None:
        with _lock:
            if _resolved is None:
                _resolved = resolve(dict(_settings))
            return _resolved
    conn = dict(conn)
    if not conn["base"]:
        for base in LOCAL_SERVERS:
            try:
                models = list_models(base, conn["key"], timeout=1)
                conn["base"] = base
                break
            except (OSError, ValueError):
                continue
        else:
            raise urllib.error.URLError("no local AI found. Start Ollama, LM Studio or llama.cpp, "
                                        "or choose 'Other' and enter your server's address")
    if not conn["model"]:
        models = list_models(conn["base"], conn["key"])
        if not models:
            raise urllib.error.URLError(f"{conn['base']} has no models loaded")
        conn["model"] = models[0]
    return conn


def forget():
    """Re-detect next time (e.g. the local server was restarted with another model)."""
    global _resolved
    _resolved = None


def explain(e: Exception) -> str:
    """Turn an API failure into something a person can act on."""
    if isinstance(e, urllib.error.HTTPError):
        try:
            detail = json.loads(e.read() or b"{}")
            detail = detail[0] if isinstance(detail, list) else detail
            msg = (detail.get("error") or {}).get("message") or detail.get("message") or ""
        except (ValueError, AttributeError):
            msg = ""
        hint = {401: "API key missing or wrong", 403: "API key not allowed to use this", 404: "model or address not found",
                429: "rate limit or quota reached, try again later"}.get(e.code, f"HTTP {e.code}")
        msg = msg if len(msg) <= 400 else msg[:400].rsplit(" ", 1)[0] + "…"
        return f"{hint}{': ' + msg if msg else ''}"
    reason = getattr(e, "reason", e)
    if isinstance(reason, ConnectionRefusedError) or "Connection refused" in str(reason):
        return "nothing is running at that address. Start your AI server first (Ollama: `ollama serve`)"
    if isinstance(reason, TimeoutError) or "timed out" in str(reason):
        return "the AI took too long to answer (a big model may still be loading, try again)"
    return str(reason)


SCHEMA = {
    "type": "object",
    "properties": {"folder": {"type": "string"}, "filename": {"type": "string"}, "summary": {"type": "string"}},
    "required": ["folder", "filename", "summary"],
}
FORMATS = [  # strict schema first, then looser modes for providers that don't support it
    {"type": "json_schema", "json_schema": {"name": "result", "schema": SCHEMA}},
    {"type": "json_object"},
    None,
]


def _parse(text: str) -> dict:
    match = re.search(r"\{.*\}", text or "", re.S)  # tolerate ```json fences and chatter
    if not match:
        raise ValueError(f"AI did not answer with JSON: {text[:120]!r}")
    return json.loads(match.group())


def ask(messages: list, conn=None) -> dict:
    conn = resolve(conn)
    url = conn["base"].rstrip("/") + "/chat/completions"
    last = None
    for fmt in FORMATS:
        body = {"model": conn["model"], "messages": messages, "temperature": 0}
        if fmt:
            body["response_format"] = fmt
        try:
            return _parse(_request(url, conn["key"], body)["choices"][0]["message"]["content"])
        except urllib.error.HTTPError as e:
            if e.code != 400:
                raise
            last = e  # this provider/model rejected the format; try a looser one
    raise last


def clean(s, fallback: str, limit: int) -> str:
    """AI output becomes a path: keep letters, digits, _ and -, nothing that can escape the folder."""
    s = re.sub(r"[^\w\- ]+", "", str(s or "")).strip().replace(" ", "_")
    s = re.sub(r"_+", "_", s)[:limit].strip("_-")
    return s or fallback


_LONG_NUMBER = re.compile(r"\+?\d(?:[ -]?\d){7,}")


def redact(s: str, mask: str) -> str:
    """Drop ID / card / account / phone numbers (8+ digits); dates like 2026-11-02 stay."""
    return _LONG_NUMBER.sub(lambda m: m.group() if re.fullmatch(r"\d{4}-\d{2}-\d{2}", m.group()) else mask, s)


PROMPT = """You organize a messy {root} folder. Pick a category folder and a clear new filename for this file.
Existing folders: {folders}
Rules:
- Reuse an existing folder only if the file truly belongs there, otherwise invent a short Title Case one (e.g. Bills, Receipts, Notes, IDs, Screenshots, Documents, Installers, Archives, Images, Code).
- filename: Words_Joined_By_Underscores, no extension. Start with YYYY-MM-DD only if a date is written in the content or the original filename; never invent one.
- summary: one short sentence about what the file is.
- Privacy: never put ID, passport, card, account, tax or phone numbers in the filename or summary.
Answer with JSON only: {{"folder": "...", "filename": "...", "summary": "..."}}
Original filename: {name}"""


def classify(path: Path, preview: dict, folders: list, conn=None) -> dict:
    prompt = PROMPT.format(root=path.parent.name, folders=", ".join(folders) or "(none yet)", name=path.name)
    content = [{"type": "text", "text": prompt}]
    if "text" in preview:
        content.append({"type": "text", "text": "File content (start):\n" + preview["text"]})
    try:
        if "image" in preview:
            image = {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + preview["image"]}}
            raw = ask([{"role": "user", "content": content + [image]}], conn)
        else:
            raw = ask([{"role": "user", "content": content}], conn)
    except urllib.error.HTTPError as e:
        if e.code != 400 or "image" not in preview:
            raise
        raw = ask([{"role": "user", "content": content}], conn)  # text-only model: decide from the filename

    fallback = clean(path.stem, "file", 80)
    filename = clean(redact(str(raw.get("filename") or ""), ""), fallback, 80)
    # small models invent dates; keep a date only if it appears in the file or its name
    source = path.name + preview.get("text", "")
    for date in re.findall(r"\d{4}-\d{2}-\d{2}", filename):
        if date not in source:
            filename = clean(filename.replace(date, ""), fallback, 80)
    return {
        "folder": clean(raw.get("folder"), "Other", 40),
        "filename": filename,
        "summary": redact(str(raw.get("summary", "")), "[number]")[:300],
    }
