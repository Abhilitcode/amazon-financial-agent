# Agentic Financial Planning and Simulation Platform

**Smart Finance Hub** is the web app of this project. It answers questions like *"Can I afford this EMI?"* using your own income, expenses and savings goals. You can type or speak, in seven languages.

[![Live app](https://img.shields.io/badge/Live_app-Open-0b6b57)](https://smart-finance-hub.duckdns.org/)
[![Backend tests](https://img.shields.io/badge/backend_tests-967_passed-22C55E)](#testing)
[![Frontend tests](https://img.shields.io/badge/frontend_tests-32_passed-22C55E)](#testing)

**Contents:** [Introduction](#introduction) · [Live application](#live-application) · [Key features](#key-features) · [Architecture](#technology-and-architecture) · [Sarvam AI](#sarvam-ai-integration) · [Run locally](#run-the-project-locally) · [Environment variables](#environment-variables-and-api-keys) · [Database](#database-and-authentication) · [Deployment](#deployment) · [Testing](#testing) · [Project structure](#project-structure)

## Introduction

**The problem.** A new EMI, a rent increase or a big purchase affects your savings for months. Working that out usually means building a spreadsheet.

**The solution.** You save your financial details once, then ask questions in everyday language. An AI assistant understands the question and picks the right financial tool. Python code does the calculation, and the assistant explains the result.

> **Example:** you earn ₹60,000 a month, spend ₹35,000 and want to save ₹10,000. You have ₹1,00,000 in savings and never want to go below ₹50,000. The largest new monthly payment you can take on is **₹15,000**.

**Who it is for.** Anyone who manages a monthly budget and wants to check a money decision before making it, including people who prefer to speak an Indian language.

"Agentic" means that the AI can choose and use tools, not only write text. The projections come from tested Python code, so the same inputs always give the same calculation.

## Live application

**Open the app: <https://smart-finance-hub.duckdns.org/>**

It runs in a web browser, with nothing to install.

1. **Create an account.** Choose **Create account**, then enter your email and a password of at least 8 characters.
2. **Confirm your email.** Open the link sent to your inbox, then return to the app and log in.
3. **Fill in My Profile.** Enter your income, current savings, monthly expenses, savings goal and emergency money. Press **Save and continue**.
4. **Ask the AI Assistant.** Type a question, pick an example, or press **Speak**.

Things to try:

- *"What is the most I can safely spend on a new monthly payment?"*
- *"What if I pay a loan instalment of ₹8,000 every month for 12 months, starting next month?"*
- *"Compare buying an ₹80,000 laptop next month with paying ₹7,500 a month for 12 months."*
- *"Show how my savings will change over the next 24 months with my saved plan."*

Voice input needs permission to use your microphone. **How to use** in the top bar reopens the welcome guide.

## Key features

| Feature | What it does | Why it is useful |
|---|---|---|
| **Financial profile** | Stores income, savings, a savings goal, emergency money and four groups of expenses: fixed, essential, flexible and other | Answers are based on your own numbers |
| **24-month cash-flow simulation** | Projects income, expenses and savings month by month. 24 months is the default; you can ask for another period | Shows problems before they happen |
| **Find My Limit** | Finds the largest new monthly payment, such as an EMI, that still meets your savings goal and protects your emergency money every month | Gives a clear upper limit |
| **Recurring and one-time events** | Saves future events to your plan: monthly costs, one-time purchases, and changes to income or an expense | Keeps the plan realistic |
| **What-if and comparison** | Tests an idea without saving it, or puts several options side by side | Lets you compare choices safely |
| **AI assistant** | Understands everyday language, uses 10 financial tools and asks when details are missing | No forms or formulas to learn |
| **Multilingual voice** | Turns speech into text and reads answers aloud in seven languages | Easier for people who prefer to speak |

**What the simulation does not include:** interest, inflation and investment returns. Find My Limit gives a monthly amount, not a loan amount or interest rate.

## Technology and architecture

| Part | Technology |
|---|---|
| Web app | [React](https://react.dev/) 19 and [Vite](https://vite.dev/guide/) 8 |
| Backend API | [FastAPI](https://fastapi.tiangolo.com/) on Python 3.13 |
| Financial engine | Plain Python, in `src/engine/` |
| AI assistant | OpenAI [Responses API](https://platform.openai.com/docs/api-reference/responses), model `gpt-6.1-terra` |
| Financial tools | [Model Context Protocol (MCP)](https://modelcontextprotocol.io/) Python SDK |
| Voice | [Sarvam AI](https://docs.sarvam.ai/): Saaras and Bulbul |
| Login and database | [Supabase](https://supabase.com/docs/guides/auth) Auth and PostgreSQL |
| Hosting | AWS EC2 (Ubuntu), Docker Compose, Nginx, DuckDNS and Let's Encrypt |

```mermaid
flowchart TB
    User["User's browser<br/>React app"]
    Nginx["Nginx on AWS EC2<br/>HTTPS"]
    API["FastAPI backend<br/>checks the login token"]
    Agent["AI agent"]
    OpenAI["OpenAI model"]
    MCP["10 MCP tools"]
    Engine["Python financial engine"]
    Auth["Supabase Auth"]
    DB[("Supabase PostgreSQL<br/>Row Level Security")]
    Sarvam["Sarvam AI<br/>Saaras and Bulbul"]

    User -->|"sign up, log in"| Auth
    User -->|"page and /api requests"| Nginx
    Nginx -->|"/api/"| API
    API -->|"verify token"| Auth
    API -->|"profile"| DB
    API -->|"voice"| Sarvam
    API -->|"chat"| Agent
    Agent <-->|"choose tool, explain result"| OpenAI
    Agent --> MCP
    MCP --> Engine
    MCP -->|"this user's data only"| DB
```

**How a question is answered**

1. React sends the question to FastAPI with the user's login token.
2. FastAPI verifies the token and opens only that user's data.
3. The OpenAI model chooses one or more tools. The agent allows up to five rounds of tool use for each question.
4. The tools load the data and run the Python engine.
5. The model explains the result in plain language.

The agent, MCP tools and financial engine all run inside the FastAPI process. MCP is not a separate network service.

<details>
<summary><b>The 10 MCP tools</b></summary>

| Tool | Purpose |
|---|---|
| `get_profile` | Read the financial profile |
| `set_profile` | Replace the whole profile |
| `add_expense` | Add a regular monthly expense |
| `add_event` | Save a future event to the plan |
| `update_event` | Change a saved event |
| `remove_event` | Delete a saved event |
| `simulate_current_scenario` | Project the saved plan |
| `simulate` | Test an idea without saving it |
| `compare` | Compare several scenarios |
| `find_limit` | Find the largest affordable monthly payment |

</details>

<details>
<summary><b>API endpoints</b></summary>

| Method and path | Purpose | Login needed |
|---|---|---|
| `GET /health` | Health check | No |
| `POST /chat` | Ask the assistant | Yes |
| `GET /profile` | Read the profile | Yes |
| `PUT /profile` | Save the profile | Yes |
| `GET /speech/languages` | List the voice languages | No |
| `POST /speech/transcribe` | Speech to text | Yes |
| `POST /speech/speak` | Text to speech | Yes |

On the live site, each path starts with `/api`, for example `/api/health`. When running locally, interactive documentation is at <http://localhost:8000/docs>.

</details>

An earlier **Streamlit** interface is still in the repository (`app.py` and `pages/`). It uses the same engine and database, but the live site serves the React app.

## Sarvam AI integration

**Why Sarvam AI?** Many people find it easier to talk about money in their own language. Sarvam AI provides speech models for Indian languages, so users can speak a question and hear the answer.

| Service | Model | Job in this app |
|---|---|---|
| **Saaras** ([speech to text](https://docs.sarvam.ai/api-reference-docs/speech-to-text/transcribe)) | `saaras:v4` | Turns a spoken question into text |
| **Bulbul** ([text to speech](https://docs.sarvam.ai/api-reference-docs/text-to-speech/convert)) | `bulbul:v4-flash` | Reads an answer aloud |

```mermaid
sequenceDiagram
    actor User
    participant App as React app
    participant API as FastAPI
    participant Sarvam as Sarvam AI
    participant Agent as AI agent

    User->>App: Speaks a question
    App->>API: WAV recording and language
    API->>Sarvam: Saaras speech to text
    Sarvam-->>API: Text
    API-->>App: Text
    User->>App: Checks, edits and sends
    App->>API: Question
    API->>Agent: Question
    Agent-->>API: Answer
    API-->>App: Written answer
    User->>App: Presses Listen
    App->>API: Answer text and language
    API->>Sarvam: Bulbul text to speech
    Sarvam-->>API: WAV audio
    API-->>App: Plays the answer
```

- **You stay in control.** The recognised text is shown first. Nothing goes to the assistant until you press **Send**.
- **Audio is made only on request.** Bulbul is called when you press **Listen**. Pause, Resume and Stop are available, and replaying the same answer does not call Sarvam again.
- **The key stays on the server.** The browser never receives the Sarvam key.

### Supported languages

| Language | Sarvam code | Saaras mode | Bulbul voice |
|---|---|---|---|
| English | `en-IN` | `transcribe` | `aparna_en_companion` |
| Hindi | `hi-IN` | `transcribe` | `aparna_hi_customer` |
| Hinglish | `hi-IN` | `codemix` | `simran_enhi_customer` |
| Marathi | `mr-IN` | `transcribe` | `neha_mr_narration` |
| Gujarati | `gu-IN` | `transcribe` | `pooja_gu_customer` |
| Odia | `od-IN` | `transcribe` | `ipsita_or_customer` |
| Kannada | `kn-IN` | `transcribe` | `sahana_kn_customer` |

**How the language choice works**

- It sets the language for speech recognition and the voice for reading answers.
- It does **not** translate. The assistant normally answers in the language of the question.
- **Hinglish is special:** the assistant is also told to write its answers in Hinglish, mixing Hindi and English.

**Limits:** the app stops recording at 29 seconds, and answers over 2,500 characters are not read aloud.

The team also tested the voice features by hand: 70 approved cases across the seven languages. See the [evaluation record](evaluation/README.md).

## Run the project locally

### 1. Prerequisites

- [Git](https://git-scm.com/)
- [Python 3.13](https://www.python.org/downloads/)
- [Node.js](https://nodejs.org/en/download) 22.12 or newer
- Accounts with OpenAI and Supabase, plus Sarvam AI for voice

### 2. Clone the repository

```bash
git clone https://github.com/Abhilitcode/amazon-financial-agent.git
cd amazon-financial-agent
```

### 3. Set up Supabase

1. Create a project in the [Supabase dashboard](https://supabase.com/dashboard).
2. In the SQL Editor, run [`supabase/schema.sql`](supabase/schema.sql), then [`supabase/replace_profile_function.sql`](supabase/replace_profile_function.sql).
3. In the Authentication settings, turn on email sign-in and **Confirm email**. Set the minimum password length to 8.
4. Set the **Site URL** to `http://localhost:5173`. Confirmation emails link to this address.

### 4. Create the `.env` file

From the project's main folder:

```bash
# macOS or Linux
cp .env.example .env
```

```powershell
# Windows PowerShell
Copy-Item .env.example .env
```

Open `.env` and replace the placeholders. See [Environment variables](#environment-variables-and-api-keys).

### 5. Start the backend (terminal 1)

Run these from the project's main folder. The folder name `.amazon_env` is already ignored by Git and Docker.

**macOS or Linux**

```bash
python3.13 -m venv .amazon_env
source .amazon_env/bin/activate
python -m pip install -r requirements.txt
python -m uvicorn api.main:app --port 8000
```

**Windows PowerShell**

```powershell
py -3.13 -m venv .amazon_env
.\.amazon_env\Scripts\python.exe -m pip install -r requirements.txt
.\.amazon_env\Scripts\python.exe -m uvicorn api.main:app --port 8000
```

### 6. Start the frontend (terminal 2)

Open a second terminal in the project's main folder:

```bash
cd frontend
npm install
npm run dev
```

If PowerShell blocks `npm`, use `npm.cmd` instead.

### 7. Open the app

| What | Address |
|---|---|
| Web app | <http://localhost:5173> |
| API documentation | <http://localhost:8000/docs> |
| API health check | <http://localhost:8000/health> |

During development, Vite passes `/api` requests to the backend on port 8000. Press `Ctrl + C` in each terminal to stop.

## Environment variables and API keys

All settings live in one `.env` file in the project's main folder. [`.env.example`](.env.example) is a safe template.

| Variable | Used for | Where to get it | Required |
|---|---|---|---|
| `OPENAI_API_KEY` | The AI assistant | [OpenAI API keys](https://platform.openai.com/api-keys) | Yes. The backend does not start without it |
| `SUPABASE_URL` | Login and database | Your Supabase project's API settings | Yes |
| `SUPABASE_PUBLISHABLE_KEY` | Login and database | Your Supabase project's API keys (`sb_publishable_...`, or the older `anon` key) | Yes |
| `SARVAM_API_KEY` | Voice input and spoken answers | [Sarvam AI dashboard](https://dashboard.sarvam.ai/) | For voice only |

- **Never commit `.env`.** Git and Docker builds already ignore it.
- **The two Supabase values are public by design.** They are built into the web page. Never put a Supabase secret or `service_role` key there; the app refuses them.
- **The OpenAI and Sarvam keys stay on the server.** The frontend build never reads them.

## Database and authentication

**Login.** Supabase Auth handles sign-up, email confirmation and login. The browser then sends a login token with each request, and FastAPI checks its signature, expiry, issuer, audience and role.

**What is stored**

| Table | Contents |
|---|---|
| `financial_profiles` | Income, savings, savings goal and emergency money |
| `profile_expenses` | Monthly expenses, by group |
| `scenario_events` | Future events in the saved plan |
| `chat_sessions` | The ID of the latest OpenAI response, used to continue a conversation |

The app does not save chat messages or voice recordings in its database. Questions, and the financial data needed to answer them, are sent to OpenAI. Voice recordings, and answers you choose to hear, are sent to Sarvam AI.

**How each user's data stays separate**

1. **The server decides who you are.** The user ID comes only from the verified token, never from the request or the AI model.
2. **The tools are limited.** Each request gets tools connected to one user's data. No tool accepts a user ID.
3. **The database checks again.** [Row Level Security (RLS)](https://supabase.com/docs/guides/database/postgres/row-level-security) is a PostgreSQL rule applied to every row: you can read or change it only if it belongs to you. There are 16 such policies, covering reading, creating, updating and deleting in all four tables.

## Deployment

**Production URL: <https://smart-finance-hub.duckdns.org/>**

```text
Browser ──HTTPS──▶ Nginx on AWS EC2 ──┬── /      ▶ React files (static)
                                      └── /api/  ▶ FastAPI container (127.0.0.1:8000)
```

The API container is reachable only from the server itself, so public traffic must pass through Nginx.

The steps below use placeholders such as `YOUR_SERVER`. The [AWS Deployment Guide](AWS_DEPLOYMENT_GUIDE.md) explains EC2, Docker, DNS and HTTPS in more detail. It was written for the earlier Streamlit version, so follow this section for the React files and Nginx routes.

### 1. Prepare the server

1. Create an Ubuntu EC2 instance. Allow ports 80 and 443 publicly, and SSH only from your own IP address.
2. Install [Docker with the Compose plugin](https://docs.docker.com/engine/install/ubuntu/), Git and Nginx.
3. Point a [DuckDNS](https://www.duckdns.org/) domain to the server's public IP address.
4. Set the Supabase **Site URL** to your public HTTPS address.

### 2. Start the backend (on the server)

```bash
git clone https://github.com/Abhilitcode/amazon-financial-agent.git
cd amazon-financial-agent
cp .env.example .env
nano .env        # enter the real values here
chmod 600 .env
docker compose up --build -d api
```

[`compose.yaml`](compose.yaml) defines two services built from the same [`Dockerfile`](Dockerfile):

| Service | Purpose | Local port |
|---|---|---|
| `api` | FastAPI backend | 8000 |
| `streamlit` | Earlier interface, optional | 8501 |

### 3. Build and upload the frontend (on your computer)

Node.js is not needed on the server. The build reads the two Supabase values from your local `.env`.

```bash
cd frontend
npm install
npm run build
scp -i YOUR_KEY.pem -r dist ubuntu@YOUR_SERVER:/tmp/smart-finance-hub
```

Then, on the server:

```bash
sudo mkdir -p /var/www/smart-finance-hub
sudo cp -r /tmp/smart-finance-hub/. /var/www/smart-finance-hub/
rm -r /tmp/smart-finance-hub
```

### 4. Configure Nginx (on the server)

Example site configuration:

```nginx
server {
    listen 80;
    server_name YOUR_DOMAIN;

    root /var/www/smart-finance-hub;
    index index.html;

    location / {
        try_files $uri /index.html;
    }

    # The final slash removes /api: /api/health becomes /health.
    location /api/ {
        proxy_pass http://127.0.0.1:8000/;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;

        client_max_body_size 5m;    # voice recordings
        proxy_read_timeout 120s;    # longer AI answers
    }
}
```

Check the configuration, reload Nginx, then add a free HTTPS certificate with [Certbot](https://certbot.eff.org/):

```bash
sudo nginx -t
sudo systemctl reload nginx
sudo certbot --nginx -d YOUR_DOMAIN
```

HTTPS is required: browsers block the microphone on public sites without it.

### 5. Check and maintain

```bash
curl https://YOUR_DOMAIN/api/health      # should report "healthy"
docker compose ps                        # container status
docker compose logs --tail 100 api       # recent backend logs
sudo systemctl status nginx              # web server status
sudo tail -n 50 /var/log/nginx/error.log # web server errors
sudo certbot renew --dry-run             # test certificate renewal
```

To release a new version, run `git pull` and `docker compose up --build -d api` on the server, then repeat step 3 if the frontend changed.

## Testing

| Suite | Latest result |
|---|---|
| Backend | **967 passed, 13 skipped** |
| Frontend | **32 passed** |

**Backend**, from the project's main folder, using the Python environment from the local setup:

```bash
# macOS or Linux
python -m pip install pytest
python -m pytest tests -q
```

```powershell
# Windows PowerShell
.\.amazon_env\Scripts\python.exe -m pip install pytest
.\.amazon_env\Scripts\python.exe -m pytest tests -q
```

**Frontend**, from the `frontend` folder, after `npm install`:

```bash
npm test
```

- **No paid calls.** The default tests replace OpenAI, Sarvam and Supabase with fakes. The backend tests still expect `OPENAI_API_KEY` to be set in `.env`.
- **Privacy is tested.** The tests check that one user cannot read or change another user's data, and that invalid or expired tokens are refused.
- **The 13 skipped tests are optional.** They use a real Supabase project and run only when `RUN_LIVE_SUPABASE_TESTS=1` is set and a private `.env.test` file exists. See [`tests/test_supabase_live.py`](tests/test_supabase_live.py).
- **Browser needed.** The Streamlit audio-player tests are also skipped if Chrome or Edge is not installed.

**AI tool selection** is scored separately, using recorded conversations: **28 of 30 cases passed**. The two failures are both cases where the assistant was expected to save an event but did not call the tool.

```bash
python evaluation_runner.py --dataset tests/evaluation_cases_30.json --traces evaluation_traces.jsonl
```

## Project structure

```text
amazon-financial-agent/
├── frontend/                 React web app
│   ├── src/                  Screens, API calls, recording and playback
│   ├── tests/                Frontend tests
│   └── vite.config.js        Build settings and local /api proxy
├── api/
│   ├── main.py               FastAPI endpoints
│   └── auth.py               Login token checks
├── src/engine/
│   ├── llm_agent.py          AI agent and its instructions
│   ├── mcp_server.py         The 10 financial tools
│   ├── simulation.py         Month-by-month projection
│   ├── find_limit.py         Find My Limit
│   ├── comparison.py         Scenario comparison
│   ├── speech.py             Sarvam AI: Saaras and Bulbul
│   └── supabase_repository.py  Reads and saves one user's data
├── supabase/                 Database tables, security rules and function
├── tests/                    Backend tests
├── evaluation/               Manual voice evaluation, by language
├── app.py, pages/            Earlier Streamlit interface
├── Dockerfile, compose.yaml  Container setup
├── .env.example              Settings template
└── AWS_DEPLOYMENT_GUIDE.md   Detailed server guide
```

<!-- HACKATHON SECTION START: temporary. To remove it, delete everything from this line to "HACKATHON SECTION END". Nothing else refers to it. -->

---

## Sarvam Year-End Hackathon 2026

> *Temporary section, for hackathon judging.*

**Track:** Resolution 03 – Save More Money

**How it helps people save more.** Saving often fails because the effect of a new expense is hard to see in advance. Smart Finance Hub shows it before the money is spent:

- **Find My Limit** gives the largest new monthly payment that still meets the user's savings goal.
- **What-if simulation** shows the effect of a decision on savings, month by month.
- **Comparison** shows which option leaves more savings.

**What Sarvam AI adds.** Saaras and Bulbul let people ask about their money and hear the answer in English, Hindi, Hinglish, Marathi, Gujarati, Odia or Kannada. This helps those who find typing or English a barrier. See [Sarvam AI integration](#sarvam-ai-integration).

**Try it in two minutes:** open the [live app](https://smart-finance-hub.duckdns.org/), save a profile, choose a voice language, and ask *"What is the most I can safely spend on a new monthly payment?"*

---

<!-- HACKATHON SECTION END -->

## Disclaimer

Results are estimates for learning and planning. They are not professional financial, investment, lending or tax advice.

## License

Released under the [MIT License](LICENSE).
