-- =====================================================================
-- Agentic Financial Planning & Simulation Platform
-- Supabase database schema: per-user financial data
-- =====================================================================
--
-- Purpose
--   Replaces the shared in-memory globals in src/engine/mcp_server.py
--   (`profile` and `current_scenario`) with storage that belongs to one
--   signed-in Supabase user per row.
--
-- Tables
--   financial_profiles  one row per user  (FinancialProfile numbers)
--   profile_expenses    many rows per user (the four expense dicts)
--   scenario_events     many rows per user (FinancialScenario.events)
--   chat_sessions       one row per user  (latest previous_response_id)
--
-- Security model
--   * Every table has Row Level Security (RLS) enabled.
--   * Policies compare each row's user_id with auth.uid(), which Supabase
--     takes from the signed-in user's verified access token. A user ID
--     sent by Python code or the browser is NOT trusted by these rules.
--   * Only the `authenticated` role gets table privileges; `anon`
--     (signed-out visitors) gets none.
--   * The service-role key is not needed and must not be used by the app.
--
-- Values that are calculated (totals, free cash, simulation results,
-- comparisons, find_limit results, hypothetical scenarios) are NOT stored.
--
-- Chat messages are NOT stored; they stay temporary in the app session.
--
-- How to run
--   Review first. Then run once, as a whole, in the Supabase SQL editor of
--   a development project. The script runs inside one transaction: if any
--   statement fails, nothing is created.
-- =====================================================================

begin;


-- ---------------------------------------------------------------------
-- Shared helper: keep updated_at current on every UPDATE
-- ---------------------------------------------------------------------
-- `set search_path = ''` stops the function from being tricked into
-- using objects from another schema. now() lives in pg_catalog, which is
-- always searched.

create function public.set_updated_at()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
    new.updated_at := now();
    return new;
end;
$$;


-- ---------------------------------------------------------------------
-- 1. financial_profiles: one profile per user
-- ---------------------------------------------------------------------
-- Mirrors the number fields of FinancialProfile (src/engine/models.py).
-- Expenses live in profile_expenses.
--
-- All money columns default to 0, so a newly created row is an empty
-- profile, not sample data. No row is created automatically at sign-up;
-- the application treats a missing row as an empty profile.
--
-- `between 0 and 999999999999.99` rejects negative values and also the
-- special numeric values NaN and Infinity, which PostgreSQL would
-- otherwise accept.

create table public.financial_profiles (
    user_id               uuid primary key
                          references auth.users (id) on delete cascade,

    monthly_salary        numeric(14,2) not null default 0
                          check (monthly_salary between 0 and 999999999999.99),
    other_income          numeric(14,2) not null default 0
                          check (other_income between 0 and 999999999999.99),
    current_savings       numeric(14,2) not null default 0
                          check (current_savings between 0 and 999999999999.99),
    monthly_savings_goal  numeric(14,2) not null default 0
                          check (monthly_savings_goal between 0 and 999999999999.99),
    minimum_buffer        numeric(14,2) not null default 0
                          check (minimum_buffer between 0 and 999999999999.99),

    created_at            timestamptz not null default now(),
    updated_at            timestamptz not null default now()
);

create trigger financial_profiles_set_updated_at
    before update on public.financial_profiles
    for each row execute function public.set_updated_at();


-- ---------------------------------------------------------------------
-- 2. profile_expenses: the user's regular monthly expenses
-- ---------------------------------------------------------------------
-- Replaces the four dictionaries fixed_expenses, essential_expenses,
-- flexible_expenses and other_expenses. Each dictionary entry
-- ("rent": 20000) becomes one row.

create table public.profile_expenses (
    id          bigint generated always as identity primary key,

    user_id     uuid not null
                references auth.users (id) on delete cascade,

    category    text not null
                check (category in ('fixed', 'essential', 'flexible', 'other')),

    name        text not null
                check (btrim(name) <> '' and char_length(name) <= 100),

    amount      numeric(14,2) not null
                check (amount between 0 and 999999999999.99),

    created_at  timestamptz not null default now(),
    updated_at  timestamptz not null default now()
);

-- Expense names are unique per user ACROSS ALL categories, ignoring
-- upper/lower case and surrounding spaces ("Rent" and " rent " clash).
-- Because this index starts with user_id it also makes "find this
-- user's expenses" lookups (and the RLS check) fast.
create unique index profile_expenses_user_name_unique
    on public.profile_expenses (user_id, lower(btrim(name)));

create trigger profile_expenses_set_updated_at
    before update on public.profile_expenses
    for each row execute function public.set_updated_at();


-- ---------------------------------------------------------------------
-- 3. scenario_events: the user's single saved financial plan
-- ---------------------------------------------------------------------
-- One plan per user, so events belong directly to the user; there is
-- no separate "scenarios" table. Mirrors FinancialEvent and the checks
-- in FinancialEvent.__post_init__ (src/engine/models.py).
--
-- `id` increases with each insert, so ordering by id keeps the events in
-- the order they were added (as the Python list does today). Updating an
-- event keeps its id, so it keeps its place.

create table public.scenario_events (
    id               bigint generated always as identity primary key,

    user_id          uuid not null
                     references auth.users (id) on delete cascade,

    name             text not null
                     check (btrim(name) <> '' and char_length(name) <= 100),

    event_type       text not null
                     check (event_type in (
                         'recurring_expense',
                         'one_time_expense',
                         'income_change',
                         'income_percentage_change',
                         'expense_percentage_change'
                     )),

    -- Signed: an income_change may be negative (for example, a pay cut).
    amount           numeric(14,2) not null default 0
                     check (amount between -999999999999.99 and 999999999999.99),

    start_month      integer not null default 1
                     check (start_month >= 1),

    -- NULL means the event never ends.
    duration_months  integer
                     check (duration_months is null or duration_months >= 1),

    -- A percentage, not money. Signed (a cut is negative). The range
    -- check rejects NaN and Infinity.
    percentage       numeric(9,4)
                     check (percentage is null
                            or percentage between -99999.9999 and 99999.9999),

    -- Plain text, not a foreign key: it holds an expense NAME, exactly as
    -- the current code does. Renaming or deleting that expense does not
    -- update or delete this event.
    target_expense   text
                     check (target_expense is null
                            or char_length(target_expense) <= 100),

    created_at       timestamptz not null default now(),
    updated_at       timestamptz not null default now(),

    -- Expense events cannot have a negative amount.
    constraint scenario_events_expense_amount_not_negative
        check (event_type not in ('recurring_expense', 'one_time_expense')
               or amount >= 0),

    -- Percentage events must say which percentage.
    constraint scenario_events_percentage_required
        check (event_type not in ('income_percentage_change',
                                  'expense_percentage_change')
               or percentage is not null),

    -- Expense-percentage events must name the expense they change.
    constraint scenario_events_target_expense_required
        check (event_type <> 'expense_percentage_change'
               or (target_expense is not null and btrim(target_expense) <> ''))
);

-- Event names are unique within the user's plan, ignoring case and
-- surrounding spaces. Also serves user_id lookups and the RLS check.
create unique index scenario_events_user_name_unique
    on public.scenario_events (user_id, lower(btrim(name)));

create trigger scenario_events_set_updated_at
    before update on public.scenario_events
    for each row execute function public.set_updated_at();


-- ---------------------------------------------------------------------
-- 4. chat_sessions: latest OpenAI conversation pointer per user
-- ---------------------------------------------------------------------
-- Stores only the most recent previous_response_id so the assistant can
-- continue the user's conversation. Message text is not stored.
-- NULL means "start a new conversation" (for example after Clear Chat).

create table public.chat_sessions (
    user_id               uuid primary key
                          references auth.users (id) on delete cascade,

    previous_response_id  text
                          check (previous_response_id is null
                                 or (btrim(previous_response_id) <> ''
                                     and char_length(previous_response_id) <= 200)),

    created_at            timestamptz not null default now(),
    updated_at            timestamptz not null default now()
);

create trigger chat_sessions_set_updated_at
    before update on public.chat_sessions
    for each row execute function public.set_updated_at();


-- ---------------------------------------------------------------------
-- 5. Table privileges (least privilege)
-- ---------------------------------------------------------------------
-- First remove everything Supabase may grant by default, then give
-- signed-in users only the four operations they need. RLS (below)
-- further limits those operations to the user's own rows.

revoke all on table
    public.financial_profiles,
    public.profile_expenses,
    public.scenario_events,
    public.chat_sessions
from anon, authenticated;

grant select, insert, update, delete on table
    public.financial_profiles,
    public.profile_expenses,
    public.scenario_events,
    public.chat_sessions
to authenticated;

-- The trigger helper is only called by triggers, never directly.
revoke execute on function public.set_updated_at() from public, anon, authenticated;


-- ---------------------------------------------------------------------
-- 6. Row Level Security
-- ---------------------------------------------------------------------
-- With RLS enabled and no matching policy, a table returns no rows and
-- rejects all writes. The policies below allow a signed-in user to work
-- only with rows whose user_id equals their own auth.uid().
--
--   USING       decides which existing rows the user can see/change/delete.
--   WITH CHECK  decides what a new or updated row is allowed to look like,
--               so a user cannot insert a row for someone else or move
--               their row to another user_id.
--
-- `(select auth.uid())` is Supabase's recommended form: it is evaluated
-- once per query instead of once per row.

alter table public.financial_profiles enable row level security;
alter table public.profile_expenses   enable row level security;
alter table public.scenario_events    enable row level security;
alter table public.chat_sessions      enable row level security;


-- financial_profiles

create policy "Users can read their own profile"
    on public.financial_profiles for select
    to authenticated
    using ((select auth.uid()) = user_id);

create policy "Users can create their own profile"
    on public.financial_profiles for insert
    to authenticated
    with check ((select auth.uid()) = user_id);

create policy "Users can update their own profile"
    on public.financial_profiles for update
    to authenticated
    using ((select auth.uid()) = user_id)
    with check ((select auth.uid()) = user_id);

create policy "Users can delete their own profile"
    on public.financial_profiles for delete
    to authenticated
    using ((select auth.uid()) = user_id);


-- profile_expenses

create policy "Users can read their own expenses"
    on public.profile_expenses for select
    to authenticated
    using ((select auth.uid()) = user_id);

create policy "Users can create their own expenses"
    on public.profile_expenses for insert
    to authenticated
    with check ((select auth.uid()) = user_id);

create policy "Users can update their own expenses"
    on public.profile_expenses for update
    to authenticated
    using ((select auth.uid()) = user_id)
    with check ((select auth.uid()) = user_id);

create policy "Users can delete their own expenses"
    on public.profile_expenses for delete
    to authenticated
    using ((select auth.uid()) = user_id);


-- scenario_events

create policy "Users can read their own events"
    on public.scenario_events for select
    to authenticated
    using ((select auth.uid()) = user_id);

create policy "Users can create their own events"
    on public.scenario_events for insert
    to authenticated
    with check ((select auth.uid()) = user_id);

create policy "Users can update their own events"
    on public.scenario_events for update
    to authenticated
    using ((select auth.uid()) = user_id)
    with check ((select auth.uid()) = user_id);

create policy "Users can delete their own events"
    on public.scenario_events for delete
    to authenticated
    using ((select auth.uid()) = user_id);


-- chat_sessions

create policy "Users can read their own chat session"
    on public.chat_sessions for select
    to authenticated
    using ((select auth.uid()) = user_id);

create policy "Users can create their own chat session"
    on public.chat_sessions for insert
    to authenticated
    with check ((select auth.uid()) = user_id);

create policy "Users can update their own chat session"
    on public.chat_sessions for update
    to authenticated
    using ((select auth.uid()) = user_id)
    with check ((select auth.uid()) = user_id);

create policy "Users can delete their own chat session"
    on public.chat_sessions for delete
    to authenticated
    using ((select auth.uid()) = user_id);


commit;
