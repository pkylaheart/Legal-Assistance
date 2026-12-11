"""
Fills the database with demo accounts and sample requests.

Run:  python manage.py seed_demo
"""
import datetime
import random

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand
from django.utils import timezone

from core.data import VALID_TOWNS, PRACTICE_AREAS, TIME_SLOTS
from core.models import (FAQ, ContactMessage, Feedback, IdVerification, LegalRequest, Message, OfficeClosure, Profile, StatusHistory,
                         SupportChat, SupportMessage, notify)
from core.schedule import day_state
from core.supportbot import GREETING, HANDOFF_SYS

PASSWORD = "demo12345"


PHONE_COUNTER = [4567]


DEMO_USERNAMES = ["attyshine", "staff", "maria", "juan", "ana", "jose", "liza", "rico", "grace"]


def make_user(username, first, last, role, city="", staff=False, superuser=False):
    """Create a demo account. An account that already exists is left exactly as it is (nothing is overwritten)."""
    PHONE_COUNTER[0] += 1
    user, created = User.objects.get_or_create(username=username)
    if created:
        user.first_name, user.last_name = first, last
        user.email = f"{username}@example.com"
        user.is_staff = staff or superuser
        user.is_superuser = superuser
        user.set_password(PASSWORD)
        user.save()
        Profile.objects.update_or_create(user=user, defaults={
            "role": role, "city": city, "phone": f"0917123{PHONE_COUNTER[0]:04d}",
            "phone_verified": True, "email_verified": username == "maria",
        })
    return user


def next_open_days(count):
    days, day = [], timezone.localdate() + datetime.timedelta(days=1)
    while len(days) < count:
        if day_state(day) in ("open", "few"):
            days.append(day)
        day += datetime.timedelta(days=1)
    return days


class Command(BaseCommand):
    help = "Create demo accounts and sample legal requests (safe to run again: nothing that exists is deleted or overwritten)"

    def add_arguments(self, parser):
        parser.add_argument("--reset", action="store_true",
                            help="Rebuild the demo accounts' sample data. Other people's data is never touched.")

    def handle(self, *args, **options):
        random.seed(7)
        if options["reset"]:
            LegalRequest.objects.filter(user__username__in=DEMO_USERNAMES).delete()
            SupportChat.objects.filter(user__username__in=DEMO_USERNAMES).delete()

        atty = make_user("attyshine", "Sunshine", "Abcede", "attorney", superuser=True)
        staff = make_user("staff", "Legal", "Staff", "staff", staff=True)
        maria = make_user("maria", "Maria", "Santos", "citizen", "Ibabang Dupay")

        citizens = [maria]
        names = [("juan", "Juan", "Dela Cruz"), ("ana", "Ana", "Reyes"), ("jose", "Jose", "Ramos"),
                 ("liza", "Liza", "Mendoza"), ("rico", "Rico", "Villanueva"), ("grace", "Grace", "Aquino")]
        for username, first, last in names:
            citizens.append(make_user(username, first, last, "citizen", random.choice(sorted(VALID_TOWNS))))

        # Demo-only booking access: create a reviewed verification record for seeded
        # demo citizens without inventing or attaching fake ID photographs. Existing
        # real/pending/rejected verification records are never overwritten.
        demo_reviewed_at = timezone.now()
        for citizen in citizens:
            IdVerification.objects.get_or_create(
                user=citizen,
                defaults={
                    "id_type": "UMID",
                    "front": "",
                    "back": "",
                    "how": "upload",
                    "status": IdVerification.VERIFIED,
                    "submitted_at": demo_reviewed_at,
                    "reviewed_at": demo_reviewed_at,
                    "reviewed_by": staff,
                },
            )

        if LegalRequest.objects.filter(user__username__in=DEMO_USERNAMES).exists():
            self.seed_extras(maria, staff)
            self.stdout.write(self.style.WARNING("Demo requests are already in the database, so nothing was added or changed."))
            self.stdout.write("(To rebuild only the demo accounts' sample data: python manage.py seed_demo --reset)")
            self.stdout.write("Demo citizen ID checks are present where no earlier verification existed.")
            return

        samples = {
            "ask": [("Can my employer keep my final pay?", "I resigned last month and my employer has not released my final pay."),
                    ("Can my landlord keep my deposit?", "I moved out and left the unit clean, but the landlord will not return my deposit."),
                    ("How do I get child support?", "My child's father stopped giving support. What can I do?"),
                    ("What do I do if I was scammed online?", "I paid for an item online but it never arrived and the seller blocked me.")],
            "complain": [("Juan Cruz (neighbor)", "My neighbor keeps shouting threats at me and my family."),
                         ("R&M Hardware Supply", "I was told to stop working without notice and my last 2 salaries were not paid."),
                         ("ABC Lending", "Their collectors keep harassing me and posting about my debt on Facebook.")],
            "book": ["I need help understanding my land title.", "I want to talk about annulment.", "I need advice about a contract I signed."],
        }
        statuses = {
            "ask": ["Submitted", "Under review", "Answered", "Closed"],
            "complain": ["Submitted", "Under review", "Need more info", "Action in progress", "Resolved"],
            "book": ["Submitted", "Under review", "Scheduled", "Completed"],
        }

        now = timezone.now()
        open_days = next_open_days(10)
        made = 0
        for i in range(36):
            kind = random.choice(["ask", "ask", "complain", "book"])
            citizen = maria if i < 3 else random.choice(citizens)
            area = random.choice(PRACTICE_AREAS)["name"]
            req = LegalRequest(user=citizen, kind=kind, practice_area=area, status=random.choice(statuses[kind]))
            if kind == "ask":
                req.title, req.details = random.choice(samples["ask"])
            elif kind == "complain":
                req.against, req.details = random.choice(samples["complain"])
                req.title = f"Complaint against {req.against}"
                req.incident_date = (now - datetime.timedelta(days=random.randint(5, 40))).date()
                req.incident_place = "Lucena City"
                req.outcome_wanted = "Demand letter"
            else:
                req.details = random.choice(samples["book"])
                req.mode = "In person"
                day = open_days[i % len(open_days)]
                taken = LegalRequest.objects.filter(kind="book", appointment_date=day).values_list("appointment_time", flat=True)
                free = [t for t in TIME_SLOTS if t not in taken]
                if not free:
                    continue
                req.appointment_date, req.appointment_time = day, free[0]
                req.title = f"Consultation on {day:%b %d, %Y}"
            req.save()

            created = now - datetime.timedelta(days=random.randint(0, 170), hours=random.randint(0, 20))
            first_response = None
            if req.status != "Submitted":
                first_response = created + datetime.timedelta(hours=random.randint(2, 60))
            LegalRequest.objects.filter(pk=req.pk).update(created_at=created, first_response_at=first_response)

            # Status history: how the request moved from step to step
            steps = statuses[kind]
            reached = steps[: steps.index(req.status) + 1] if req.status in steps else ["Submitted", req.status]
            previous = ""
            for step_no, step in enumerate(reached):
                entry = StatusHistory.objects.create(request=req, old_status=previous, new_status=step,
                                                     changed_by=citizen if step_no == 0 else staff)
                StatusHistory.objects.filter(pk=entry.pk).update(created_at=created + datetime.timedelta(hours=step_no * 20))
                previous = step
            if req.status in ("Resolved", "Completed", "Closed") and random.random() < 0.7:
                Feedback.objects.create(request=req, rating=random.choice([4, 5, 5, 5, 3]), comment="Thank you for the help!")

            Message.objects.create(request=req, sender=citizen, role="citizen", text=req.details)
            if first_response:
                Message.objects.create(request=req, sender=staff, role="staff",
                                       text="Good day! We received your concern. Could you tell us a bit more about what happened?")
            if req.status in ("Answered", "Closed", "Action in progress", "Resolved"):
                Message.objects.create(request=req, sender=atty, role="attorney",
                                       text="Thank you for the details. Based on what you shared, here are your options...")
            if citizen == maria and first_response:
                notify(maria, f'The Legal Assistance Team replied to "{req.title}"', req)
            made += 1

        self.seed_extras(maria, staff)
        self.stdout.write(self.style.SUCCESS(f"Created {made} sample requests."))
        self.stdout.write("Demo accounts (password for all: demo12345):")
        self.stdout.write("  attyshine  -> Atty. Shine (attorney, can open /staff/ and /admin/)")
        self.stdout.write("  staff      -> Legal Assistance staff (/staff/)")
        self.stdout.write("  maria      -> Citizen")

    def seed_extras(self, maria, staff):
        """FAQs, office closures, contact messages and a support chat."""
        faqs = [
            ("How do I book a consultation?", "Log in, open Appointments, pick an open day, then a time. Staff confirm it within 1–2 working days.", "book,appointment,schedule,consult"),
            ("How do I track my request?", "Go to My requests. Each request shows its current status.", "track,status,request"),
            ("Do I need an account?", "Yes. Create one with your name, email and mobile number, then verify your number.", "account,register,sign up"),
            ("What are the office hours?", "Monday to Friday, 9:00 AM to 5:00 PM. Closed on weekends and holidays.", "hours,open,oras"),
            ("Where is the office?", "Sangguniang Panlungsod, Lucena City Government Complex, Brgy. Mayao Kanluran.", "where,office,address"),
            ("Is it free?", "Yes. All services on this website are free.", "free,bayad,cost,fee"),
            ("What ID should I bring?", "Bring 1 valid ID (original and photocopy) and any papers about your concern.", "id,bring,requirement,document"),
        ]
        for order, (q, a, k) in enumerate(faqs):
            FAQ.objects.get_or_create(question=q, defaults={"answer": a, "keywords": k, "order": order})

        for date, reason in [(datetime.date(2026, 12, 8), "Feast of the Immaculate Conception"),
                             (datetime.date(2026, 12, 24), "Christmas Eve"),
                             (datetime.date(2026, 12, 25), "Christmas Day"),
                             (datetime.date(2026, 12, 30), "Rizal Day"),
                             (datetime.date(2026, 12, 31), "Last day of the year")]:
            OfficeClosure.objects.get_or_create(date=date, defaults={"reason": reason})

        ContactMessage.objects.get_or_create(email="pedro@example.com", defaults=dict(
            name="Pedro Garcia", phone="09181234567", topic="General question", message="Hello, does the office accept walk-ins?"))
        ContactMessage.objects.get_or_create(email="rosa@example.com", defaults=dict(
            name="Rosa Flores", topic="Feedback", message="Thank you for helping my family last month!", is_handled=True, handled_by=staff))

        if SupportChat.objects.filter(user=maria).exists():
            return
        chat = SupportChat.objects.create(user=maria, handed_to_staff=True, assigned_to=staff)
        SupportMessage.objects.create(chat=chat, sender="bot", text=GREETING)
        SupportMessage.objects.create(chat=chat, sender="user", text="How do I book?")
        SupportMessage.objects.create(chat=chat, sender="bot", text="Log in, open Appointments, pick an open day, then a time.")
        SupportMessage.objects.create(chat=chat, sender="user", text="My employer won't pay my salary. What can I do?")
        SupportMessage.objects.create(chat=chat, sender="bot", text="That sounds like a legal question. I'll connect you to a real person.")
        SupportMessage.objects.create(chat=chat, sender="sys", text=HANDOFF_SYS)
        SupportMessage.objects.create(chat=chat, sender="staff", staff=staff, text="Good day! This is Liza from Atty. Shine's office. Please tell us what happened.")
