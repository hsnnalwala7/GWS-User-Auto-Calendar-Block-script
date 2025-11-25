"""
Organization-Wide Calendar Blocker
============================================
Automatically blocks holidays from the Holidays calendar for all users in the organization.
Creates "Busy" all-day events so no meetings can be scheduled on company holidays.

Supports:
- DEV mode: Uses Apps Script dev endpoint for service account
- PRODUCTION mode: Uses service account JSON from environment variable
"""

import os
import json
import re
import requests
import hashlib
from dotenv import load_dotenv
from datetime import datetime, timezone, timedelta
from google.oauth2.service_account import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

# ===========================
# CONFIGURATION
# ===========================
load_dotenv()

DEV_TOKEN = os.getenv("DEV_TOKEN")
APPS_SCRIPT_URL = os.getenv("APPS_SCRIPT_URL")
ADMIN_USER = os.getenv("ADMIN_USER")

# Source Holidays Calendar ID from which to sync holidays
SOURCE_CALENDAR_ID = os.getenv("SOURCE_CALENDAR_ID")

# **TEST MODE: Set to test email to test on test account only**
# Set to None to run for all users in the organization
TEST_TARGET_USERS = [
                    #"test.emailid@domain.com"
                    ]
# Scopes needed for this script
SCOPES = [
    "https://www.googleapis.com/auth/admin.directory.user",  # To list all users
    "https://www.googleapis.com/auth/admin.directory.group",  # To get group members
    "https://www.googleapis.com/auth/calendar",              # To read source calendar
    "https://www.googleapis.com/auth/calendar.events"        # To create events on user calendars
]


TIMEZONE = "America/Los_Angeles"  # Set to your organization's timezone

# ===========================
# DEV MODE: Fetch service account from Apps Script
# ===========================
def fetch_service_account_dev():
    """
    Fetches service account credentials from Apps Script dev endpoint.
    Used in development mode only.
    """
    dev_token = os.getenv("DEV_TOKEN")
    if not dev_token:
        raise EnvironmentError("DEV_TOKEN environment variable not set for dev mode.")
    
    try:
        params = {
            "action": "getServiceAccount",
            "dev_token": dev_token
        }
        resp = requests.get(APPS_SCRIPT_URL, params=params)
        resp.raise_for_status()
        
        if resp.headers.get("content-type", "").startswith("application/json"):
            return resp.json()
        else:
            print("Non-JSON response body:\n", resp.text[:500])
            raise RuntimeError("Expected JSON but got non-JSON response from Apps Script.")
    except requests.exceptions.RequestException as e:
        raise RuntimeError(f"Failed to call Apps Script dev endpoint: {e}")


# ===========================
# PRODUCTION MODE: Load service account from environment
# ===========================
def load_service_account_info():
    """
    Loads service account credentials from GOOGLE_CREDENTIALS_JSON environment variable.
    Used in production mode (e.g., GitHub Actions).
    """
    raw = os.getenv("GOOGLE_CREDENTIALS_JSON")
    if not raw:
        raise ValueError("GOOGLE_CREDENTIALS_JSON environment variable not set")
    return json.loads(raw)


# ===========================
# GET ALL ORGANIZATION USERS
# ===========================
def get_all_org_users(admin_service):
    """
    Retrieves all users in the organization.
    
    Args:
        admin_service: Google Admin Directory API service object
    
    Returns:
        List of user email addresses
    """
    print("[INFO] Fetching all users in the organization...")
    users = []
    page_token = None
    
    try:
        while True:
            results = admin_service.users().list(
                customer='my_customer',  # Current domain
                maxResults=500,
                pageToken=page_token,
                orderBy='email'
            ).execute()
            
            users.extend(results.get('users', []))
            page_token = results.get('nextPageToken')
            
            if not page_token:
                break
        
        user_emails = [user['primaryEmail'] for user in users]
        print(f"[SUCCESS] Found {len(user_emails)} users in the organization")
        return user_emails
    
    except HttpError as e:
        print(f"[ERROR] Failed to fetch users: {e}")
        raise


# ===========================
# GET HOLIDAYS FROM SOURCE CALENDAR
# ===========================
def get_holidays_from_calendar(calendar_service, year=None):
    """
    Fetches all holiday events from the Holidays calendar for the specified year.
    
    Args:
        calendar_service: Google Calendar API service object
        year: Year to fetch holidays for (defaults to current year)
    
    Returns:
        List of holiday event dictionaries
    """
    if year is None:
        year = datetime.now().year
    
    # Get events for the entire year in UTC
    time_min = f"{year}-01-01T00:00:00Z"
    time_max = f"{year + 1}-01-01T23:59:59Z"
    
    print(f"[INFO] Fetching holidays from source calendar for year {year}...")
    
    try:
        events_result = calendar_service.events().list(
            calendarId=SOURCE_CALENDAR_ID,
            timeMin=time_min,
            timeMax=time_max,
            singleEvents=True,
            orderBy='startTime',
        ).execute()
        
        events = events_result.get('items', [])
        print(f"[SUCCESS] Found {len(events)} holiday events")
        
        return events
    
    except HttpError as e:
        print(f"[ERROR] Failed to fetch holidays from calendar: {e}")
        print(f"[ERROR] Make sure the calendar ID '{SOURCE_CALENDAR_ID}' is correct")
        print(f"[ERROR] and that the service account has access to it")
        raise
# ===========================
# MAKE STABLE EVENT ID FOR HOLIDAY
# ===========================

def make_event_id(summary: str, event_date: str) -> str:
    """
    Build a stable Google Calendar eventId for one holiday on one date.

    Google requirements:
    - length 5-1024
    - only digits 0-9 and letters a-v (base32hex)
    We satisfy this by hashing (date + summary) with SHA-1 and using the hex
    (0-9, a-f), which is a valid subset.
    """
    raw = f"{event_date}|{summary}".lower()
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()  # 40 chars, 0–9a–f
    return digest


# ===========================
# CREATE BUSY EVENT ON USER CALENDAR
# ===========================
def create_busy_event(calendar_service, user_email, holiday_event):
    """
    Creates a "Busy" full-day timed event (12:00 AM - 11:59:59 PM) on a user's calendar.

    Returns:
        True  -> event was created
        False -> event already existed (409 conflict)
        None  -> some other error occurred
    """
    try:
        # Extract event details
        summary = holiday_event.get('summary', 'Holiday')
        description = holiday_event.get(
            'description',
            'Company holiday - Office closed'
        )

        # Get the date (YYYY-MM-DD format)
        if 'date' in holiday_event['start']:
            event_date = holiday_event['start']['date']
        else:
            # If it's a timed event, convert to date only
            event_datetime = holiday_event['start']['dateTime']
            event_date = event_datetime.split('T')[0]

        # Deterministic event ID: same (summary + date) => same event, per calendar
        event_id = make_event_id(summary, event_date)

        event_body = {
            "id": event_id,   # <--- key line: idempotency
            "summary": summary,
            "description": f"{description}\n\nAutomatically blocked by Holidays calendar.",
            "start": {
                "dateTime": f"{event_date}T00:00:00",
                "timeZone": TIMEZONE,
            },
            "end": {
                "dateTime": f"{event_date}T23:59:59",
                "timeZone": TIMEZONE,
            },
            "transparency": "opaque",  # Shows as Busy
            "visibility": "default",
            "source": {
                "title": "Organization Holidays",
                "url": f"https://calendar.google.com/calendar/embed?src={SOURCE_CALENDAR_ID}",
            },
        }

        created_event = calendar_service.events().insert(
            calendarId=user_email,
            body=event_body,
        ).execute()

        print(f"[SUCCESS] Created '{summary}' on {event_date} for {user_email}")
        return True

    except HttpError as e:
        # 409 = event with this id already exists on that user's calendar
        if e.resp.status == 409:
            print(f"[SKIP] Event '{summary}' on {event_date} already exists for {user_email}")
            return False
        else:
            print(f"[ERROR] Failed to create event for {user_email}: {e}")
            return None


# ===========================
# MAIN FUNCTION
# ===========================
def main():
    """
    Main execution flow:
    1. Load service account credentials (dev or production mode)
    2. Get all users in the organization
    3. Fetch holidays from Holidays calendar
    4. Create busy events on each user's calendar for each holiday
    """
    print("=" * 60)
    print("Organization-Wide Calendar Blocker")
    print("=" * 60)
    
    # Determine dev/production mode
    use_dev = os.getenv("USE_DEV", "").lower() == "true"
    
    # Load service account credentials
    if use_dev:
        print("[INFO] Running in DEV mode using Apps Script dev endpoint.")
        dev_payload = fetch_service_account_dev()
        
        if "raw_text" in dev_payload:
            raise RuntimeError("Apps Script did not return valid JSON.")
        service_account_info = dev_payload
    else:
        print("[INFO] Running in PRODUCTION mode using environment credentials.")
        service_account_info = load_service_account_info()
    
    # Create credentials with domain-wide delegation
    creds = Credentials.from_service_account_info(
        service_account_info,
        scopes=SCOPES
    )
    delegated_creds = creds.with_subject(ADMIN_USER)
    
    # Build API service objects
    admin_service = build('admin', 'directory_v1', credentials=delegated_creds)
    calendar_service = build('calendar', 'v3', credentials=delegated_creds)
    
    # Get all users in organization (or just test user)
    # =========================================================================
    # USER SELECTION LOGIC
    # =========================================================================
    if 'TEST_TARGET_USERS' in globals() and TEST_TARGET_USERS:
        print(f"[INFO] TEST MODE ACTIVE")
        print(f"[INFO] Running for {len(TEST_TARGET_USERS)} specific user(s):")
        for u in TEST_TARGET_USERS:
            print(f"   - {u}")
        user_emails = TEST_TARGET_USERS
    else:
        print(f"[INFO] PRODUCTION MODE: Fetching ALL organization users...")
        user_emails = get_all_org_users(admin_service)
    
    if not user_emails:
        print("[WARNING] No users found in the organization. Exiting.")
        return
    
    # Get holidays from source calendar
    current_year = datetime.now().year
    holidays = get_holidays_from_calendar(calendar_service, year=current_year)
    
    if not holidays:
        print("[WARNING] No holidays found in the source calendar. Exiting.")
        return
    
    # Statistics
    total_users = len(user_emails)
    total_holidays = len(holidays)
    successful_blocks = 0
    skipped_blocks = 0
    failed_blocks = 0
    
    print("\n" + "=" * 60)
    print(f"Starting to block {total_holidays} holidays for {total_users} users...")
    print("=" * 60 + "\n")
    
    # For each holiday, create events on all user calendars
    for idx, holiday in enumerate(holidays, 1):
        holiday_name = holiday.get('summary', 'Holiday')
        holiday_date = holiday['start'].get('date', holiday['start'].get('dateTime', '').split('T')[0])
        print(f"\n[{idx}/{total_holidays}] Processing: {holiday_name} ({holiday_date})")
        print("-" * 60)
        
        for user_email in user_emails:
            result = create_busy_event(calendar_service, user_email, holiday)

            if result is True:
                successful_blocks += 1       # created now
            elif result is False:
                skipped_blocks += 1          # already existed (409)
            else:
                failed_blocks += 1           # real error

    
    # Final summary
    print("\n" + "=" * 60)
    print("EXECUTION SUMMARY")
    print("=" * 60)
    print(f"Total Users:           {total_users}")
    print(f"Total Holidays:        {total_holidays}")
    print(f"Maximum Possible:      {total_users * total_holidays}")
    print(f"Successfully Created:  {successful_blocks}")
    print(f"Already Existed:       {skipped_blocks}")
    print(f"Failed:                {failed_blocks}")
    print("=" * 60)
    print("[DONE] Calendar blocking complete!")


if __name__ == "__main__":
    main()