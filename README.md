# Legal Assistance System – Atty. Shine (Ating Lucena)

A Django website where the people of Lucena City can **ask a legal question**, **file a complaint**, or **book an appointment** with Atty. Shine, and chat with her office about it.
Atty. Shine and her staff use the **staff side** to reply, update statuses, confirm schedules, and see **analytics**.

## Features

**Citizens**
- Register / log in
- Get Legal Help (dropdown): Book an appointment, File a complaint, Ask a legal question
- Appointment calendar (Mon–Fri, 9 AM – 5 PM, closed on weekends and holidays, taken slots are blocked)
- Instructions shown while filling up each form
- My Requests with a progress tracker and a Messenger-style chat per request
- Notifications (bell icon), Appointments, My Profile

**Staff / Atty. Shine** (`/staff/`)
- Analytics (`/staff/`): pick a period (30 days to all time); see requests over time, by type, by practice area
  and by city, plus resolved %, average first-reply time and citizen rating. It refreshes itself every minute.
  Work queues (needs reply, waiting, appointments) live on their own pages; exports are in Reports.
- All requests list with search and filters
- Reply in the chat (labeled **Staff** or **Attorney**), change status, confirm appointments
- Django admin at `/admin/`

## How to run it on your computer

```bash
# 1. Get the code
git clone https://github.com/pkylaheart/legal-assistance.git
cd legal-assistance

# 2. Make a virtual environment and install Django
python -m venv venv
venv\Scripts\activate        # Windows
# source venv/bin/activate   # Mac / Linux
pip install -r requirements.txt

# 3. Create the database (the tables are already described in core/migrations)
python manage.py migrate

# 4. (Optional) Add demo accounts and sample requests for the presentation
python manage.py seed_demo

# 5. Run
python manage.py runserver
```

Open http://127.0.0.1:8000

### Demo accounts (after `seed_demo`)

Citizens log in with their **email**. Staff can use their email or username. Demo citizens get an approved ID check (no photos), so they can book right away.

| Email (or username) | Password | Role |
|---|---|---|
| `attyshine@example.com` (`attyshine`) | `demo12345` | Atty. Shine (attorney, can open `/staff/` and `/admin/`) |
| `staff@example.com` (`staff`) | `demo12345` | Legal Assistance staff (`/staff/`) |
| `maria@example.com` | `demo12345` | Citizen |

## Images from Figma

Export these from the Figma file and put them in `static/img/`:

| File name | What it is |
|---|---|
| `logo.png` | "Konsehal Atty. Sunshine Abcede" logo (nav bar and footer) |
| `lawyer.png` | Atty. Shine cutout photo for "Meet Your Lawyer" |

The site still works without them (it hides the logo and uses another photo).

## Project structure

```
legalsite/        Django settings and main urls
core/
  models.py       Profile, LegalRequest, Message, Notification
  forms.py        Register, profile, and the 3 request forms
  views.py        Public pages and citizen pages
  staff_views.py  Staff pages and analytics
  schedule.py     Appointment calendar rules
  data.py         Practice areas, barangays, office hours, holidays
  management/commands/seed_demo.py   Demo data
templates/        HTML pages (base.html has the nav bar and footer)
static/           CSS, images, video
```

## Uploading to PythonAnywhere (short version)

1. Clone the repo in a PythonAnywhere Bash console and install Django.
2. Run `python manage.py makemigrations core`, `migrate`, `collectstatic`, and `seed_demo`.
3. In the **Web** tab, set the WSGI file to use `legalsite.settings`, and add a static mapping:
   `/static/` → `.../legal-assistance/staticfiles`.
   **Do not map `/media/`.** Uploaded IDs and evidence are private and are opened through `/files/<id>/`,
   which checks who is logged in.
4. In the WSGI file, before the Django lines, set the secrets:
   `os.environ["DJANGO_SECRET_KEY"] = "a-long-random-text"` and `os.environ["DJANGO_DEBUG"] = "0"`.
   For real text messages also set `SEMAPHORE_API_KEY`.
5. Add your site address to `ALLOWED_HOSTS` in `legalsite/settings.py`.
6. Also set these in the WSGI file:
   - `SITE_URL` = your site address (for example `https://yourname.pythonanywhere.com`). The links in emails and texts use it.
   - `EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"` with `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`,
     `EMAIL_HOST_PASSWORD` and `DEFAULT_FROM_EMAIL`. Without these, emails are only printed to the server log.
   - `SMS_DEMO_SHOW_CODE = "0"` before real use. While it is `1`, the phone code is shown on screen (demo only).
7. In the **Tasks** tab, add two scheduled tasks (use the full path to `manage.py`):
   - Daily: `python manage.py send_reminders` (emails tomorrow's appointment reminders).
   - Weekly: `python manage.py send_weekly_summary` (the weekly summary for staff who switched it on).

## How the two sides stay connected

- **Live updates.** Every open page asks `/live/pulse/` every 4 seconds for a short code that changes when any data
  changes. Only then does the page re-fetch itself and swap in the parts marked `data-live` (a full check also runs
  every 60 seconds). Parts marked `data-live-reload` reload the whole page instead, but never while someone is typing.
  This is polling, not websockets, because PythonAnywhere runs the site as a normal WSGI app.
- **ID check.** The citizen uploads the front and back of an ID, which goes to staff as "pending" (ID verification
  page). Staff approve or reject it with a reason. The citizen is notified, and their booking page unlocks or shows the
  reason. A citizen can only book after the ID is approved.
- **Ratings.** When a request is finished (Closed, Completed or Resolved), the citizen can rate it once from the request
  page. The rating shows on the staff Feedback page and in Analytics.
- **Closed days.** When staff close a day, citizens already booked on that day are notified, and their Appointments
  page asks them to pick a new time.


## Database tables

| Table | What it stores |
|---|---|
| User (Django) | Username, name, email, hashed password |
| Profile | Phone, barangay, address, role, phone verified, email verified |
| LegalRequest | Questions, complaints and appointments |
| Message | Chat between the citizen and staff for each request |
| Notification | Alerts (the dot on the bell) |
| StatusHistory | Every status change, who made it and when (audit trail, analytics) |
| Attachment | Uploaded IDs, evidence and documents (private) |
| VerificationCode | 6-digit codes for phone, email and password reset (stored hashed) |
| LoginAttempt | Every login try, used to block too many wrong passwords |
| ContactMessage | Messages from the Contact page |
| FAQ | Questions and answers for the support chat |
| SupportChat / SupportMessage | Floating support chat and handoff to staff |
| OfficeClosure | Holidays and days off, blocked on the booking calendar |
| Feedback | 1–5 rating after a request is finished |

To look at the data: open `/admin/`, or open `db.sqlite3` with **DB Browser for SQLite**.

## Security

- **Verification codes:** 6 digits, expire in 5 minutes, max 5 wrong tries, 60-second wait before resending,
  max 5 codes per hour. Codes are stored hashed. While testing, codes are printed in the terminal.
- **One number per account:** a mobile number that is already verified can't be used by another account.
- **Login limit:** 5 wrong passwords = blocked for 15 minutes (per username and per IP).
- **Forgot password** never says whether an account exists.
- **CSRF:** every form has `{% csrf_token %}` and Django's CSRF middleware is on.
- **XSS:** Django templates escape everything people type. We never use `|safe` on user text.
- **SQL injection:** all database work goes through the Django ORM (no raw SQL).
- **Access control:** citizens only see their own requests and files; staff pages use `staff_required`;
  uploaded files are not public.
- **Passwords:** hashed by Django, minimum 8 characters, common and all-number passwords are rejected.
- **Settings:** the secret key and DEBUG come from environment variables; secure cookies and HTTPS when online.
- **Errors:** friendly 404, 403, CSRF and 500 pages; technical details go to the log, not the screen.
