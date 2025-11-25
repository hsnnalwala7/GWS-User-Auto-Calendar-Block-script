# Organization-Wide Calendar Holiday Blocker

This project is a Python automation script that **automatically blocks company holidays on every user’s Google Calendar in a Google Workspace organization**. It reads events from a central “Holidays” calendar and creates **full-day “Busy” events** on each user’s primary calendar, so no one can book meetings on those days. :contentReference[oaicite:0]{index=0}

---

## 📚 Background

In some organizations, there is no simple built-in way in the Google Workspace Admin console to block all users’ calendars for company holidays. That means:

- People can still book meetings on official holidays.
- End users have to manually block their own calendars.
- Admins have to manage this manually or not at all.

This script solves that problem by:

- Reading holidays from a **central organization holiday calendar**.
- Listing all users in the domain via the **Admin SDK Directory API**.
- Creating a full-day, “Busy” event for each holiday on each user’s calendar.
- Using **stable event IDs** so rerunning the script won’t create duplicates. :contentReference[oaicite:1]{index=1}

---

## 🧩 What the Script Does (High Level)

1. Loads configuration from environment variables / `.env`. :contentReference[oaicite:2]{index=2}  
2. Determines mode:
   - **DEV mode**: fetches service account JSON from a Google Apps Script endpoint using `DEV_TOKEN` + `APPS_SCRIPT_URL`.
   - **PROD mode**: loads service account JSON from the `GOOGLE_CREDENTIALS_JSON` environment variable. :contentReference[oaicite:3]{index=3}  
3. Builds a delegated Google API client using `ADMIN_USER` as the subject, with these scopes: :contentReference[oaicite:4]{index=4}  
   - `admin.directory.user` – list all users  
   - `admin.directory.group` – (future/group use)  
   - `calendar` and `calendar.events` – read holidays, create events
4. Fetches all users in the organization (`customer='my_customer'`). :contentReference[oaicite:5]{index=5}  
5. Reads all holiday events for the current year from `SOURCE_CALENDAR_ID`. :contentReference[oaicite:6]{index=6}  
6. For each holiday and each user:
   - Builds a deterministic `eventId` from date + summary (SHA-1).
   - Creates a full-day timed event (00:00–23:59:59) in `America/Los_Angeles` marked as **Busy**.
   - If the event already exists (409 conflict), it logs and skips. :contentReference[oaicite:7]{index=7}  
7. Prints a final execution summary with counts of created, skipped, and failed events. :contentReference[oaicite:8]{index=8}  

There is also an optional `TEST_TARGET_USERS` list so you can test on a small set of accounts before running it for the whole org. :contentReference[oaicite:9]{index=9}  

---

## ⚙️ Prerequisites

### Google Workspace / Google Cloud

You’ll need:

- A **Google Workspace** domain.
- A **super admin** or admin account with permission to configure domain-wide delegation.
- A **Google Cloud project** with:
  - A **service account** with domain-wide delegation enabled.
  - The following APIs enabled:
    - **Admin SDK API**
    - **Google Calendar API**

The service account must be granted domain-wide delegation in the Admin console with at least these scopes:

- `https://www.googleapis.com/auth/admin.directory.user`
- `https://www.googleapis.com/auth/admin.directory.group`
- `https://www.googleapis.com/auth/calendar`
- `https://www.googleapis.com/auth/calendar.events` :contentReference[oaicite:10]{index=10}  

### Local Environment

- Python 3.x
- `pip`
- (Recommended) Virtual environment

Python dependencies are listed in `requirements.txt`: :contentReference[oaicite:11]{index=11}  

- `google-api-python-client`
- `google-auth`
- `python-dotenv`
- `requests`
- `python-dateutil`

---

## 📁 Project Structure

```text
.
├── calendar_block.py     # Main script
├── requirements.txt      # Python dependencies
├── .env                  # Local environment configuration (NOT committed)
└── README.md             # Project documentation


## 🔐 Configuration & Environment Variables

Configuration is loaded from environment variables, typically via a `.env` file in development.

### Common Variables (used in both modes)

| Variable | Description |
|----------|-------------|
| `USE_DEV` | `"true"` → DEV mode (fetch service account from Apps Script)<br>Anything else / unset → PROD mode |
| `ADMIN_USER` | The email of a Google Workspace admin used as the delegated subject |
| `SOURCE_CALENDAR_ID` | Calendar ID of the central holidays calendar (e.g., `en.usa#holiday@group.v.calendar.google.com` or your custom org holiday calendar) |

---

### DEV Mode (local development)

In `.env`:
```env
USE_DEV=true
DEV_TOKEN="your-dev-token-here"
APPS_SCRIPT_URL="https://script.google.com/macros/s/your-script-id/exec"
ADMIN_USER="admin@yourdomain.com"
SOURCE_CALENDAR_ID="your-holidays-calendar-id@group.calendar.google.com"
```

**DEV mode** expects the Apps Script endpoint at `APPS_SCRIPT_URL` to return service account JSON when called with `?action=getServiceAccount&dev_token=DEV_TOKEN`.

---

### PROD Mode (CI / GitHub Actions / server)

In PROD mode you do **not** use the Apps Script endpoint. Instead:

- Set `USE_DEV=false` (or omit it)
- Provide service account JSON via the environment variable:
```env
GOOGLE_CREDENTIALS_JSON='{"type": "service_account", ...}'
ADMIN_USER="admin@yourdomain.com"
SOURCE_CALENDAR_ID="your-holidays-calendar-id@group.calendar.google.com"
```

> **Note:** In GitHub Actions or other CI, `GOOGLE_CREDENTIALS_JSON` should be stored as a secret, not in a file.

---

### Testing with Specific Users (Optional)

In `calendar_block.py` you can set:
```python
TEST_TARGET_USERS = [
    "test.user1@yourdomain.com",
    "test.user2@yourdomain.com",
]
```

- If `TEST_TARGET_USERS` is **non-empty**, the script will only run for those users
- If it's **empty**, it fetches all users via the Admin Directory API

---

## 🧪 Local Setup & Running the Script

### 1. Clone the Repository
```bash
git clone https://github.com/<your-username>/<repo-name>.git
cd <repo-name>
```

### 2. Create and Activate a Virtual Environment

**Windows:**
```bash
python -m venv venv
venv\Scripts\activate
```

**macOS/Linux:**
```bash
python -m venv venv
source venv/bin/activate
```

### 3. Install Dependencies
```bash
pip install -r requirements.txt
```

### 4. Create and Fill `.env` (DEV mode example)

Create a `.env` file in the project root:
```env
USE_DEV=true
DEV_TOKEN="your-dev-token-here"
APPS_SCRIPT_URL="https://script.google.com/macros/s/your-script-id/exec"
ADMIN_USER="admin@yourdomain.com"
SOURCE_CALENDAR_ID="your-holidays-calendar-id@group.calendar.google.com"
```

### 5. Run the Script
```bash
python calendar_block.py
```

You'll see logs like:
- Fetching users
- Fetching holidays
- Creating/skipping events per user
- Final execution summary with counts of created, skipped, failed

---

## 🚀 Typical Production Flow

1. Configure and verify the script in **DEV mode** against a small `TEST_TARGET_USERS` list
2. Once confirmed:
   - Clear `TEST_TARGET_USERS` (or comment the entries out)
   - Switch to **PROD mode** (`USE_DEV` unset or false)
   - Set `GOOGLE_CREDENTIALS_JSON`, `ADMIN_USER`, and `SOURCE_CALENDAR_ID` as environment variables / secrets
3. Run it on a schedule (e.g., annually or when new holiday calendar entries are added) using:
   - GitHub Actions
   - A cron job
   - Another automation platform

> **Idempotency:** Because event IDs are deterministic, re-running the script is idempotent it will skip holidays that are already blocked on a user's calendar instead of creating duplicates.

---

## ⚠️ Notes & Warnings

- ⚠️ This script will potentially touch **every user's primary calendar** in your domain. **Test carefully** with a few accounts first.
- 🔒 Make sure your service account and delegated admin scopes are locked down and only used for this purpose.
- 🚫 **Never commit** your real `.env` or raw service account JSON to GitHub. Use `.gitignore` and CI/CD secrets.