![SAAI — تعلم الذكاء الاصطناعي بالتطبيق](https://i.imgur.com/YHRhgqv.png)

**English** | [العربية](README.ar.md)

# Day 3 implementation

This repository contains two independent teaching projects:

| Project | Purpose | Start here |
|---|---|---|
| AI Maintenance Assistant | Instructor case study. Follow its own setup and verification instructions. | [Maintenance guide](ai-maintenance-assistant/README.md) |
| FURSAH — فرصة | Opportunity search: a FastAPI backend, a React frontend, the API contract between them and a fictional training dataset. | [FURSAH guide](fursah-starter/README.md) |

## Start with FURSAH

Follow the [FURSAH guide](fursah-starter/README.md) in order: start the backend, start the frontend, then read how the data was prepared. The package holds 1,000 fictional raw announcements, the interface and a backend that answers searches from those announcements. It needs an `OPENROUTER_API_KEY` in `backend/.env`; without one, searches return an error instead of a guess.

Each project has separate configuration and dependencies. Run commands from the directory named in its guide. The Day 4 evaluation exercises are in [fursah-starter/day4](fursah-starter/day4/README.md).
