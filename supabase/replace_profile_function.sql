-- =====================================================================
-- Agentic Financial Planning & Simulation Platform
-- Database function: replace a user's whole financial profile at once
-- =====================================================================
--
-- Run AFTER supabase/schema.sql.
--
-- What it does
--   public.replace_financial_profile(p_profile, p_expenses) replaces the
--   CALLING user's profile numbers and ALL of their expenses:
--     1. creates or updates their financial_profiles row;
--     2. deletes all of their profile_expenses rows;
--     3. inserts the new expenses, one by one, in the order given.
--
--   PostgREST (Supabase's REST API) runs each function call inside ONE
--   transaction. If any step fails (a negative amount, a duplicate
--   expense name, a missing field...), PostgreSQL undoes the whole call:
--   the user keeps their old profile and old expenses, unchanged.
--
-- Parameters (JSON)
--   p_profile   an object with the five money fields:
--               {"monthly_salary": 80000, "other_income": 0,
--                "current_savings": 150000, "monthly_savings_goal": 15000,
--                "minimum_buffer": 30000}
--   p_expenses  an array of objects:
--               [{"category": "fixed", "name": "Rent", "amount": 20000}, ...]
--   Any other keys are ignored. In particular, a "user_id" key is IGNORED.
--
-- Security model
--   * The user is identified ONLY by auth.uid(), which Supabase takes from
--     the caller's verified access token. There is no user ID parameter,
--     so a caller cannot write another user's data.
--   * SECURITY INVOKER (the default, stated explicitly): the function runs
--     with the CALLER's permissions, not the function owner's. Every
--     insert, update and delete below still passes through the existing
--     Row Level Security policies in schema.sql.
--   * `set search_path = ''`: every object is written with its schema
--     (public.…, auth.…), so the function cannot be tricked into using a
--     look-alike table or function from another schema.
--   * Only the `authenticated` role may execute it; `anon` (signed-out
--     visitors) and PUBLIC may not.
--   * All table rules (CHECK constraints, NOT NULL, the unique expense
--     name index) still apply; the function does not weaken any of them.
--
-- Expense order
--   Expenses are inserted one statement at a time, in array order. In one
--   database session an identity column takes increasing values from its
--   sequence, so the new rows get increasing ids in that order. The app
--   reads expenses with an explicit ORDER BY id. (Ids are not
--   guaranteed to be gap-free; only their relative order is used.)
--
-- How to run
--   Review first. Then run once, as a whole, in the Supabase SQL editor of
--   the project where schema.sql was run. It runs in one transaction: if
--   any statement fails, nothing is created. It may be run again later to
--   update the function (`create or replace`).
-- =====================================================================

begin;


create or replace function public.replace_financial_profile(
    p_profile  jsonb,
    p_expenses jsonb
)
returns void
language plpgsql
security invoker
set search_path = ''
as $$
declare
    -- The verified identity of the caller. Never taken from a parameter.
    v_user_id uuid := auth.uid();
    v_expense jsonb;
begin
    if v_user_id is null then
        raise exception 'Not authenticated.'
            using errcode = '28000';   -- invalid_authorization_specification
    end if;

    if p_profile is null or jsonb_typeof(p_profile) <> 'object' then
        raise exception 'p_profile must be a JSON object.'
            using errcode = '22023';   -- invalid_parameter_value
    end if;

    if p_expenses is null or jsonb_typeof(p_expenses) <> 'array' then
        raise exception 'p_expenses must be a JSON array.'
            using errcode = '22023';
    end if;

    -- 1. Create or update the profile row.
    --    A missing field becomes NULL and is rejected by NOT NULL;
    --    negative or too-large amounts are rejected by the CHECK rules.
    insert into public.financial_profiles (
        user_id,
        monthly_salary,
        other_income,
        current_savings,
        monthly_savings_goal,
        minimum_buffer
    )
    values (
        v_user_id,
        (p_profile ->> 'monthly_salary')::numeric,
        (p_profile ->> 'other_income')::numeric,
        (p_profile ->> 'current_savings')::numeric,
        (p_profile ->> 'monthly_savings_goal')::numeric,
        (p_profile ->> 'minimum_buffer')::numeric
    )
    on conflict (user_id) do update set
        monthly_salary       = excluded.monthly_salary,
        other_income         = excluded.other_income,
        current_savings      = excluded.current_savings,
        monthly_savings_goal = excluded.monthly_savings_goal,
        minimum_buffer       = excluded.minimum_buffer;

    -- 2. Remove all of this user's current expenses.
    delete from public.profile_expenses
    where user_id = v_user_id;

    -- 3. Insert the new expenses one by one, in the order given.
    for v_expense in
        select element.value
        from jsonb_array_elements(p_expenses) with ordinality as element(value, ord)
        order by element.ord
    loop
        if jsonb_typeof(v_expense) <> 'object' then
            raise exception 'Each expense must be a JSON object.'
                using errcode = '22023';
        end if;

        insert into public.profile_expenses (user_id, category, name, amount)
        values (
            v_user_id,
            v_expense ->> 'category',
            v_expense ->> 'name',
            (v_expense ->> 'amount')::numeric
        );
    end loop;
end;
$$;


-- ---------------------------------------------------------------------
-- Who may call it (least privilege)
-- ---------------------------------------------------------------------
-- PostgreSQL lets PUBLIC (everyone) execute new functions by default, and
-- Supabase also grants execute to anon and authenticated by default.
-- Remove all of that, then allow signed-in users only.

revoke execute on function public.replace_financial_profile(jsonb, jsonb)
    from public, anon, authenticated;

grant execute on function public.replace_financial_profile(jsonb, jsonb)
    to authenticated;


-- Ask Supabase's REST API (PostgREST) to notice the new function now.
-- The message is delivered when this transaction commits.
notify pgrst, 'reload schema';


commit;
