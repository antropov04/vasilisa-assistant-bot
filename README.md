# Vasilisa — Personal Telegram Assistant Bot

A personal Telegram bot assistant built with Python. Handles daily tasks,
expense tracking, notes, shopping lists, voice input, AI chat, web search,
and translation — all from a single Telegram conversation.

## Features

- **Tasks & Reminders** — create tasks with deadlines; APScheduler sends
  reminders via Telegram at the right time
- **Expense Tracking** — log expenses by text or voice; daily/weekly summaries;
  receipt scanning via OCR (Gemini Vision)
- **Notes & Lists** — freeform notes and structured shopping lists with
  check-off support
- **Voice Input** — transcribe voice messages with OpenAI Whisper (via
  OpenRouter); full intent routing on the transcribed text
- **AI Chat** — conversational assistant powered by Claude Haiku / Sonnet
  (via OpenRouter); long-term memory stored in Qdrant vector database
- **Web Search** — on-demand web search with AI-synthesised answers
- **Translation** — automatic language detection and translation

## Tech Stack

| Component | Technology |
|-----------|-----------|
| Language | Python 3.12 |
| Bot framework | Aiogram v3 |
| Database | PostgreSQL (asyncpg / SQLAlchemy async) |
| Cache / state | Redis |
| Vector store | Qdrant |
| Scheduler | APScheduler |
| LLM gateway | OpenRouter |
| LLM models | Claude Haiku, Claude Sonnet, Gemini (OCR), Whisper (ASR) |
| Storage | S3-compatible (optional, for daily snapshots) |
| Container | Docker Compose |

## AI Attribution

This project uses [OpenRouter](https://openrouter.ai/) as an LLM gateway.
Models in use:
- **Claude Haiku / Sonnet** (Anthropic) — AI chat, intent classification,
  memory summarisation
- **Gemini** (Google) — receipt OCR
- **Whisper** (OpenAI) — voice transcription

## Setup

```bash
# 1. Clone
git clone https://github.com/<your-username>/assistant-bot.git
cd assistant-bot

# 2. Configure environment
cp .env.example .env
# Edit .env — fill in BOT_TOKEN, ALLOWED_USER_IDS, OPENROUTER_KEY_<id>,
# POSTGRES_URL, REDIS_URL, QDRANT_URL and optional S3 credentials

# 3. Start infrastructure
docker-compose up -d

# 4. Run the bot
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python3 main.py
```

> **Note:** PostgreSQL and Redis can be run via `docker-compose.yml` included
> in the repo. Qdrant also has an official Docker image — see
> [qdrant.tech/documentation](https://qdrant.tech/documentation/).

## Project Structure

```
.
├── config.py              # env-based configuration
├── main.py                # bot entry point
├── handlers/              # Aiogram message & callback handlers
├── services/              # business logic (AI, finance, notes, tasks, search)
├── db/                    # SQLAlchemy models & async session
├── scheduler/             # APScheduler jobs
├── security/              # rate-limiting middleware
├── storage/               # S3 snapshot helpers
└── tests/                 # pytest tests
```

## License

MIT — see [LICENSE](LICENSE).
