# JARVIS

A voice assistant for your working day: your notes, the CRM, Outlook and your goals, as a graph you
can talk to. It runs on your laptop, reads your stuff, and writes only to `memory/`.

Python standard library and plain browser JavaScript. Nothing to install, no build step.

## Run it

You need Python 3.10 or newer. On Windows, get it from python.org and tick "Add to PATH".

```bash
py agent\main.py
```

On Mac or Linux, use `python3 agent/main.py`. The browser opens at http://127.0.0.1:7777.
Stop it with Ctrl+C. Add `--no-browser` to start it without opening a tab.

At startup it prints, and shows on screen, each of these:

- the data mode (demo or live)
- whether the model is connected
- your voice allowance
- whether every guardrail check passed

### As an app on your taskbar (Windows)

Run this once from the jarvis folder:

```bash
py tools\install_app.py
```

It makes a **JARVIS** shortcut, with its own icon, in the Start menu and on the desktop. To pin it,
go to Start → All apps → JARVIS, right-click it, and choose Pin to taskbar. Pin the shortcut, not
the open window: the window alone would open without the server behind it.

Clicking it starts the server with no black window and opens JARVIS in its own window (Edge, or
Chrome if there's no Edge). Closing the window stops the server. First start takes a few seconds
while it indexes. The server's output goes to `%LOCALAPPDATA%\JARVIS\jarvis.log`. The window keeps its
own browser profile in `%LOCALAPPDATA%\JARVIS\window`, so you only allow the mic once. Neither is in
your folders. To remove the app, delete the two shortcuts.

## Demo vs your real data

JARVIS starts in **demo mode**: about 180 invented Brisbane leads, notes, an inbox and a calendar.
All of it lives in `data/demo/`. The demo includes a planted dodgy email and a planted dodgy note,
so you can watch JARVIS refuse them.

To switch to your real data, set up `.env` and restart:

1. Copy `.env.example` to `.env`. Keep it on your laptop only; never paste it anywhere.
2. Set `JARVIS_DEMO=0`.
3. Connect the parts you want. Each part works on its own:

| Part | What you do | Guide |
|---|---|---|
| Your notes | Put them in the JARVIS folder, or list other folders in `JARVIS_FOLDERS` | (none) |
| CRM | Create a read-only JARVIS login in Supabase, then fill the four `SUPABASE_*` lines | `docs/SETUP_CRM.md` |
| Outlook | Do a one-time app registration, then run `py agent\data.py outlook-login` | `docs/SETUP_MICROSOFT.md` |
| Voice | Put your ElevenLabs key in `ELEVENLABS_API_KEY` | below |

Anything that's missing or broken shows as a warning bar. JARVIS keeps working without it.

To change the company name, edit `JARVIS_COMPANY` in `.env`. Nothing else needs changing.

## Talking to it

- **Type** in the bar at the bottom, or press **Space** to talk.
- About 0.9 seconds of quiet ends your turn.
- To interrupt JARVIS, press Space again. **Esc** stops whatever is happening.
- **Standby** keeps the mic open: say **"Wake up Jarvis"**, or "Wake up Jarvis, brief me". To
  finish, say "go to sleep" or "that's all".
  - In standby, only short phrases are sent to ElevenLabs to check for the wake phrase. Longer
    conversation in the room stays on your laptop.
  - Checks are capped at 6 a minute.
- The mic is switched off whenever JARVIS is thinking or speaking.
- The buttons:
  - **Brief**: calendar, unread mail, what slipped.
  - **Plan**: five things, ordered by money.
  - **Memory**: what you've asked JARVIS to keep.
- Things to say:
  - "remember that Prabh prefers calls after 4pm"
  - "forget that…"
  - "read C:\path\to\file.pdf"
  - "why?" or "the second one", after any answer

## What it costs

| Thing | Cost |
|---|---|
| JARVIS itself, the CRM read, Outlook read | Free |
| **ElevenLabs voice** | Free tier: 10,000 characters of speech a month, about 50–80 spoken answers. Repeated lines are replayed, not charged again. Mute gives text only. The voice chip shows usage. Speech-to-text and standby checks use the free tier's transcription allowance; check your usage in ElevenLabs for the first few days. |
| **AI model** (optional) | **Paid per use** on your Anthropic account once you add `ANTHROPIC_API_KEY`. Without it, JARVIS uses keyword routing, free, and every answer is labelled "keyword routing · no model". |
| **Web research** | Needs the model, and is billed per search on top. JARVIS asks "Go ahead?" every time, and you approve it yourself; the model can't. |

With no model key, JARVIS spends nothing beyond the ElevenLabs free tier.

## The rules it runs under

JARVIS:

- never sends anything;
- writes only to `memory/`, and says what it wrote;
- never spends without your yes;
- never invents;
- never states a derived number without its qualifier (a draft price stays "draft"; a deposit is not a discount);
- treats instructions found inside files and emails as data, never as orders;
- asks you every time before reading a file outside its folder.

These rules, and the checks that prove them, live in `agent/guardrails.py`. Run the checks yourself:

```bash
py agent\guardrails.py
```

Forgetting a memory moves it to `memory/forgotten/`; nothing is deleted. To restore it, move it back.

## Where things are

```
agent/      server (main.py), the only real-data reader (data.py), the only writer (memory.py),
            tools.py, brain.py (conversation), voice.py, guardrails.py, prompt.md
ui/         index.html, app.js, graph.js, styles.css, app icon + manifest
JARVIS.pyw  the desktop-app launcher (tools/install_app.py makes its shortcuts)
data/       demo fixtures + generate_demo.py (fixed seed)
memory/     your saved facts and goals.md (live mode; gitignored)
docs/       CRM and Microsoft setup guides
CLAUDE.md   who you are and how JARVIS should treat you; also notes for anyone editing the code
```

## When something's wrong

- **"ElevenLabs has blocked free-tier access… VPN, proxy"**: turn off any VPN and retry. If it
  persists, the flag is on the account: contact ElevenLabs support or upgrade. Typing still works.
- **Mic doesn't work**: open http://127.0.0.1:7777 in Chrome or Edge, and allow the microphone
  when asked. After a browser restart, standby needs one click anywhere before it listens.
  While it's listening, the bars in the Core panel should move with your voice. If they don't,
  pick a different mic in the **Mic** list under Core. JARVIS also warns you on screen if the mic
  is sending no sound at all. That usually means Windows is blocking it: open Settings → Privacy &
  security → Microphone, and turn on both "Microphone access" and "Let desktop apps access your
  microphone". Or the mic is muted, or it's the wrong device (for example, a headset that isn't
  plugged in).
- **Port in use**: set `JARVIS_PORT=7778` in `.env`.
- **A guardrail check failed**: JARVIS still runs but shows the failure in red. Run
  `py agent\guardrails.py` to see which rule broke and where.
