# IRIS

Smart Glasses for Networking and Proactive Outreach

## Quick Start

### Frontend
```bash
npx serve frontend
# open http://localhost:3000
```

### Backend
```bash
cd backend
cp .env.example .env        # add your OPENAI_API_KEY and EXA_API_KEY
pip install -r requirements.txt
uvicorn main:app --reload --port 8000
```

### Both at once
```bash
chmod +x start.sh && ./start.sh
```

## .env Setup

Copy `backend/.env.example` to `backend/.env` and set:

```bash
OPENAI_API_KEY=your_openai_key_here
EXA_API_KEY=your_exa_key_here
```

## Branch Structure

| Branch | Scope |
|--------|-------|
| `feat/frontend` | `frontend/` — face-api, overlay, speech, state |
| `feat/backend` | `backend/` — FastAPI, Gemini, knowledge graph |
