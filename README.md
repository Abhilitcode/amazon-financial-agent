<h1 align="center">💰 Smart Finance Hub: Agentic Financial Planning and Simulation Platform</h1>

<p align="center">
  <b>An AI financial planning assistant that answers <i>“Can I afford this?”</i> with exact, month-by-month projections.</b><br />
  Conversational agent · 10 MCP financial tools · deterministic Python engine · secure multi-user accounts · live on AWS
</p>

<p align="center">
  Built for the <b>Sarvam Year-End Hackathon 2026</b>: an agentic financial planning platform that uses conversational AI and deterministic simulations to help people assess affordability, compare what-if scenarios and protect savings goals.
</p>

<p align="center">
  <a href="https://smart-finance-hub.duckdns.org"><img src="https://img.shields.io/badge/LIVE%20DEMO-Try%20the%20app-8B5CF6?style=for-the-badge&labelColor=0D1117" alt="Live demo" /></a>
  <img src="https://img.shields.io/badge/backend%20tests-967%20passing-22C55E?style=for-the-badge&labelColor=0D1117" alt="967 backend tests passing" />
  <img src="https://img.shields.io/badge/agent%20eval-28%2F30-3B82F6?style=for-the-badge&labelColor=0D1117" alt="Agent evaluation 28 of 30" />
  <a href="AWS_DEPLOYMENT_GUIDE.md"><img src="https://img.shields.io/badge/AWS-EC2%20%C2%B7%20HTTPS-22D3EE?style=for-the-badge&labelColor=0D1117" alt="Deployed on AWS EC2 with HTTPS" /></a>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.13-3776AB?logo=python&logoColor=white" alt="Python 3.13" />
  <img src="https://img.shields.io/badge/OpenAI-Agent-412991" alt="OpenAI agent" />
  <img src="https://img.shields.io/badge/MCP-10%20tools-6E56CF" alt="MCP" />
  <img src="https://img.shields.io/badge/React-Vite-61DAFB?logo=react&logoColor=white" alt="React and Vite" />
  <img src="https://img.shields.io/badge/Streamlit-UI-FF4B4B?logo=streamlit&logoColor=white" alt="Streamlit" />
  <img src="https://img.shields.io/badge/FastAPI-REST-009688?logo=fastapi&logoColor=white" alt="FastAPI" />
  <img src="https://img.shields.io/badge/Supabase-Auth%20%2B%20RLS-3FCF8E?logo=supabase&logoColor=white" alt="Supabase" />
  <img src="https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white" alt="Docker Compose" />
</p>

> **Being developed for the Sarvam Year-End Hackathon 2026.** **Smart Finance Hub**, our Agentic Financial Planning and Simulation Platform, lets people explore money decisions by typing or speaking. Voice input uses Sarvam AI's **Saaras** speech-to-text, and spoken replies use its **Bulbul** text-to-speech. Both support seven languages: English, Hindi, Hinglish, Marathi, Gujarati, Odia and Kannada. Users review each transcript before it is sent to the assistant.

> **Deployment status:** this repository contains a new **React + FastAPI** version that runs locally and is **not deployed yet**. The live demo still serves the older **Streamlit** version, without the React interface or the newer API endpoints.

---

## At a glance

| | |
|---|---|
| **The challenge** | Everyday money decisions such as a new EMI, a large purchase or a rent increase change future savings in ways that are hard to see in advance. |
| **The solution** | A conversational assistant: users ask in plain English or by voice, an OpenAI agent picks the right financial tool, and a deterministic Python engine calculates the result. |
| **The impact** | Clear, repeatable answers to *“Can I afford this?”*, side-by-side scenario comparisons, and the largest monthly commitment that still protects savings goals, with each user's data kept private. |

## The Challenge

People regularly make financial commitments whose effect plays out over months: a car EMI, a laptop purchase, a salary change, a rent increase. Seeing that effect usually means building a spreadsheet by hand, and general-purpose chatbots are not designed to produce exact, repeatable numbers for a person's own budget.

The goal of this project was to make that planning **conversational, exact and private**: ask a question in everyday language and get a precise, month-by-month answer based on your own saved profile.

## The Solution

1. **Set up a profile once.** Income, savings, expenses (fixed, essential, flexible, other), a monthly savings goal and a minimum emergency buffer.
2. **Ask in plain English or by voice.** For example: *“Compare my current plan with a scenario adding a ₹10,000 monthly car EMI for 12 months.”*
3. **The agent chooses the right tool.** An OpenAI-powered agent selects one of **10 MCP tools**, such as simulate, compare or find the affordable limit, and asks a clarifying question when details are missing.
4. **The engine does the math.** Every calculation runs in deterministic Python code, so the same inputs always produce the same numbers.
5. **The answer comes back explained.** The agent summarises the projection in plain language, and a **Listen** button can read it aloud.

Each user signs in with their own account (Supabase Auth), and database-level Row Level Security keeps every profile, expense, event and conversation private to its owner.

## The Impact

- **Confident decisions:** see how a commitment affects cash flow and savings month by month before making it.
- **Faster comparisons:** evaluate several options against the current plan in a single request.
- **Safe limits:** find the largest additional monthly commitment that still meets the savings goal and keeps the emergency buffer intact.
- **Trustworthy numbers:** calculations come from tested Python code, and the AI explains the results.
- **Private by design:** every user's financial data is isolated at the database level.

### Proof points

| Metric | Result |
|---|---|
| Automated backend tests | **967 passed, 13 skipped** (`pytest tests`), including two-user security tests |
| Automated frontend tests | **32 passed** (`npm test`) |
| Manual multilingual evaluation | **70 cases approved** across seven languages ([details](evaluation/README.md)) |
| Database security | **16 Row Level Security policies** across 4 user-data tables |
| Agent capabilities | **10 MCP financial tools** |
| Agent evaluation | **28/30 (93.3%)** on a 30-case evaluation dataset of recorded agent traces |
| Deployment | Streamlit version **live** on AWS EC2 with Docker Compose, Nginx and HTTPS; React version not deployed yet |

## Try It

**[Open the live application](https://smart-finance-hub.duckdns.org)**: create an account, confirm your email, set up a profile and start asking questions.

Example requests:

- *“Show me my current financial profile.”*
- *“Hypothetically simulate a ₹10,000 monthly car EMI for 12 months starting month 1; don't save it.”*
- *“Save a one-time laptop purchase of ₹90,000 in my current financial plan, starting in month 3.”*
- *“Compare two options against my current plan: a ₹5,000 monthly expense for 12 months, and a ₹7,000 monthly expense for 6 months.”*
- *“What is the largest additional monthly commitment I can afford for 24 months while keeping my minimum savings buffer?”*

> The live application is a public demo instance of the older Streamlit version. AI requests run on the project owner's OpenAI API key, so please use it considerately.

## Features

### Accounts and private data
- Sign up and log in with email and password (Supabase Auth), with email confirmation before the first login.
- Each signed-in user has their own financial profile, expenses, saved events and conversation context, stored in Supabase PostgreSQL.
- Row Level Security (RLS) ensures each user can only read and change their own data.
- New users start with a fresh, empty profile.

### Conversational financial assistant
- Ask financial questions and make requests in natural language.
- An OpenAI-powered agent interprets each request and selects the relevant financial tools.
- Conversation context is maintained through OpenAI response IDs.

### Financial profile and expense management
- Create, view and update a financial profile with income, savings, expenses, a savings goal and a minimum savings buffer.
- Organise expenses into fixed, essential, flexible and other categories.

### Financial events and simulations
- Add, update and remove planned financial events.
- Model recurring expenses, one-time expenses, and income or percentage changes.
- Simulate the saved scenario, or explore a hypothetical scenario without saving it.
- Project monthly cash flow and savings over a chosen time horizon.

### Scenario comparison and affordability
- Compare alternative scenarios over a chosen period.
- Estimate the affordable additional monthly commitment while honouring the savings goal and minimum buffer.
- Explore changes such as a new EMI, a large purchase, a salary change or a rent increase.

### Voice interaction
- **Speak a request.** Sarvam Saaras (`saaras:v4`) transcribes recordings of up to 30 seconds. Users check, edit or cancel the transcript before anything is sent to the assistant.
- **Listen to a reply.** Sarvam Bulbul (`bulbul:v4-flash`) creates the audio only when the user clicks **Listen**, with Pause, Resume and Stop controls. Only one reply plays at a time.
- **Replay without another request.** Audio is kept for each reply and language until the chat is cleared or the user logs out.

| Voice language | Language code | Speaking pace |
|---|---|---|
| English | `en-IN` | 1.2 |
| Hindi | `hi-IN` | 1.0 |
| Hinglish | `hi-IN` | 1.0 |
| Marathi | `mr-IN` | 1.0 |
| Gujarati | `gu-IN` | 1.0 |
| Odia | `od-IN` | 1.0 |
| Kannada | `kn-IN` | 1.0 |

**Current status and limits**
- Voice input and spoken replies have been evaluated manually in all seven languages, with 70 approved cases. See [Manual multilingual evaluation](#manual-multilingual-evaluation).
- In the React interface (`frontend/`), choosing **Hinglish** also makes the assistant write its answers in Hinglish. For the other languages, the choice sets speech recognition and the reading voice; it does not translate answers. The assistant normally answers in the language of the question.
- Replies longer than 2,500 characters are not read aloud.
- Recordings, and the text of replies the user chooses to hear, are sent to Sarvam AI for processing.

## Architecture

This is the current code in the repository. It runs locally; see [Deployment](#deployment) for what is live.

```text
   +------------------------+
   |  React + Vite frontend |
   |  Login, profile, chat, |
   |  voice                 |
   +-----------+------------+
               | /api + access token
               v
   +------------------------+        +------------------------+
   |    FastAPI backend     |        |  Streamlit interface   |
   |  Token check, profile, |        |  (older, still works)  |
   |  chat and speech       |        |                        |
   +-----------+------------+        +-----------+------------+
               |                                 |
               +----------------+----------------+
                                |
              +-----------------+-----------------+
              v                                   v
   +------------------------+        +------------------------+
   |      OpenAI agent      |        |       Sarvam AI        |
   |  GPT-6.1 Terra         |        |  Saaras: speech to text|
   +-----------+------------+        |  Bulbul: text to speech|
               v                     +------------------------+
   +------------------------+
   |   10 MCP tools         |
   |   (same process)       |
   +-----+------------+-----+
         v            v
   +------------+  +------------------------+
   | Financial  |  | Supabase PostgreSQL    |
   | engine     |  | Per-user data with RLS |
   +------------+  +------------------------+
```

- **React + Vite frontend:** signs users in with Supabase Auth, then sends every other request to FastAPI. It never receives the OpenAI or Sarvam keys.
- **FastAPI backend:** verifies the user's access token, then handles the profile, chat and speech requests.
- **Agent and MCP tools:** the OpenAI agent chooses from 10 financial tools. The MCP server runs inside the Python process, not as a separate network service.
- **Financial engine:** plain Python code does every calculation.
- **Streamlit interface:** the earlier interface. It uses the same agent, engine and speech code directly, without going through FastAPI.

### Authentication and per-user data

```text
Browser ──login──▶ Supabase Auth ──verified session / access token──▶ FastAPI or Streamlit
                                                                          │
                          one repository per request, for the verified user only
                                                                          ▼
                       MCP tools ──▶ Supabase PostgreSQL (RLS: auth.uid() = user_id)
```

- The React and Streamlit pages require login. Every API endpoint that uses financial data or calls OpenAI or Sarvam requires a valid access token.
- The server takes the user's identity only from the verified Supabase session or token. It never accepts a user ID from the browser, the API caller or the AI model, and no MCP tool has a `user_id` parameter.
- Database calls use the Supabase **publishable** key together with the user's own access token, so RLS applies to every query. The application never uses the service-role key.
- User data is never kept in shared global variables.

## Technology Stack

- **Python 3.13**: application logic, financial calculations and simulation.
- **React 19** and **Vite 8**: current web frontend, in plain JavaScript and CSS.
- **Streamlit**: the earlier web interface, still available.
- **FastAPI** and **Uvicorn**: REST API layer and ASGI server.
- **OpenAI API (GPT-6.1 Terra)**: natural-language understanding and agent-driven tool use.
- **Sarvam AI (Saaras and Bulbul)**: speech-to-text and text-to-speech for Indian languages.
- **MCP Python SDK**: structured access to the financial tools.
- **Supabase Auth and PostgreSQL**: email-and-password login and per-user data storage with Row Level Security.
- **Pydantic**: API request and response validation.
- **Pandas**: profile and expense-table handling.
- **Pytest**: automated unit, API, security and application tests.
- **Vitest** and **React Testing Library**: automated frontend tests.
- **Docker** and **Docker Compose**: containerised Streamlit and FastAPI services.
- **AWS EC2, Nginx, Let's Encrypt**: production hosting, reverse proxy and HTTPS.
- **Git and GitHub**: version control and source hosting.

## MCP Financial Tools

| Tool | Purpose |
|---|---|
| `get_profile` | Retrieve the current financial profile |
| `set_profile` | Create or replace the financial profile |
| `add_expense` | Add an expense to the profile |
| `add_event` | Save a planned financial event |
| `update_event` | Update an existing event |
| `remove_event` | Remove a saved event |
| `simulate_current_scenario` | Simulate the saved financial scenario |
| `simulate` | Simulate a hypothetical scenario |
| `compare` | Compare alternative scenarios |
| `find_limit` | Estimate an affordable additional monthly commitment |

## FastAPI

The FastAPI application is defined in `api/main.py`.

| Method | Endpoint | Authentication | Purpose |
|---|---|---|---|
| `GET` | `/health` | Public | Health check |
| `POST` | `/chat` | Required | Send a message to the financial agent |
| `GET` | `/profile` | Required | Read the user's financial profile |
| `PUT` | `/profile` | Required | Replace the user's financial profile |
| `GET` | `/speech/languages` | Public | List the seven supported languages |
| `POST` | `/speech/transcribe` | Required | Turn a voice recording into text (Saaras) |
| `POST` | `/speech/speak` | Required | Turn text into speech (Bulbul) |

The older live deployment has only `/health` and `/chat`, and its `/chat` does not accept `language`.

Protected endpoints use a Supabase access token for a signed-in user:

```http
Authorization: Bearer YOUR_SUPABASE_ACCESS_TOKEN
```

The server verifies the token's signature and expiry with Supabase and checks its issuer, audience and role before running any request.

### `POST /chat`

```json
{
  "message": "Can I afford a car EMI of 12000 per month?",
  "new_conversation": false,
  "language": "English"
}
```

| Field | Type | Required | Rules and behaviour |
|---|---|---|---|
| `message` | string | Yes | At least one character. |
| `new_conversation` | boolean | No, default `false` | `true` starts a new conversation instead of continuing the saved one. Must be a real JSON boolean, not text or a number. |
| `language` | string or `null` | No, default `null` | Exactly one of `English`, `Hindi`, `Hinglish`, `Marathi`, `Gujarati`, `Odia` or `Kannada` (case-sensitive). |

- `Hinglish` adds instructions that make the agent answer in Hinglish. The other values, `null` or leaving the field out add nothing, and the agent normally answers in the language of the message.
- Any other field is rejected with `422`. The server stores and manages the conversation ID for each user.

The response contains the agent's `answer` and a `response_id`, which can be `null`.

### Profile and speech requests

- **`GET /profile`** returns `monthly_salary`, `other_income`, `current_savings`, `monthly_savings_goal`, `minimum_buffer`, and four expense groups: `fixed_expenses`, `essential_expenses`, `flexible_expenses` and `other_expenses`. Each group maps expense names to amounts.
- **`PUT /profile`** takes `profile` (the new values) and `loaded_profile` (the values the form started from), both in that format. If the saved profile has changed in the meantime, nothing is overwritten and the answer is `409`.
- **`POST /speech/transcribe?language=Marathi`** takes a WAV recording as the raw request body, up to 5 MB and 30 seconds. It returns `{"text": "..."}`.
- **`POST /speech/speak`** takes `text` (up to 2,500 characters) and `language`. It returns a WAV file.

### Status codes

| Status | Meaning |
|---|---|
| `200` | Success |
| `401` | Authentication required (missing, invalid or expired token) |
| `403` | Access not permitted by the database |
| `409` | The saved profile changed after it was loaded (`PUT /profile`) |
| `413` | Recording larger than 5 MB (`/speech/transcribe`) |
| `422` | Invalid request, or a voice request that could not be completed |
| `500` | Unexpected server error, or missing server settings |
| `503` | Supabase temporarily unavailable |

Interactive API documentation (when running locally):

- Swagger UI: [http://localhost:8000/docs](http://localhost:8000/docs)
- OpenAPI schema: [http://localhost:8000/openapi.json](http://localhost:8000/openapi.json)
- Health check: [http://localhost:8000/health](http://localhost:8000/health)

## Project Structure

```text
amazon-financial-agent/
├── frontend/                      # React + Vite frontend
│   ├── src/
│   │   ├── App.jsx                # Page layout and navigation
│   │   ├── LoginPage.jsx          # Login and sign-up
│   │   ├── ProfilePage.jsx        # Financial profile form
│   │   ├── AssistantPage.jsx      # Chat, voice and language choice
│   │   ├── api.js                 # Requests to FastAPI
│   │   └── supabase.js            # Supabase login client
│   ├── tests/                     # Frontend tests
│   ├── package.json
│   └── vite.config.js             # Build settings and local /api proxy
├── app.py                         # Streamlit: profile setup
├── pages/
│   └── 2_AI_Financial_Assistant.py  # Streamlit: AI assistant chat
├── streamlit_auth.py              # Streamlit: login, sign-up and sessions
├── speech_player.py               # Streamlit: Listen, Pause, Resume, Stop
├── api/
│   ├── main.py                    # FastAPI app and all endpoints
│   └── auth.py                    # Access-token verification
├── src/
│   └── engine/
│       ├── llm_agent.py           # OpenAI agent and tool routing
│       ├── speech.py              # Sarvam speech to text and text to speech
│       ├── mcp_server.py          # The 10 MCP financial tools
│       ├── repository.py          # Per-user storage layer
│       ├── supabase_repository.py # Per-user Supabase storage
│       ├── supabase_config.py     # Supabase connection settings
│       ├── models.py              # Profile, expense and event models
│       ├── calculations.py        # Core financial calculations
│       ├── simulation.py          # Month-by-month projections
│       ├── comparison.py          # Scenario comparison
│       ├── find_limit.py          # Affordable-commitment search
│       └── summary.py             # Result summaries
├── supabase/
│   ├── schema.sql                 # Tables and Row Level Security policies
│   └── replace_profile_function.sql
├── tests/                         # Unit, API, security and evaluation tests
│   └── evaluation_cases_30.json   # 30-case agent evaluation dataset
├── evaluation/                    # Manual multilingual voice evaluation (70 cases)
├── evaluation_runner.py           # Scores recorded agent traces
├── evaluation_traces.jsonl
├── AWS_DEPLOYMENT_GUIDE.md
├── requirements.txt
├── Dockerfile
├── compose.yaml
└── .dockerignore
```

## Run Locally

You need Python 3.13. For the React frontend you also need Node.js 22.12 or newer.

### 1. Clone the repository

```bash
git clone https://github.com/Abhilitcode/amazon-financial-agent.git
cd amazon-financial-agent
```

### 2. Create and activate a virtual environment

For example, on Ubuntu / WSL:

```bash
python3 -m venv .venv
source .venv/bin/activate
```

### 3. Install dependencies

```bash
python -m pip install --upgrade pip
pip install -r requirements.txt
pip install pytest
```

### 4. Set up Supabase

1. Create a Supabase project.
2. In the SQL Editor, run `supabase/schema.sql`, then `supabase/replace_profile_function.sql`. Together they create the tables, Row Level Security policies and the profile-saving function.
3. Under Authentication, enable email-and-password sign-in. Keep **Confirm email** turned on, and set the minimum password length to **8** (the app checks the same length).
4. Set the Site URL and redirect URLs to the address where the app runs (for local testing, `http://localhost:5173` for React or `http://localhost:8501` for Streamlit).

### 5. Configure environment variables

Create a local `.env` file in the project root:

```env
OPENAI_API_KEY=YOUR_OPENAI_API_KEY
SUPABASE_URL=https://YOUR_PROJECT_REF.supabase.co
SUPABASE_PUBLISHABLE_KEY=YOUR_SUPABASE_PUBLISHABLE_KEY
SARVAM_API_KEY=YOUR_SARVAM_API_KEY
```

| Variable | Used by | Needed for |
|---|---|---|
| `OPENAI_API_KEY` | Python only | The assistant; the backend does not start without it |
| `SUPABASE_URL` | Python and React | Login and user data |
| `SUPABASE_PUBLISHABLE_KEY` | Python and React | Login and user data |
| `SARVAM_API_KEY` | Python only | Voice input and spoken replies; typed chat works without it |

React reads only the two Supabase settings from this same file. They are built into the public web page, so never use a secret key there.

Use the **publishable** key (`sb_publishable_...`) or the legacy `anon` key; the application accepts only these low-privilege keys.

Keep `.env` private and out of version control.

### 6. Start the FastAPI backend

With the virtual environment active, from the project root:

```bash
uvicorn api.main:app --host 127.0.0.1 --port 8000
```

Open [http://localhost:8000/docs](http://localhost:8000/docs) to explore and test the API.

### 7. Start the React frontend

In a second terminal:

```bash
cd frontend
npm install
npm run dev
```

Open [http://localhost:5173](http://localhost:5173), sign up, confirm your email, then log in. During development, Vite passes requests starting with `/api` to FastAPI on port 8000. On Windows PowerShell, use `npm.cmd` if `npm` is blocked.

`npm run build` creates the production files in `frontend/dist/`.

### 8. Optional: start the Streamlit interface

It does not need FastAPI or React:

```bash
streamlit run app.py
```

Open [http://localhost:8501](http://localhost:8501).

## Run with Docker Compose

Install Docker and the Docker Compose plugin, then create the root `.env` file with `OPENAI_API_KEY`, `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY` and, for voice features, `SARVAM_API_KEY` (see step 5 above).

Docker Compose runs FastAPI and the Streamlit interface. **It does not include the React frontend yet**; start that separately as in step 7 above.

Both services are published on `127.0.0.1`, so they are reached from the same machine or through a reverse proxy such as Nginx.

Build the images and start both services:

```bash
docker compose up --build -d
```

| Service | Container | Local URL |
|---|---|---|
| Streamlit | `financial-agent-streamlit` | [http://localhost:8501](http://localhost:8501) |
| FastAPI | `financial-agent-api` | [http://localhost:8000/docs](http://localhost:8000/docs) |

Useful Docker Compose commands:

```bash
# Start existing services in the background
docker compose up -d

# Rebuild images after code, dependency, or Dockerfile changes
docker compose up --build -d

# Check service/container status
docker compose ps

# Follow service logs
docker compose logs -f

# Stop and remove the Compose containers and network
docker compose down
```

The Dockerfile builds the Python application image. The Compose file defines separate Streamlit and FastAPI services, each with its own startup command and port. The root `.env` file is passed to the containers through Compose and kept out of the Docker build context by `.dockerignore`.

## Deployment

| Version | Status |
|---|---|
| Streamlit interface + FastAPI (`/health`, `/chat`) | **Live** at [smart-finance-hub.duckdns.org](https://smart-finance-hub.duckdns.org) |
| React frontend + current FastAPI backend | **Runs locally; not deployed yet** |

The live Streamlit version runs on an **AWS EC2 Ubuntu** instance with Docker Compose. **Nginx** serves as the reverse proxy for the Streamlit frontend and the FastAPI service, the custom domain is configured through **DuckDNS**, and **HTTPS** is provided by Let's Encrypt and Certbot.

The [AWS Deployment Guide](AWS_DEPLOYMENT_GUIDE.md) walks through the setup of the live Streamlit version: EC2 provisioning, Docker, Nginx, DNS, HTTPS and useful operational commands.

## Testing and Evaluation

### Automated tests

Run the backend tests from the repository root:

```bash
python -m pytest tests -q
```

Latest backend run: **967 passed, 13 skipped**. The 13 skipped tests are the optional live Supabase tests described below.

Run the frontend tests from the `frontend/` folder (setup is in the [frontend README](frontend/README.md)):

```bash
npm test
```

Latest frontend run: **32 passed**. These tests use a fake server, with no real login, OpenAI or Sarvam calls.

The authentication and per-user data tests run fully offline, with Supabase and OpenAI replaced by local fakes. They include two-user security tests (confirming that one user's token can never read or change another user's data) and checks for missing, invalid, expired and tampered tokens.

The voice tests never call Sarvam. `tests/test_speech_player.py` runs the playback buttons in headless Chrome or Edge, and is skipped if neither is installed.

`tests/test_supabase_live.py` contains optional tests against a real Supabase project. They run when `RUN_LIVE_SUPABASE_TESTS=1` is set and a local `.env.test` file holds the two test accounts; `.env.test` stays out of Git and Docker images.

### Manual multilingual evaluation

The [`evaluation/`](evaluation/README.md) folder documents the completed manual evaluation of voice input and spoken replies: **70 approved cases**, with five Sarvam Saaras speech-to-text and five Sarvam Bulbul text-to-speech cases in each of the seven languages.

This is separate from the automated tests above, which never call Sarvam and do not measure transcription or speech quality. The sentences in the folder are representative examples written for documentation, not transcripts of the original test sessions.

### Agent evaluation

A 30-case evaluation dataset and scoring script check recorded agent traces for correct tool selection, clarification behaviour, required arguments, and whether a request should leave saved data unchanged.

```bash
python evaluation_runner.py --dataset tests/evaluation_cases_30.json --traces evaluation_traces.jsonl
```

Result: **28/30 (93.3%)** on the recorded traces. Two event-saving scenarios, a recurring car EMI and a one-time laptop purchase, were also verified end to end in the Streamlit application.

## How It Works

1. The user signs in, then sets up a financial profile or sends a request in the React or Streamlit interface. React sends it through FastAPI. The server verifies the user's identity with Supabase and opens that user's own data.
2. The agent interprets the request and decides whether to ask a clarifying question or call a financial tool.
3. The MCP tool layer connects the agent to structured financial operations.
4. The Python engine validates and processes the profile, expenses and financial events.
5. The simulation and comparison modules calculate projected cash flow and savings.
6. The agent returns a clear explanation of the result.

## Disclaimer

This application provides illustrative financial simulations for educational and planning purposes. It does not provide professional financial, investment, lending or tax advice. Please verify assumptions and consult a qualified professional before making significant financial decisions.

## License

This project is licensed under the MIT License. See the [`LICENSE`](LICENSE) file for details.
