<p align="center">
  <img src="assets/Screenshot 2027-01-01 214930.png" width="100%">
</p>


# Extensa Studio

A chat app for the [Extensa](https://github.com/dialectmaterial/extensa) inference engine that runs on your own computer. You chat with your local model in the browser, and the app records how fast and how much it generates.

## Features
- **Chat:** streaming replies, Markdown and code highlighting, stop, regenerate, edit and resend
- **History:** search, rename, pin and delete conversations, saved on your PC
- **Performance:** tokens per second, time to first token, response time and token counts
- **Hardware:** NVIDIA GPU usage, VRAM, temperature and system RAM
- **Analytics:** per-chat and monthly charts, activity heatmap
- **Gamification:** XP, levels, achievements and monthly goals
- **Your data:** backup, restore, and JSON or CSV export

## Requirements
- Windows 11
- Python 3.10 or newer
- A running Extensa server (default `http://127.0.0.1:8087`)

## First-time setup
You only need to do this once.

1. Install Python 3.10 or newer. During installation, tick **Add python.exe to PATH**.
2. Download this project and unzip it.
3. **Start your Extensa server** and leave its window open. If you haven't set it up yet, follow the [Extensa instructions](https://github.com/dialectmaterial/extensa).
4. If your Extensa server uses an API key, make a copy of `.env.example`, name it `.env`, and put your key after `EXTENSA_API_KEY=`.
5. Double-click `VERIFY_EXTENSA.bat` to check that the app can reach Extensa.
6. Double-click `START_EXTENSA_STUDIO.bat`.

## Everyday use
After the first setup, you only need two steps:

1. **Start your Extensa server** and leave its window open.
2. Double-click `START_EXTENSA_STUDIO.bat`.

Your browser opens at `http://127.0.0.1:8787`, and you can start chatting.

> **Important:** Extensa Studio does not start Extensa for you. Always start the Extensa server first.

## Privacy
The app listens only on your computer. Chats and statistics are stored locally in `data/studio.db`.

## Built with
Python (Starlette, Uvicorn, HTTPX), SQLite, plain JavaScript and Chart.js.

## Status
Early version. Automated tests run against a simulated Extensa server.

This is an independent project and is not affiliated with Extensa.
