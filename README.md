# Agentic Financial Planning & Simulation

An AI-powered financial planning assistant that helps users understand affordability, model hypothetical financial decisions, and compare their projected impact on cash flow and savings. The project combines a conversational agent with structured financial tools and deterministic Python-based calculations and simulations.

The application provides a Streamlit interface, an MCP-based financial tool layer, and a separate FastAPI REST API. Docker and Docker Compose are included for running the frontend and API as containers.

## Live Deployment

The application is publicly hosted and can be accessed here:

**[Open the Agentic Financial Planning & Simulation application](https://smart-finance-hub.duckdns.org)**

The application is deployed on an AWS EC2 Ubuntu instance using Docker Compose. Nginx acts as a reverse proxy for the Streamlit frontend and FastAPI service. The custom domain is configured through DuckDNS, and HTTPS is enabled using Let's Encrypt and Certbot.

For the complete setup walkthrough, including EC2 provisioning, Docker, Nginx, DNS, HTTPS configuration, troubleshooting, and useful commands, see the [AWS Deployment Guide](AWS_DEPLOYMENT_GUIDE.md).

> **Usage note:** This is a public instance. AI requests use the API credentials configured by the project owner and may incur usage costs. Availability may vary.

## Features

### Accounts and private data
- Sign up and log in with email and password (Supabase Auth). Email confirmation is required before the first login.
- Each signed-in user has their own financial profile, expenses, saved events and conversation context, stored in Supabase PostgreSQL.
- Row Level Security (RLS) in the database ensures one user can never read or change another user's data.
- New users start with an empty profile.

### Conversational financial assistant
- Ask financial questions and make requests using natural language.
- Use an OpenAI-powered agent to interpret requests and select relevant financial tools.
- Maintain conversational context through OpenAI response IDs.

### Financial profile and expense management
- Create, retrieve, and update a financial profile containing income, savings, expenses, savings goals, and a minimum savings buffer.
- Add expenses under the supported expense categories.
- Work with fixed, essential, flexible, and other expenses.

### Financial events and simulations
- Add, update, and remove planned financial events.
- Model recurring expenses, one-time expenses, and income or percentage changes.
- Simulate the current saved scenario or evaluate a hypothetical scenario without saving it.
- Project monthly cash flow and savings over a selected time horizon.

### Scenario comparison and affordability
- Compare alternative financial scenarios over a selected period.
- Estimate an affordable additional monthly commitment while accounting for the configured savings goal and minimum buffer.
- Examine how changes such as a new EMI, a large purchase, a salary reduction, or a rent increase may affect projected savings.

### Voice interaction
- Accept voice input through audio transcription.
- Provide browser-based speech output with Hindi and English language detection, subject to the voices available in the user's browser/device.

## Architecture

```text
                 +---------------------------+
                 |       Streamlit UI         |
                 |  Profile + AI Assistant    |
                 +-------------+-------------+
                               |
                               v
                 +---------------------------+
                 |  Financial Agent / MCP    |
                 |  Tool calls and routing   |
                 +-------------+-------------+
                               |
                               v
                 +---------------------------+
                 |      Financial Engine     |
                 | Calculations, simulation, |
                 | comparison and models     |
                 +---------------------------+

                 Separate REST API entry point

                 +---------------------------+
                 |        FastAPI API        |
                 |       /health, /chat      |
                 +-------------+-------------+
                               |
                               v
                    Financial Agent / Engine
```

The Streamlit application currently invokes the MCP financial tools directly. FastAPI is a separate REST entry point that calls the same agent logic; the Streamlit UI is not currently configured as a client of the FastAPI service.

### Authentication and per-user data

```text
Browser ──login──▶ Supabase Auth ──verified session / access token──▶ Streamlit or FastAPI
                                                                          │
                          one repository per request, for the verified user only
                                                                          ▼
                       MCP tools ──▶ Supabase PostgreSQL (RLS: auth.uid() = user_id)
```

- Every Streamlit page requires login, and `POST /chat` requires a valid access token.
- The server takes the user's identity only from the verified Supabase session or token. It never accepts a user ID from the browser, the API caller or the AI model, and no MCP tool has a `user_id` parameter.
- Database calls use the Supabase **publishable** key together with the user's own access token, so RLS applies to every query. The service-role key is never used by the application.
- No user data is kept in shared global variables.

## Technology Stack

- **Python 3.13** — Application logic, financial calculations, and simulation.
- **Streamlit** — Interactive web interface.
- **FastAPI** — REST API layer.
- **Uvicorn** — ASGI server for FastAPI.
- **OpenAI API (GPT-6.1 Terra)** — Natural-language understanding and agent-driven tool use.
- **MCP Python SDK** — Structured access to financial tools.
- **Supabase Auth and PostgreSQL** — Email-and-password login and per-user data storage with Row Level Security.
- **Pydantic** — API request and response validation.
- **Pandas** — Financial profile and expense-table handling.
- **Pytest** — Automated unit and application tests.
- **Docker** — Containerization.
- **Docker Compose** — Running the Streamlit and FastAPI services together.
- **Git and GitHub** — Version control and source hosting.

## MCP Financial Tools

The agent uses the following 10 tools:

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

`POST /chat` requires a Supabase access token for a signed-in user:

```http
Authorization: Bearer YOUR_SUPABASE_ACCESS_TOKEN
```

The server verifies the token's signature and expiry with Supabase and checks its issuer, audience and role before running any request.

Request body:

```json
{
  "message": "Can I afford a car EMI of 12000 per month?",
  "new_conversation": false
}
```

- `message` (required): the user's message.
- `new_conversation` (optional, default `false`): `true` starts a new conversation instead of continuing the saved one.
- Any other field (for example `previous_response_id` or `user_id`) is rejected with `422`. The server stores and manages the conversation ID for each user.

Response body: the agent's `answer` and an optional `response_id`.

| Status | Meaning |
|---|---|
| `200` | Success |
| `401` | Missing, invalid or expired token |
| `403` | The database refused the request |
| `422` | Invalid request body |
| `500` | Server configuration problem or unexpected error |
| `503` | Supabase is temporarily unreachable |

Interactive API documentation is available at:

- Swagger UI: [http://localhost:8000/docs](http://localhost:8000/docs)
- OpenAPI schema: [http://localhost:8000/openapi.json](http://localhost:8000/openapi.json)
- Health check: [http://localhost:8000/health](http://localhost:8000/health)

## Project Structure

```text
amazon-financial-agent/
├── app.py
├── streamlit_auth.py
├── api/
│   ├── main.py
│   └── auth.py
├── pages/
│   └── 2_AI_Financial_Assistant.py
├── supabase/
│   ├── schema.sql
│   └── replace_profile_function.sql
├── src/
│   └── engine/
│       ├── llm_agent.py
│       ├── mcp_server.py
│       ├── repository.py
│       ├── supabase_config.py
│       ├── supabase_repository.py
│       ├── models.py
│       ├── calculations.py
│       ├── simulation.py
│       ├── comparison.py
│       ├── find_limit.py
│       └── summary.py
├── tests/
│   ├── test_calculations.py
│   ├── test_simulation.py
│   └── test_evaluation_dataset.py
├── evaluation_runner.py
├── tests/evaluation_cases_30.json
├── evaluation_traces.jsonl
├── requirements.txt
├── Dockerfile
├── compose.yaml
└── .dockerignore
```

## Run Locally with Python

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
4. Set the Site URL and redirect URLs to the address where the app runs (for example `http://localhost:8501` for local testing).

### 5. Configure environment variables

Create a local `.env` file in the project root:

```env
OPENAI_API_KEY=YOUR_OPENAI_API_KEY
SUPABASE_URL=https://YOUR_PROJECT_REF.supabase.co
SUPABASE_PUBLISHABLE_KEY=YOUR_SUPABASE_PUBLISHABLE_KEY
```

Use the **publishable** key (`sb_publishable_...`) or the legacy `anon` key. The application rejects a secret or service-role key.

Keep `.env` private. Do not commit API keys or other secrets to GitHub.

### 6. Start the Streamlit application

```bash
streamlit run app.py
```

Open [http://localhost:8501](http://localhost:8501), sign up, confirm your email, then log in.

### 7. Start the FastAPI application

In a separate terminal, activate the same virtual environment, navigate to the project directory, and run:

```bash
uvicorn api.main:app --host 0.0.0.0 --port 8000
```

Open [http://localhost:8000/docs](http://localhost:8000/docs) to explore and test the API.

## Run with Docker Compose

Docker and the Docker Compose plugin must be installed. Create the root `.env` file with `OPENAI_API_KEY`, `SUPABASE_URL` and `SUPABASE_PUBLISHABLE_KEY` (see step 5 above) before starting the services.

Both services are published on `127.0.0.1` only, so they can be reached from the same machine (or through a reverse proxy such as Nginx), not directly from other computers.

Build the images and start both services:

```bash
docker compose up --build -d
```

The Compose configuration starts two containers:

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

The Dockerfile builds the Python application image. The Compose file defines separate Streamlit and FastAPI services, each with its own startup command and exposed port. The root `.env` file is passed to the containers through Compose and is excluded from the Docker build context by `.dockerignore`.

## Testing

Run the automated test suite from the repository root:

```bash
python -m pytest -q
```

The latest recorded run of the project test suite: **834 passed, 13 skipped**. The 13 skipped tests are the optional live Supabase tests described below.

The authentication and per-user data tests run offline: Supabase and OpenAI are replaced by local fakes, so no network calls are made. They include negative security tests with two users (for example, one user's token can never read or change another user's data) and missing, invalid, expired and tampered tokens.

`tests/test_supabase_live.py` contains optional tests against a real Supabase project. They are **skipped by default** and run only when `RUN_LIVE_SUPABASE_TESTS=1` is set and a local `.env.test` file holds the two test accounts. `.env.test` is excluded from Git and Docker images.

### Agent evaluation

The repository also includes a 30-case evaluation dataset and a scoring script that checks recorded agent traces for expected tool selection, clarification behavior, required arguments, and whether a request should avoid mutating saved state.

Run the scoring script with the recorded traces:

```bash
python evaluation_runner.py --dataset tests/evaluation_cases_30.json --traces evaluation_traces.jsonl
```

The recorded evaluation result was **28/30 (93.3%)**. This is a trace-based evaluation result, not a claim that every live model interaction passes. Two event-add scenarios were also checked manually in the Streamlit application: a recurring car EMI and a one-time laptop purchase.

## How It Works

1. The user signs in, then enters a financial profile or submits a financial request through the Streamlit interface or FastAPI endpoint. The server verifies the user's identity with Supabase and opens that user's own data.
2. The agent interprets the request and determines whether it needs to ask for clarification or call a financial tool.
3. The MCP tool layer connects the agent to structured financial operations.
4. The Python engine validates and processes the profile, expenses, and financial events.
5. The simulation and comparison modules calculate projected cash flow and savings.
6. The agent returns an explanation of the result.

## Disclaimer

This application provides illustrative financial simulations for educational and planning purposes only. It does not provide professional financial, investment, lending, or tax advice. Always verify assumptions and consult an appropriately qualified professional before making significant financial decisions.

## License

This project is licensed under the MIT License. See the `LICENSE` file for details.
