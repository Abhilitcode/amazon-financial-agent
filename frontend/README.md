# Frontend (React + Vite)

The screens for the financial app. They talk to the existing FastAPI backend.

## Run locally

You need Node.js 22 or newer. Open two terminals in the project folder (PowerShell).

Terminal 1, the backend:

```powershell
.\.amazon_env\Scripts\python.exe -m uvicorn api.main:app --port 8000
```

Terminal 2, the frontend:

```powershell
cd frontend
npm.cmd install
npm.cmd run dev
```

Then open http://localhost:5173.

`npm.cmd install` is needed only the first time. (`npm.cmd` avoids the PowerShell "running scripts is disabled" error.)

## Tests

```powershell
npm.cmd test
```

The tests use a fake server: no real login, OpenAI or Sarvam calls.

## Settings

The Supabase URL and public key are read from `.env` in the project folder. Everything in the frontend is visible to visitors, so never add secret keys here.
