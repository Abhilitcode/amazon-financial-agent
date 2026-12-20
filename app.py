
import streamlit as st
import sys
from pathlib import Path

# Make the backend folder available to Python.
ENGINE_PATH = Path(__file__).parent / "src" / "engine"
sys.path.insert(0, str(ENGINE_PATH))

from models import FinancialProfile
from repository import MAX_NAME_LENGTH, name_key
from supabase_config import SupabaseConfigError
from supabase_repository import RepositoryError
from streamlit_auth import (
    handle_repository_error,
    open_user_repository,
    require_login,
)

st.set_page_config(
    page_title="Agentic Financial Planning & Simulation",
    page_icon="💰",
    layout="wide",
)

# Stop here and show the login form unless a user is signed in.
require_login()

# Errors from loading or saving the user's data. Each has a safe message.
DATA_ERRORS = (RepositoryError, SupabaseConfigError, ValueError)


ASSISTANT_PAGE = "pages/2_AI_Financial_Assistant.py"

# The four expense groups: FinancialProfile field name -> heading.
EXPENSE_CATEGORIES = {
    "fixed_expenses": "Fixed Expenses",
    "essential_expenses": "Essential Expenses",
    "flexible_expenses": "Flexible Expenses",
    "other_expenses": "Other Expenses",
}

# Grey example text shown in an empty name field. Placeholders only:
# nothing is saved unless the user types a name.
EXPENSE_EXAMPLES = {
    "fixed_expenses": "e.g. Rent, Internet, Loan EMI",
    "essential_expenses": "e.g. Groceries, Electricity, Medicines",
    "flexible_expenses": "e.g. Entertainment, Gym, Dining Out",
    "other_expenses": "e.g. Donations, Gifts, Miscellaneous",
}

# "session": Streamlit keeps the value while the user is on another page
# (for example the Assistant), so unsaved input is still there on return.
# Logging out deletes the whole session state, values included.
PERSIST = "session"


# -------------------------------
# Expense rows
# -------------------------------
# Each expense group keeps a list of row IDs in session state, for example
#     st.session_state["expense_ids_fixed_expenses"] = [0, 3]
# Each row's widgets use keys built from its permanent ID, for example
#     expense_name_fixed_expenses_3, expense_amount_fixed_expenses_3
# An ID is never reused, so adding or removing one row never changes the
# keys (and therefore the values) of any other row.

def _ids_key(category):
    return f"expense_ids_{category}"


def _name_key(category, row_id):
    return f"expense_name_{category}_{row_id}"


def _amount_key(category, row_id):
    return f"expense_amount_{category}_{row_id}"


def _new_row(category, name, amount):
    """Create one row with a new permanent ID and its starting values."""
    row_id = st.session_state.expense_next_id
    st.session_state.expense_next_id = row_id + 1

    st.session_state[_name_key(category, row_id)] = name
    st.session_state[_amount_key(category, row_id)] = amount
    st.session_state[_ids_key(category)].append(row_id)


def load_expense_rows(category, expenses):
    """Turn a saved {name: amount} dictionary into rows, in the same order."""
    st.session_state[_ids_key(category)] = []

    for name, amount in expenses.items():
        _new_row(category, name, float(amount))


def add_expense_row(category):
    """'+ Add Expense' callback: one empty row (runs before the page redraws)."""
    _new_row(category, "", None)


def remove_expense_row(category, row_id):
    """Remove-button callback: delete only this row and its values."""
    st.session_state[_ids_key(category)].remove(row_id)
    st.session_state.pop(_name_key(category, row_id), None)
    st.session_state.pop(_amount_key(category, row_id), None)


def render_expense_category(category, title):
    """Draw one expense group: its rows and an '+ Add Expense' button."""
    st.subheader(title)
    row_ids = st.session_state[_ids_key(category)]

    if not row_ids:
        st.caption(
            f"No {title.lower()} yet. Click **+ Add Expense** to add one."
        )
    else:
        name_col, amount_col, _ = st.columns([4, 3, 1])
        name_col.caption("Expense name")
        amount_col.caption("Monthly amount (₹)")

    for row_id in row_ids:
        name_col, amount_col, remove_col = st.columns(
            [4, 3, 1], vertical_alignment="center"
        )

        with name_col:
            st.text_input(
                "Expense name",
                key=_name_key(category, row_id),
                max_chars=MAX_NAME_LENGTH,
                placeholder=EXPENSE_EXAMPLES[category],
                label_visibility="collapsed",
                persist_state=PERSIST,
            )

        with amount_col:
            st.number_input(
                "Monthly amount (₹)",
                key=_amount_key(category, row_id),
                min_value=0.0,
                step=100.0,
                format="%.2f",
                placeholder="e.g. 12000",
                label_visibility="collapsed",
                persist_state=PERSIST,
            )

        with remove_col:
            st.button(
                "🗑️",
                key=f"expense_remove_{category}_{row_id}",
                help="Remove this expense",
                on_click=remove_expense_row,
                args=(category, row_id),
            )

    st.button(
        "+ Add Expense",
        key=f"expense_add_{category}",
        on_click=add_expense_row,
        args=(category,),
    )


def collect_expenses(category, title):
    """Turn one group's rows into {name: amount} for FinancialProfile.

    Raises ValueError (shown to the user; nothing is saved) for a row with
    only a name or only an amount, and for the same name twice in this
    group. A completely empty row is ignored.
    """
    expenses = {}
    seen = set()

    for row_id in st.session_state[_ids_key(category)]:
        name = (st.session_state.get(_name_key(category, row_id)) or "").strip()
        amount = st.session_state.get(_amount_key(category, row_id))

        if not name and amount is None:
            continue

        if not name:
            raise ValueError(
                f"{title}: enter a name for the ₹{amount:,.2f} expense, "
                "or remove that row."
            )

        if amount is None:
            raise ValueError(
                f"{title}: enter a monthly amount for '{name}', "
                "or remove that row."
            )

        if name_key(name) in seen:
            raise ValueError(
                f"{title}: '{name}' appears more than once. "
                "Each expense name can be used only once."
            )
        seen.add(name_key(name))

        expenses[name] = float(amount)

    return expenses


# -------------------------------
# Loading the saved profile into the form
# -------------------------------
# "profile_saved_snapshot" is the saved profile this form was last loaded
# from (or saved as). Comparing it with the database shows whether the
# profile was changed elsewhere, for example by the AI Financial Assistant.

NUMBER_FIELDS = (
    "monthly_salary",
    "other_income",
    "current_savings",
    "monthly_savings_goal",
    "minimum_buffer",
)

MSG_PROFILE_REFRESHED = (
    "Your profile now shows the latest changes saved by the "
    "AI Financial Assistant."
)
MSG_PROFILE_OUTDATED = (
    "Your saved profile was changed in the AI Financial Assistant after "
    "this page was loaded, and this page has unsaved edits. To avoid "
    "overwriting those changes, saving is blocked until you load the latest "
    "saved profile. Loading it replaces the unsaved edits on this page."
)
MSG_SAVE_BLOCKED = (
    "Nothing was saved: your saved profile changed after this page was "
    "loaded. Click 'Load latest saved profile' at the top of this page, "
    "then make your edits again."
)


def read_saved_profile():
    """Return the user's saved profile. On an error, show it and stop."""
    try:
        with open_user_repository() as repository:
            return repository.get_profile()

    except DATA_ERRORS as error:
        # Do not show a form that might be out of date: submitting it could
        # overwrite the user's saved profile.
        handle_repository_error(error)
        st.stop()


def load_profile_into_form(profile):
    """Show a saved profile in the form and remember it as the saved copy.

    Call only before the form's widgets are drawn in this run.
    """
    for field_name in NUMBER_FIELDS:
        st.session_state[field_name] = float(getattr(profile, field_name))

    # The ID counter is never reset, so new rows never reuse an old ID.
    st.session_state.setdefault("expense_next_id", 0)

    for category in EXPENSE_CATEGORIES:
        for row_id in st.session_state.get(_ids_key(category), []):
            st.session_state.pop(_name_key(category, row_id), None)
            st.session_state.pop(_amount_key(category, row_id), None)
        load_expense_rows(category, getattr(profile, category))

    st.session_state.profile_saved_snapshot = profile


def form_profile():
    """The profile the form currently shows, or None if a row is incomplete."""
    try:
        expenses = {
            category: collect_expenses(category, title)
            for category, title in EXPENSE_CATEGORIES.items()
        }
    except ValueError:
        return None

    return FinancialProfile(
        **{field_name: st.session_state[field_name] for field_name in NUMBER_FIELDS},
        **expenses,
    )


# -------------------------------
# 1. Application heading
# -------------------------------

st.title("💰 Agentic Financial Planning & Simulation")
st.subheader("Financial Setup")

st.caption(
    "Enter your financial details below. "
    "Refer to the sidebar for instructions and supported features."
)

# -------------------------------
# 2. Sidebar instructions
# -------------------------------

with st.sidebar:
    st.header("How to use this application")

    st.write(
        "Complete your financial profile on this page. "
        "The AI Financial Assistant will use these details "
        "to analyse your financial situation."
    )

    st.divider()

    st.subheader("Supported features")

    st.markdown("""
    - View your financial profile
    - Add or modify monthly expenses
    - Test hypothetical expenses
    - Save financial events
    - Compare financial scenarios
    - Find affordable monthly commitments
    """)

    st.info(
        "All simulations are illustrative and "
        "are not professional financial advice."
    )

# -------------------------------
# 3. The signed-in user's saved values
# -------------------------------
# Loaded once per login (logging in clears the session state). A new user
# has an empty profile: zero amounts and no expenses.

if "profile_form_initialized" not in st.session_state:
    load_profile_into_form(read_saved_profile())
    st.session_state.profile_form_initialized = True
    st.session_state.pop("profile_check_needed", None)   # just loaded

# The Assistant page sets "profile_check_needed" whenever a message is sent,
# because its tools can change the saved profile. Compare the saved profile
# with the copy this form was loaded from.
if st.session_state.get("profile_check_needed"):
    latest_profile = read_saved_profile()
    del st.session_state["profile_check_needed"]

    if latest_profile != st.session_state.profile_saved_snapshot:
        if form_profile() == st.session_state.profile_saved_snapshot:
            # No unsaved edits on this page: show the latest saved values.
            load_profile_into_form(latest_profile)
            st.info(MSG_PROFILE_REFRESHED)
        else:
            # Keep the unsaved edits, but do not let them overwrite the
            # newer saved profile (the Submit check below refuses that).
            st.session_state.profile_outdated = True

if st.session_state.get("profile_outdated"):
    st.warning(MSG_PROFILE_OUTDATED)

    if st.button("Load latest saved profile", key="reload_profile_button"):
        load_profile_into_form(read_saved_profile())
        del st.session_state["profile_outdated"]
        st.rerun()

# -------------------------------
# 4. Income details
# -------------------------------

st.header("1. Income Details")

col1, col2, col3 = st.columns(3)

with col1:
    st.number_input(
        "Monthly Salary (₹)",
        min_value=0.0,
        step=1000.0,
        format="%.2f",
        key="monthly_salary",
        persist_state=PERSIST,
    )

with col2:
    st.number_input(
        "Other Monthly Income (₹)",
        min_value=0.0,
        step=1.0,
        format="%.2f",
        key="other_income",
        persist_state=PERSIST,
    )

with col3:
    st.number_input(
        "Current Savings (₹)",
        min_value=0.0,
        step=1.0,
        format="%.2f",
        key="current_savings",
        persist_state=PERSIST,
    )

# -------------------------------
# 5. Expense details
# -------------------------------

st.header("2. Monthly Expenses")

st.caption(
    "Type a name and a monthly amount for each expense. "
    "Use + Add Expense for a new row and the bin button to remove one."
)

for category, title in EXPENSE_CATEGORIES.items():
    render_expense_category(category, title)

# -------------------------------
# 6. Savings targets
# -------------------------------

st.header("3. Savings Targets")

col1, col2 = st.columns(2)

with col1:
    st.number_input(
        "Monthly Savings Goal (₹)",
        min_value=0.0,
        step=1.0,
        format="%.2f",
        key="monthly_savings_goal",
        persist_state=PERSIST,
    )

with col2:
    st.number_input(
        "Minimum Emergency Buffer (₹)",
        min_value=0.0,
        step=1.0,
        format="%.2f",
        key="minimum_buffer",
        persist_state=PERSIST,
    )

# -------------------------------
# 7. Submit button
# -------------------------------

st.divider()

if st.session_state.get("profile_outdated"):
    st.error(MSG_SAVE_BLOCKED)

if st.button("Submit Financial Profile", type="primary", width="stretch"):

    # Check every expense row first. An incomplete row or a repeated name
    # stops here, before anything is saved, so the saved profile is kept.
    try:
        expenses = {
            category: collect_expenses(category, title)
            for category, title in EXPENSE_CATEGORIES.items()
        }
    except ValueError as error:
        st.error(str(error))
        st.stop()

    profile_data = {
        "monthly_salary": st.session_state.monthly_salary,
        "other_income": st.session_state.other_income,
        "current_savings": st.session_state.current_savings,
        **expenses,
        "monthly_savings_goal": st.session_state.monthly_savings_goal,
        "minimum_buffer": st.session_state.minimum_buffer,
    }

    # Save to the signed-in user's own repository. The repository checks
    # every value (and refuses the same expense name in two categories)
    # and saves all-or-nothing.
    changed_elsewhere = False
    try:
        with open_user_repository() as repository:
            # Never overwrite a newer saved profile (for example one changed
            # by the Assistant after this page was loaded) with this form.
            if repository.get_profile() != st.session_state.profile_saved_snapshot:
                changed_elsewhere = True
            else:
                saved_profile = repository.replace_profile(
                    FinancialProfile(**profile_data)
                )

    except DATA_ERRORS as error:
        handle_repository_error(error)

    except Exception:
        st.error("Could not save your financial profile. Please try again.")

    else:
        if changed_elsewhere:
            # Nothing was saved. Show the warning and the reload button.
            st.session_state.profile_outdated = True
            st.rerun()

        # Reached only when the save succeeded: remember what is saved now,
        # then open the AI Financial Assistant. On any error above, the user
        # stays on this page.
        st.session_state.profile_saved_snapshot = saved_profile
        st.switch_page(ASSISTANT_PAGE)
