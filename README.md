# Smart Organizer

**Keeps your Downloads, Desktop and Screenshots tidy without you doing anything.** When a new file arrives, Smart Organizer reads a small preview of it, asks an AI what the file is, then renames it and files it away. Use your own local model (free and private) or your own API key. Every move can be undone with one click.

```
document(4).pdf                          ->  Bills/2026-11-02_FiberNet_Invoice_88213.pdf
Screenshot from 2026-11-29 03-01-11.png  ->  Screenshots/Terminal_ModuleNotFoundError.png
untitled.txt                             ->  Notes/Groceries_List.txt
```

Linux and Windows · no account, no cloud, no telemetry · MIT licensed

---

## How it works

1. **Watches** your folders in the background and waits until a download has completely finished.
2. **Reads a small preview on your computer:** the first 1,500 characters of a PDF or text file, the file list of a ZIP, or a 512px copy of an image. The file itself is never uploaded.
3. **Asks your AI** for a category folder, a clear filename and a one-line summary.
4. **Moves the file** into `<folder>/<Category>/`. It never overwrites anything, and it records every move so you can undo it.

## Install

**Download** (easiest): get the latest release from the [Releases page](../../releases).
- **Linux:** `Smart_Organizer-x86_64.AppImage`. Make it executable (`chmod +x`), then double-click it.
- **Windows:** `SmartOrganizer.exe`. Double-click it. (Windows may warn about an unknown publisher; choose *More info → Run anyway*.)

**From source** (Python 3.10+):
```bash
git clone <this repo> && cd smart-organizer
python3 -m venv .venv && .venv/bin/pip install .
.venv/bin/organizer
```

On first start the dashboard opens in your browser at **http://127.0.0.1:8420**. Opening the app again while it's running just opens the dashboard again.

## Connect an AI (about 1 minute)

In the dashboard, choose a provider, press **Test connection** (it names a sample bill to prove it works), then press **Save**.

| Provider | Cost | Privacy | What you need |
|---|---|---|---|
| **Local AI (auto-detect)** | Free | Nothing leaves your PC | A running [Ollama](https://ollama.com/download), [LM Studio](https://lmstudio.ai), [llama.cpp](https://github.com/ggml-org/llama.cpp) or vLLM server. It's found automatically. |
| Ollama / LM Studio / llama.cpp | Free | Nothing leaves your PC | Same, with the address filled in for you |
| OpenAI | Paid | Previews sent to OpenAI | [API key](https://platform.openai.com/api-keys) |
| Google Gemini | Free tier | Previews sent to Google (the free tier may be used for training) | [API key](https://aistudio.google.com/apikey) |
| Groq | Free tier | Previews sent to Groq | [API key](https://console.groq.com/keys) |
| OpenRouter | Pay per use, many models | Previews sent to OpenRouter and the model's host | [API key](https://openrouter.ai/keys) |
| Other | | | Any OpenAI-compatible address |

**Quickest free and private setup:**
```bash
ollama pull gemma3:4b     # small model that reads text and images (about 3 GB)
```
Then choose **Local AI (auto-detect)** in the dashboard. With llama.cpp: `llama-server -m model.gguf --mmproj mmproj.gguf -ngl 99 --port 8080`.

Tips:
- Pick a model that can **see images** (Qwen-VL, Gemma 3, GPT-4.1, Gemini) so screenshots are sorted by what's in them. Text-only models work too; images are then sorted by filename.
- Auto-detect checks the usual ports (Ollama 11434, LM Studio 1234, llama.cpp 8080/8081/8090, vLLM 8000, KoboldCpp 5001, text-generation-webui 5000, Jan 1337). Another port? Choose **Other** and enter its address, for example `http://127.0.0.1:9000/v1`.
- Running without the dashboard, for example on a server? Set `ORGANIZER_API_BASE`, `ORGANIZER_API_KEY` and `ORGANIZER_MODEL` instead.

## Start at login

```bash
organizer install-autostart     # (source install: .venv/bin/organizer install-autostart) Linux: systemd user service · Windows: startup list
organizer uninstall-autostart
```
If your local AI starts after the organizer (common right after login), new files are retried every minute for up to 30 minutes.

## Use

The dashboard shows recent activity with an **Undo** button on each move, a search box, **Pause 1 hour**, and settings for the AI and the watched folders. Everything is also available from the terminal:

```bash
organizer                  # watch folders, organize new files, serve the dashboard
organizer run --dry-run    # only show what it would do, move nothing
organizer run ~/Downloads  # watch only these folders
organizer history          # recent moves
organizer search invoice   # find moved files by name or summary
organizer undo             # put the latest file back
organizer undo 12          # put move #12 back
```

## Safety and privacy

- **Only new files** are handled. Files already in a folder when it starts are left alone, and so is anything inside subfolders.
- **Waits for downloads to finish.** Browser temp files (`.crdownload`, `.part`, `.tmp`) and hidden or lock files are ignored.
- **Never overwrites.** If a name is taken it adds `_1`, `_2` and so on. If you undo a move, that file is never touched again.
- **If the AI can't be reached, the file stays where it is.**
- **Sensitive numbers are kept out.** ID, passport, card, account and phone numbers are removed from new filenames and summaries.
- **Only a preview is sent,** and only to the AI you chose. With a local model nothing leaves your computer.
- **API keys** are stored per provider with owner-only file permissions. They're never shown again, and one provider's key is never sent to another.
- **The dashboard** listens only on `127.0.0.1` and rejects requests from other websites.

Your data lives in `~/.local/share/smart-organizer/` (Windows: `%LOCALAPPDATA%\smart-organizer\`): `history.db` (moves, for undo and search), `config.json` (settings) and `organizer.log`.

## Troubleshooting

| Problem | Fix |
|---|---|
| Dashboard says **Not connected** | Start your local AI server, or choose a provider and press **Test connection** to see the exact error. |
| "API key missing or wrong" | Paste the key again for that provider and press **Save**. |
| "rate limit or quota reached" | Free tiers have limits; the file is retried automatically. |
| Gemini: "free tier is not available for this project" | Google doesn't offer the free tier to every account or region. Turn on billing at [aistudio.google.com/billing](https://aistudio.google.com/billing), or use Groq's free tier or a local model instead. |
| A file was skipped while the AI was misconfigured | Move it out of the folder and back in; it's handled as a new file. |
| Nothing happens when I download | Check that the folder is listed under **Watching**, and that the organizer isn't paused. |
| A file landed in the wrong place | Press **Undo**; it goes back and stays there. |
| Logs | Dashboard → **Log**, `organizer.log` in the data folder, or `journalctl --user -u smart-organizer` |

## For developers

```
src/smart_organizer/
  daemon.py     folder watcher, download-finished check, CLI
  extractor.py  local previews: PDF text, image thumbnail, ZIP listing
  brain.py      OpenAI-compatible client, providers, JSON fallbacks, filename and privacy cleanup
  storage.py    collision-safe move, SQLite history, undo, settings
  web.py        dashboard (Python standard library HTTP server)
  autostart.py  systemd user service / Windows Run key
tests/          python -m unittest discover tests
packaging/      PyInstaller entry, AppImage files, icon
```

```bash
python3 -m venv .venv && .venv/bin/pip install -e .
.venv/bin/python -m unittest discover tests
```

**Releasing:** push a tag like `v0.1.0`. GitHub Actions builds the AppImage and the Windows `.exe` and attaches them to a release.

Contributions are welcome. Please keep the project small: no accounts, no cloud services, and as few dependencies as possible.

## License

[MIT](LICENSE)
