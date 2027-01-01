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

## Quick start
1. Start Extensa.
2. If Extensa uses an API key, copy `.env.example` to `.env` and add your key.
3. Run `VERIFY_EXTENSA.bat` to check the connection.
4. Run `START_EXTENSA_STUDIO.bat`.
5. The app opens at `http://127.0.0.1:8787`.

## Privacy
The app listens only on your computer. Chats and statistics are stored locally in `data/studio.db`.

## Built with
Python (Starlette, Uvicorn, HTTPX), SQLite, plain JavaScript and Chart.js.

## Status
Early version. Automated tests run against a simulated Extensa server.

This is an independent project and is not affiliated with Extensa.
