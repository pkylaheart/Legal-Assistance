from django.contrib.auth.models import User
import shutil
import tempfile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from django.urls import reverse

import datetime

from .data import HOLIDAYS
from .models import (ActivityLog, BlockedSlot, IdVerification, LegalRequest, Message, Notification, OfficeClosure,
                     StatusHistory, get_profile)
from .schedule import free_slots, is_bookable, today


def make(username, role, staff=False, superuser=False):
    u = User.objects.create_user(username, f"{username}@example.com", "pass12345", first_name=username.title(),
                                 is_staff=staff or superuser, is_superuser=superuser)
    p = get_profile(u)
    p.role, p.phone_verified = role, True
    p.save()
    return u


class StaffPortalAccessTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.citizen = make("maria", "citizen")
        cls.staff = make("staff1", "staff", staff=True)
        cls.atty = make("atty", "attorney", superuser=True)
        cls.req = LegalRequest.objects.create(user=cls.citizen, kind="ask", practice_area="Family Law",
                                              title="Question", details="Help please")

    PAGES = ["staff_dashboard", "staff_requests", "staff_appointments", "staff_activity"]

    def test_anonymous_goes_to_login(self):
        for name in self.PAGES:
            r = self.client.get(reverse(name))
            self.assertEqual(r.status_code, 302, name)
            self.assertIn("/login/", r["Location"])

    def test_citizen_is_blocked_on_the_server(self):
        self.client.force_login(self.citizen)
        for name in self.PAGES:
            self.assertEqual(self.client.get(reverse(name)).status_code, 403, name)
        self.assertEqual(self.client.get(reverse("staff_request_detail", args=[self.req.pk])).status_code, 403)
        r = self.client.post(reverse("staff_request_detail", args=[self.req.pk]), {"action": "status", "status": "Closed"})
        self.assertEqual(r.status_code, 403)
        self.req.refresh_from_db()
        self.assertEqual(self.req.status, "Submitted")

    def test_staff_and_attorney_can_open_pages(self):
        for user in (self.staff, self.atty):
            self.client.force_login(user)
            for name in self.PAGES:
                self.assertEqual(self.client.get(reverse(name)).status_code, 200, (user.username, name))

    def test_inactive_staff_is_blocked(self):
        self.staff.is_active = False
        self.staff.save()
        self.client.force_login(self.staff)   # the session is rejected because the account is inactive
        self.assertEqual(self.client.get(reverse("staff_dashboard")).status_code, 302)


class ActivityLogTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.citizen = make("maria", "citizen")
        cls.staff = make("staff1", "staff", staff=True)
        cls.req = LegalRequest.objects.create(user=cls.citizen, kind="complain", practice_area="Family Law",
                                              title="Complaint", details="Details")

    def setUp(self):
        self.client.force_login(self.staff)
        self.url = reverse("staff_request_detail", args=[self.req.pk])

    def test_reply_is_logged_with_staff_member_and_time(self):
        self.client.post(self.url, {"action": "reply", "text": "We are looking into it."})
        log = ActivityLog.objects.get()
        self.assertEqual((log.action, log.actor, log.target), ("request_reply", self.staff, self.req.reference))
        self.assertIsNotNone(log.created_at)
        self.assertTrue(Message.objects.filter(request=self.req, role="staff").exists())

    def test_status_change_is_logged_once_and_unchanged_status_is_not(self):
        self.client.post(self.url, {"action": "status", "status": "Action in progress"})
        self.client.post(self.url, {"action": "status", "status": "Action in progress"})
        logs = ActivityLog.objects.filter(action="request_status")
        self.assertEqual(logs.count(), 1)
        self.assertIn("Action in progress", logs[0].detail)

    def test_activity_page_lists_filters_and_paginates(self):
        for i in range(30):
            ActivityLog.objects.create(actor=self.staff, actor_name="Staff1", action="faq", target=f"FAQ {i}")
        ActivityLog.objects.create(actor=self.staff, actor_name="Staff1", action="id_decision", target="maria")
        r = self.client.get(reverse("staff_activity"))
        self.assertEqual(len(r.context["page"]), 25)
        r = self.client.get(reverse("staff_activity"), {"action": "id_decision"})
        self.assertEqual([a.target for a in r.context["page"]], ["maria"])
        r = self.client.get(reverse("staff_activity"), {"action": "bogus", "who": "x"})
        self.assertEqual(r.status_code, 200)

    def test_activity_page_is_read_only(self):
        self.assertEqual(self.client.post(reverse("staff_activity")).status_code, 200)
        self.assertEqual(ActivityLog.objects.count(), 0)


class CitizenSideStillWorksTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.citizen = make("maria", "citizen")
        cls.other = make("juan", "citizen")
        cls.staff = make("staff1", "staff", staff=True)
        cls.req = LegalRequest.objects.create(user=cls.citizen, kind="ask", practice_area="Family Law",
                                              title="Q", details="D")

    def test_public_and_citizen_pages(self):
        for name in ("home", "about", "contact", "login", "announcements"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)
        self.client.force_login(self.citizen)
        for name in ("my_requests", "appointments", "messages_inbox", "profile", "choose_help"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)
        self.assertEqual(self.client.get(reverse("request_detail", args=[self.req.pk])).status_code, 200)

    def test_citizen_cannot_see_another_citizens_request(self):
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(reverse("request_detail", args=[self.req.pk])).status_code, 404)

    def test_after_login_sends_staff_to_dashboard(self):
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(reverse("after_login"))["Location"], reverse("staff_dashboard"))


class RequestManagementTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.maria = make("maria", "citizen")
        cls.juan = make("juan", "citizen")
        cls.staff = make("staff1", "staff", staff=True)
        cls.staff2 = make("staff2", "staff", staff=True)
        cls.r1 = LegalRequest.objects.create(user=cls.maria, kind="complain", practice_area="Family Law",
                                             title="Noise complaint", details="d")
        cls.r2 = LegalRequest.objects.create(user=cls.juan, kind="ask", practice_area="Labor Law",
                                             title="Unpaid wages", details="d", status="Closed")
        Message.objects.create(request=cls.r1, sender=cls.maria, role="citizen", text="hello")

    def setUp(self):
        self.client.force_login(self.staff)
        self.url = reverse("staff_request_detail", args=[self.r1.pk])

    def refs(self, **params):
        r = self.client.get(reverse("staff_requests"), params)
        return [x.reference for x in r.context["page"]]

    def test_search_by_reference_and_citizen_name(self):
        self.assertEqual(self.refs(q=self.r1.reference), [self.r1.reference])
        self.assertEqual(self.refs(q="Juan"), [self.r2.reference])
        self.assertEqual(self.refs(q="Maria"), [self.r1.reference])

    def test_filters_type_status_date_assigned_needs_reply(self):
        self.assertEqual(self.refs(kind="ask"), [self.r2.reference])
        self.assertEqual(self.refs(status="Closed"), [self.r2.reference])
        self.assertEqual(len(self.refs(date_from="2000-01-01")), 2)
        self.assertEqual(self.refs(date_from="2999-01-01"), [])
        self.assertEqual(len(self.refs(date_from="not-a-date", status="bogus", kind="x", sort="zzz")), 2)  # bad input is ignored
        self.assertEqual(self.refs(needs_reply="1"), [self.r1.reference])      # closed request is not "needs reply"
        self.assertEqual(self.refs(assigned="me"), [])
        self.r1.assigned_to = self.staff
        self.r1.save(update_fields=["assigned_to"])
        self.assertEqual(self.refs(assigned="me"), [self.r1.reference])
        self.assertNotIn(self.r1.reference, self.refs(assigned="none"))

    def test_list_is_paginated(self):
        for i in range(25):
            LegalRequest.objects.create(user=self.maria, kind="ask", practice_area="Family Law", title=f"T{i}", details="d")
        r = self.client.get(reverse("staff_requests"))
        self.assertEqual(len(r.context["page"]), 20)
        self.assertEqual(len(self.client.get(reverse("staff_requests"), {"page": 2}).context["page"]), 7)

    def test_assign_logs_notifies_and_keeps_updated_time(self):
        before = LegalRequest.objects.get(pk=self.r1.pk).updated_at
        self.client.post(self.url, {"action": "assign", "staff": self.staff2.pk})
        self.r1.refresh_from_db()
        self.assertEqual(self.r1.assigned_to, self.staff2)
        self.assertEqual(self.r1.updated_at, before)
        self.assertTrue(ActivityLog.objects.filter(action="request_assign", actor=self.staff).exists())
        self.assertTrue(self.staff2.notifications.filter(request=self.r1).exists())

    def test_cannot_assign_a_citizen(self):
        self.client.post(self.url, {"action": "assign", "staff": self.juan.pk})
        self.r1.refresh_from_db()
        self.assertIsNone(self.r1.assigned_to)

    def test_request_more_info(self):
        self.client.post(self.url, {"action": "more_info", "text": "Please send a photo of the notice."})
        self.r1.refresh_from_db()
        self.assertEqual(self.r1.status, "Need more info")
        self.assertTrue(Message.objects.filter(request=self.r1, role="staff", text__contains="photo of the notice").exists())
        self.assertTrue(self.maria.notifications.filter(request=self.r1).exists())
        self.assertTrue(StatusHistory.objects.filter(request=self.r1, new_status="Need more info", changed_by=self.staff).exists())
        self.assertTrue(ActivityLog.objects.filter(action="request_status", target=self.r1.reference).exists())

    def test_more_info_needs_text_and_an_open_request(self):
        self.client.post(self.url, {"action": "more_info", "text": "   "})
        self.r1.refresh_from_db()
        self.assertEqual(self.r1.status, "Submitted")
        self.client.post(reverse("staff_request_detail", args=[self.r2.pk]), {"action": "more_info", "text": "x"})
        self.r2.refresh_from_db()
        self.assertEqual(self.r2.status, "Closed")

    def test_reply_still_moves_request_to_under_review_and_to_the_top(self):
        self.client.post(self.url, {"action": "reply", "text": "Received."})
        self.r1.refresh_from_db()
        self.assertEqual((self.r1.status, self.r1.first_response_at is not None), ("Under review", True))
        self.client.post(self.url, {"action": "reply", "text": "Another note."})   # status already moved: still bumps updated_at
        newest = LegalRequest.objects.first()
        self.assertEqual(newest, self.r1)

    def test_detail_shows_history_and_assignment(self):
        self.client.post(self.url, {"action": "status", "status": "Under review"})
        r = self.client.get(self.url)
        self.assertEqual(len(r.context["history"]), 1)
        self.assertContains(r, "Request history")
        self.assertContains(r, "Handled by")

    def test_citizen_cannot_use_new_actions(self):
        self.client.force_login(self.maria)
        for body in ({"action": "assign", "staff": self.staff.pk}, {"action": "more_info", "text": "x"}):
            self.assertEqual(self.client.post(self.url, body).status_code, 403)
        self.assertEqual(self.client.get(reverse("staff_requests")).status_code, 403)

    def test_dashboard_numbers_come_from_the_database(self):
        d = self.client.get(reverse("staff_dashboard")).context["data"]
        self.assertEqual((d["total"], d["resolved"], d["resolved_pct"]), (2, 1, 50))
        self.assertEqual(sum(d["trend"]["counts"]), 2)
        self.assertEqual(dict(d["kinds"]), {"Complaint": 1, "Legal question": 1})
        self.assertEqual(sum(n for _, n in d["areas"]), 2)

    def test_dashboard_is_analytics_only(self):
        html = self.client.get(reverse("staff_dashboard")).content.decode()
        for removed in ("Needs your attention", "Recent activity", "Oldest requests waiting",
                        "Status of all requests", "Upcoming confirmed appointments"):
            self.assertNotIn(removed, html)
        for kept in ("Requests over time", "Requests by type", "Requests by practice area", "Requests by city"):
            self.assertIn(kept, html)

    def test_analytics_period_and_previous_period(self):
        old = LegalRequest.objects.create(user=self.maria, kind="ask", practice_area="Family Law", title="Old", details="d")
        LegalRequest.objects.filter(pk=old.pk).update(created_at=timezone.now() - datetime.timedelta(days=45))
        week = self.client.get(reverse("staff_analytics_data"), {"range": "30d"}).json()
        self.assertEqual((week["total"], week["previous_total"], week["trend"]["unit"]), (2, 1, "day"))
        self.assertEqual(len(week["trend"]["labels"]), 30)
        every = self.client.get(reverse("staff_analytics_data"), {"range": "all"}).json()
        self.assertEqual((every["total"], every["previous_total"], every["change_pct"]), (3, None, None))
        self.assertEqual(self.client.get(reverse("staff_analytics_data"), {"range": "nonsense"}).json()["range"], "6m")

    def test_analytics_reply_time_rating_and_city(self):
        from .models import Feedback
        made = timezone.now() - datetime.timedelta(hours=10)
        LegalRequest.objects.filter(pk=self.r1.pk).update(created_at=made, first_response_at=made + datetime.timedelta(hours=4))
        p = get_profile(self.maria)
        p.city = "Lucena City"
        p.save()
        Feedback.objects.create(request=self.r2, rating=4)
        d = self.client.get(reverse("staff_analytics_data"), {"range": "30d"}).json()
        self.assertEqual(d["avg_reply_hours"], 4.0)
        self.assertEqual((d["rating_avg"], d["rating_count"]), (4.0, 1))
        self.assertEqual(dict(d["cities"])["Lucena City"], 1)

    def test_analytics_data_is_staff_only_and_read_only(self):
        url = reverse("staff_analytics_data")
        self.assertEqual(self.client.post(url).status_code, 405)
        self.client.logout()
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(self.maria)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(url).status_code, 200)


TMP_MEDIA = tempfile.mkdtemp()


@override_settings(MEDIA_ROOT=TMP_MEDIA)
class IdVerificationTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TMP_MEDIA, ignore_errors=True)

    @classmethod
    def setUpTestData(cls):
        cls.maria = make("maria", "citizen")
        cls.juan = make("juan", "citizen")
        cls.staff = make("staff1", "staff", staff=True)
        cls.atty = make("atty", "attorney", superuser=True)

    def make_row(self, user, status="pending", name="id.png", content=b"\x89PNG data"):
        return IdVerification.objects.create(
            user=user, id_type="UMID", status=status,
            front=SimpleUploadedFile(name, content), back=SimpleUploadedFile("b.png", content))

    def detail(self, row):
        return reverse("staff_id_check_detail", args=[row.pk])

    # ----- access -----
    def test_only_staff_and_attorney_can_open_id_pages(self):
        row = self.make_row(self.maria)
        for url in (reverse("staff_id_checks"), self.detail(row)):
            self.client.logout()
            self.assertEqual(self.client.get(url).status_code, 302)
            self.client.force_login(self.juan)
            self.assertEqual(self.client.get(url).status_code, 403)
            for user in (self.staff, self.atty):
                self.client.force_login(user)
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_citizen_cannot_decide_or_open_id_photos(self):
        row = self.make_row(self.maria)
        self.client.force_login(self.maria)
        self.assertEqual(self.client.post(self.detail(row), {"decision": "approve", "seen_status": "pending"}).status_code, 403)
        row.refresh_from_db()
        self.assertEqual(row.status, "pending")
        self.assertEqual(self.client.get(reverse("id_photo", args=[row.pk, "front"])).status_code, 404)

    # ----- list -----
    def test_list_shows_pending_first_with_counts_and_filters(self):
        a = self.make_row(self.maria, "verified")
        b = self.make_row(self.juan, "pending")
        self.client.force_login(self.staff)
        r = self.client.get(reverse("staff_id_checks"))
        self.assertEqual([x.pk for x in r.context["page"]], [b.pk, a.pk])
        self.assertEqual([t[2] for t in r.context["tabs"]], [2, 1, 1, 0])
        self.assertEqual([x.pk for x in self.client.get(reverse("staff_id_checks"), {"status": "pending"}).context["page"]], [b.pk])
        self.assertEqual([x.pk for x in self.client.get(reverse("staff_id_checks"), {"q": "maria"}).context["page"]], [a.pk])
        self.assertEqual(self.client.get(reverse("staff_id_checks"), {"status": "bogus"}).status_code, 200)

    # ----- decisions -----
    def test_approve_records_date_reviewer_notifies_and_logs(self):
        row = self.make_row(self.maria)
        self.client.force_login(self.staff)
        self.client.post(self.detail(row), {"decision": "approve", "seen_status": "pending"})
        row.refresh_from_db()
        self.assertEqual((row.status, row.reviewed_by, row.reject_reason), ("verified", self.staff, ""))
        self.assertIsNotNone(row.reviewed_at)
        self.assertTrue(self.maria.notifications.filter(text__contains="approved").exists())
        log = ActivityLog.objects.get(action="id_decision")
        self.assertEqual((log.actor, log.target), (self.staff, "maria"))

    def test_reject_needs_a_reason_and_tells_the_citizen_why(self):
        row = self.make_row(self.maria)
        self.client.force_login(self.staff)
        self.client.post(self.detail(row), {"decision": "reject", "reason": "  ", "seen_status": "pending"})
        row.refresh_from_db()
        self.assertEqual(row.status, "pending")
        self.assertFalse(ActivityLog.objects.exists())
        self.client.post(self.detail(row), {"decision": "reject", "reason": "The name is blurry.", "seen_status": "pending"})
        row.refresh_from_db()
        self.assertEqual((row.status, row.reject_reason), ("rejected", "The name is blurry."))
        self.assertTrue(self.maria.notifications.filter(text__contains="The name is blurry.").exists())

    def test_two_staff_cannot_clash_and_repeat_does_nothing(self):
        row = self.make_row(self.maria)
        self.client.force_login(self.staff)
        self.client.post(self.detail(row), {"decision": "approve", "seen_status": "pending"})
        self.client.post(self.detail(row), {"decision": "reject", "reason": "Too late reject", "seen_status": "pending"})   # stale page
        row.refresh_from_db()
        self.assertEqual(row.status, "verified")
        self.client.post(self.detail(row), {"decision": "approve", "seen_status": "verified"})   # same result again
        self.assertEqual(ActivityLog.objects.filter(action="id_decision").count(), 1)
        self.assertEqual(self.maria.notifications.count(), 1)

    def test_staff_can_reject_an_id_the_demo_auto_approved(self):
        row = self.make_row(self.maria, "verified")
        self.client.force_login(self.staff)
        self.client.post(self.detail(row), {"decision": "reject", "reason": "Photo does not match.", "seen_status": "verified"})
        row.refresh_from_db()
        self.assertEqual(row.status, "rejected")

    # ----- the demo flow on the citizen side -----
    def test_booking_gate_waits_for_staff_and_never_auto_approves(self):
        row = IdVerification.objects.create(user=self.maria, id_type="UMID", status="pending", front="", back="")
        self.client.force_login(self.maria)
        r = self.client.get(reverse("request_new", args=["book"]))
        self.assertEqual(r.status_code, 200)
        row.refresh_from_db()
        self.assertEqual(row.status, "pending")
        self.assertEqual(r.context["id_status"], "pending")

    def test_staff_rejection_sticks_shows_reason_and_resubmitting_works(self):
        row = self.make_row(self.maria, "verified")
        self.client.force_login(self.staff)
        self.client.post(self.detail(row), {"decision": "reject", "reason": "Photo does not match.", "seen_status": "verified"})
        self.client.force_login(self.maria)
        r = self.client.get(reverse("request_new", args=["book"]))
        self.assertEqual(r.context["id_status"], "rejected")
        self.assertContains(r, "Photo does not match.")
        r = self.client.post(reverse("id_submit"), {"id_type": "Passport", "id_how": "upload",
                                                    "id_front": SimpleUploadedFile("f.jpg", b"\xff\xd8 a"), "id_back": SimpleUploadedFile("b.jpg", b"\xff\xd8 b")})
        row.refresh_from_db()
        self.assertEqual((row.status, row.id_type, row.reviewed_by), ("pending", "Passport", None))   # back to staff for review
        self.assertTrue(self.staff.notifications.filter(text__contains="sent an ID").exists())

    # ----- files -----
    def test_staff_can_preview_and_it_is_logged(self):
        row = self.make_row(self.maria)
        self.client.force_login(self.staff)
        r = self.client.get(reverse("id_photo", args=[row.pk, "front"]))
        self.assertEqual((r.status_code, r["Content-Type"]), (200, "image/png"))
        self.assertEqual(r["X-Content-Type-Options"], "nosniff")
        self.assertTrue(ActivityLog.objects.filter(action="file_view", target="maria").exists())
        self.assertContains(self.client.get(self.detail(row)), f"/id-photo/{row.pk}/front/")

    def test_dangerous_files_never_run_in_the_browser(self):
        row = self.make_row(self.maria, name="evil.html", content=b"<script>alert(1)</script>")
        self.client.force_login(self.staff)
        r = self.client.get(reverse("id_photo", args=[row.pk, "front"]))
        self.assertIn("attachment", r["Content-Disposition"])
        self.assertEqual(r["X-Content-Type-Options"], "nosniff")

    def test_id_upload_type_and_size_are_checked(self):
        self.client.force_login(self.maria)
        good = lambda n: SimpleUploadedFile(n, b"\xff\xd8 jpeg")
        bad = SimpleUploadedFile("id.html", b"<b>x</b>")
        r = self.client.post(reverse("id_submit"), {"id_type": "UMID", "id_how": "upload", "id_front": bad, "id_back": good("b.jpg")})
        self.assertEqual(r.status_code, 200)   # form shown again with an error
        self.assertFalse(IdVerification.objects.filter(user=self.maria).exists())
        big = SimpleUploadedFile("id.jpg", b"x" * (5 * 1024 * 1024 + 1))
        self.client.post(reverse("id_submit"), {"id_type": "UMID", "id_how": "upload", "id_front": big, "id_back": good("b.jpg")})
        self.assertFalse(IdVerification.objects.filter(user=self.maria).exists())
        self.client.post(reverse("id_submit"), {"id_type": "UMID", "id_how": "upload", "id_front": good("f.jpg")})   # back missing
        self.assertFalse(IdVerification.objects.filter(user=self.maria).exists())
        self.client.post(reverse("id_submit"), {"id_type": "UMID", "id_how": "upload", "id_front": good("f.jpg"), "id_back": good("b.jpg")})
        self.assertEqual(IdVerification.objects.get(user=self.maria).status, "pending")


def next_open_day(after=1):
    """A future Monday to Friday that is not a built-in holiday."""
    day = today() + datetime.timedelta(days=after)
    while day.weekday() >= 5 or day in HOLIDAYS:
        day += datetime.timedelta(days=1)
    return day


class AppointmentManagementTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.maria = make("maria", "citizen")
        cls.juan = make("juan", "citizen")
        cls.staff = make("staff1", "staff", staff=True)
        cls.atty = make("atty", "attorney", superuser=True)

    def book(self, user=None, day=None, time="10:00 AM", status="Submitted"):
        return LegalRequest.objects.create(user=user or self.maria, kind="book", practice_area="Not sure", title="Land title",
                                           details="Help with my land title", appointment_date=day or next_open_day(2),
                                           appointment_time=time, mode="In person", status=status)

    def act(self, appt, action, user=None, **extra):
        self.client.force_login(user or self.staff)
        return self.client.post(reverse("staff_appointment_action", args=[appt.pk]), {"action": action, **extra}, follow=True)

    # ----- access -----
    def test_access_rules(self):
        appt = self.book()
        urls = [reverse(n) for n in ("staff_appointments", "staff_appointment_requests", "staff_appointment_history", "staff_schedule")]
        urls.append(reverse("staff_appointment_reschedule", args=[appt.pk]))
        for url in urls:
            self.client.logout()
            self.assertEqual(self.client.get(url).status_code, 302, url)                 # anonymous -> login
            self.client.force_login(self.maria)
            self.assertEqual(self.client.get(url).status_code, 403, url)                 # citizen
            for who in (self.staff, self.atty):
                self.client.force_login(who)
                self.assertEqual(self.client.get(url).status_code, 200, url)
        self.client.force_login(self.maria)
        self.assertEqual(self.client.post(reverse("staff_appointment_action", args=[appt.pk]), {"action": "confirm"}).status_code, 403)
        self.assertEqual(self.client.post(reverse("staff_schedule"), {"action": "add_closure", "date": next_open_day(5), "reason": "Away"}).status_code, 403)
        appt.refresh_from_db()
        self.assertEqual(appt.status, "Submitted")

    def test_action_url_needs_post(self):
        appt = self.book()
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(reverse("staff_appointment_action", args=[appt.pk])).status_code, 405)

    # ----- New requests tab -----
    def test_new_requests_tab_separate_from_upcoming(self):
        pending = self.book(time="9:00 AM")
        confirmed = self.book(user=self.juan, time="11:00 AM", status="Scheduled")
        self.client.force_login(self.staff)
        up = self.client.get(reverse("staff_appointments"))
        self.assertIn(confirmed, up.context["confirmed"])
        self.assertNotIn(pending, up.context["confirmed"])
        self.assertFalse(any(a.pk == pending.pk for a in up.context["conflicts"]))
        self.assertNotIn("waiting", up.context)
        new = self.client.get(reverse("staff_appointment_requests"))
        self.assertEqual([a.pk for a in new.context["rows"]], [pending.pk])

    def test_confirm_from_new_requests_returns_to_that_tab(self):
        appt = self.book()
        self.client.force_login(self.staff)
        r = self.client.post(reverse("staff_appointment_action", args=[appt.pk]), {"action": "confirm", "back": "requests"})
        self.assertRedirects(r, reverse("staff_appointment_requests"))
        appt.refresh_from_db()
        self.assertEqual(appt.status, "Scheduled")
        r = self.client.get(reverse("staff_appointment_requests"))
        self.assertEqual(list(r.context["rows"]), [])
        r = self.client.post(reverse("staff_appointment_action", args=[self.book(time="2:00 PM").pk]), {"action": "decline", "reason": "Not available", "back": "evil"})
        self.assertRedirects(r, reverse("staff_appointments"))

    # ----- Calendar tab -----
    def test_calendar_tab_lists_scheduled_closures_and_slots(self):
        confirmed = self.book(time="9:00 AM", status="Scheduled")
        pending = self.book(user=self.juan, time="11:00 AM")
        closure = OfficeClosure.objects.create(date=next_open_day(6), reason="Atty. away")
        slot = BlockedSlot.objects.create(date=next_open_day(7), time="1:00 PM", reason="Hearing")
        self.client.force_login(self.staff)
        items, html = [], ""
        for month in {d.replace(day=1) for d in (confirmed.appointment_date, closure.date, slot.date)}:
            r = self.client.get(reverse("staff_schedule"), {"month": f"{month:%Y-%m}"})
            html += r.content.decode()
            items += [i for week in r.context["weeks"] for c in week for i in c["items"]]
        self.assertIn(confirmed, [i["a"] for i in items if i["kind"] == "appt"])
        self.assertNotIn(pending, [i["a"] for i in items if i["kind"] == "appt"])
        self.assertIn(closure, [i["c"] for i in items if i["kind"] == "closure"])
        self.assertIn(slot, [i["s"] for i in items if i["kind"] == "slot"])
        self.assertIn("Calendar", html)
        self.assertNotIn("Closures and time slots", html)
        for d in (confirmed.appointment_date, closure.date, slot.date):
            self.assertIn(f'id="day-{d:%Y%m%d}"', html)                              # day pop-up holds the details

    def test_calendar_grid_month_navigation_and_cells(self):
        day = next_open_day(3)
        appt = self.book(day=day, time="9:00 AM", status="Scheduled")
        self.book(user=self.juan, day=day, time="11:00 AM")                       # pending: not on the calendar
        closure = OfficeClosure.objects.create(date=next_open_day(10), reason="Away")
        self.client.force_login(self.staff)
        url = reverse("staff_schedule")
        r = self.client.get(url, {"month": f"{day:%Y-%m}"})
        self.assertEqual(r.context["month"], day.replace(day=1))
        cells = {c["date"]: c for week in r.context["weeks"] for c in week}
        self.assertEqual(len(r.context["weeks"][0]), 7)
        self.assertEqual(r.context["weeks"][0][0]["date"].weekday(), 0)           # Monday first
        self.assertEqual([i["a"] for i in cells[day]["items"] if i["kind"] == "appt"], [appt])
        if closure.date in cells:
            self.assertTrue(any(i["kind"] == "closure" for i in cells[closure.date]["items"]))
        self.assertContains(r, f"{day:%B %Y}")
        for bad in ("bad", "1999-12", "2101-01", "2026-13", ""):
            r = self.client.get(url, {"month": bad})
            self.assertEqual(r.status_code, 200, bad)
            self.assertEqual(r.context["month"], today().replace(day=1), bad)

    def test_calendar_forms_return_to_the_same_month(self):
        self.client.force_login(self.staff)
        day = next_open_day(40)
        r = self.client.post(reverse("staff_schedule"), {"action": "add_closure", "date": day.isoformat(), "reason": "Away", "month": f"{day:%Y-%m}"})
        self.assertRedirects(r, f"{reverse('staff_schedule')}?month={day:%Y-%m}")
        r = self.client.post(reverse("staff_schedule"), {"action": "add_closure", "date": next_open_day(50).isoformat(), "reason": "Away", "month": "junk"})
        self.assertRedirects(r, reverse("staff_schedule"))

    def test_calendar_defaults_to_week_grid_with_blocks(self):
        day = next_open_day(3)
        appt = self.book(day=day, time="1:00 PM", status="Scheduled")
        BlockedSlot.objects.create(date=day, time="3:00 PM", reason="Hearing")
        closure = OfficeClosure.objects.create(date=next_open_day(4) if next_open_day(4) != day else next_open_day(5), reason="Away")
        self.client.force_login(self.staff)
        url = reverse("staff_schedule")
        week = day - datetime.timedelta(days=day.weekday())
        r = self.client.get(url, {"week": week.isoformat()})
        self.assertEqual(r.context["view"], "week")
        self.assertEqual(r.context["week_start"], week)
        col = next(d for d in r.context["week_days"] if d["date"] == day)
        self.assertEqual({(b["kind"], b["row"]) for b in col["blocks"]}, {("appt", 4), ("slot", 6)})   # 1 PM and 3 PM rows
        self.assertContains(r, f'id="day-{day:%Y%m%d}"')
        self.assertContains(r, "scal-gw-ev")
        self.assertEqual(self.client.get(url).context["view"], "week")                           # bare URL = this week
        self.assertEqual(self.client.get(url, {"month": f"{day:%Y-%m}"}).context["view"], "month")
        for bad in ("junk", "1999-01-01", "2101-01-01", ""):
            rr = self.client.get(url, {"week": bad})
            self.assertEqual(rr.status_code, 200, bad)
            self.assertEqual(rr.context["week_start"], today() - datetime.timedelta(days=today().weekday()), bad)

    def test_month_view_selected_day_and_day_kept_after_post(self):
        self.client.force_login(self.staff)
        day = next_open_day(40)
        url = reverse("staff_schedule")
        r = self.client.get(url, {"month": f"{day:%Y-%m}", "day": day.isoformat()})
        self.assertEqual(r.context["sel"], day)
        self.assertContains(r, "scal-mg-cell")
        for bad in ("junk", "1999-01-01"):
            self.assertEqual(self.client.get(url, {"month": f"{day:%Y-%m}", "day": bad}).status_code, 200)
        r = self.client.post(url, {"action": "add_closure", "date": day.isoformat(), "reason": "Away", "month": f"{day:%Y-%m}", "day": day.isoformat()})
        self.assertRedirects(r, f"{url}?month={day:%Y-%m}&day={day:%Y-%m-%d}")

    def test_calendar_lists_every_confirmed_appointment_and_only_confirmed(self):
        day = next_open_day(3)
        saturday = day + datetime.timedelta(days=(5 - day.weekday()) % 7 or 7)
        confirmed = self.book(day=day, time="9:00 AM", status="Scheduled")
        odd_time = self.book(day=day, time="8:30 AM", status="Scheduled")            # outside the 9 to 5 grid: still shown
        weekend = self.book(day=saturday, time="10:00 AM", status="Scheduled")       # weekend column appears only when needed
        waiting = self.book(day=day, time="2:00 PM", status="Submitted")
        done = self.book(day=day, time="3:00 PM", status="Completed")
        self.client.force_login(self.staff)
        url = reverse("staff_schedule")
        monday = day - datetime.timedelta(days=day.weekday())
        r = self.client.get(url, {"week": monday.isoformat()})
        listed = {it["a"].pk for d in r.context["list_days"] for it in d["items"] if it["kind"] == "appt"}
        self.assertEqual(listed, {confirmed.pk, odd_time.pk, weekend.pk})
        self.assertEqual(r.context["appt_count"], 3)
        self.assertEqual(r.context["week_cols"], 6)                                  # Mon to Fri plus the Saturday that has one
        self.assertTrue(r.context["has_allday"])
        for a in (confirmed, odd_time, weekend):
            self.assertContains(r, reverse("staff_appointment_reschedule", args=[a.pk]))
        for a in (waiting, done):
            self.assertNotContains(r, reverse("staff_appointment_reschedule", args=[a.pk]))
        r = self.client.get(url, {"month": f"{day:%Y-%m}"})
        listed = {it["a"].pk for d in r.context["list_days"] for it in d["items"] if it["kind"] == "appt"}
        self.assertTrue({confirmed.pk, odd_time.pk}.issubset(listed))
        self.assertNotIn(waiting.pk, listed)
        self.assertContains(r, "scal-mg-chip")

    def test_week_forms_return_to_the_same_week(self):
        self.client.force_login(self.staff)
        day = next_open_day(40)
        monday = day - datetime.timedelta(days=day.weekday())
        r = self.client.post(reverse("staff_schedule"), {"action": "add_closure", "date": day.isoformat(), "reason": "Away", "view": "week", "week": day.isoformat(), "month": f"{day:%Y-%m}"})
        self.assertRedirects(r, f"{reverse('staff_schedule')}?week={monday:%Y-%m-%d}")
        r = self.client.post(reverse("staff_schedule"), {"action": "add_closure", "date": next_open_day(50).isoformat(), "reason": "Away", "view": "week", "week": "junk"})
        self.assertRedirects(r, reverse("staff_schedule"))

    # ----- confirm / decline / cancel / complete -----
    def test_confirm_notifies_logs_and_records_history(self):
        appt = self.book()
        self.act(appt, "confirm")
        appt.refresh_from_db()
        self.assertEqual(appt.status, "Scheduled")
        self.assertTrue(Notification.objects.filter(user=self.maria, request=appt, text__icontains="confirmed").exists())
        self.assertTrue(Message.objects.filter(request=appt, role="system", text__icontains="confirmed").exists())
        self.assertTrue(StatusHistory.objects.filter(request=appt, new_status="Scheduled", changed_by=self.staff).exists())
        self.assertTrue(ActivityLog.objects.filter(action="appointment", target=appt.reference, actor=self.staff).exists())

    def test_confirming_twice_does_nothing_more(self):
        appt = self.book()
        self.act(appt, "confirm")
        self.act(appt, "confirm")
        self.assertEqual(Notification.objects.filter(user=self.maria, request=appt).count(), 1)

    def test_cannot_confirm_on_a_closed_day_or_blocked_time(self):
        appt = self.book()
        OfficeClosure.objects.create(date=appt.appointment_date, reason="Atty. out of town")
        self.act(appt, "confirm")
        appt.refresh_from_db()
        self.assertEqual(appt.status, "Submitted")
        OfficeClosure.objects.all().delete()
        BlockedSlot.objects.create(date=appt.appointment_date, time=appt.appointment_time, reason="Hearing")
        self.act(appt, "confirm")
        appt.refresh_from_db()
        self.assertEqual(appt.status, "Submitted")

    def test_request_detail_status_form_cannot_confirm_a_closed_day(self):
        appt = self.book()
        OfficeClosure.objects.create(date=appt.appointment_date, reason="Away")
        self.client.force_login(self.staff)
        self.client.post(reverse("staff_request_detail", args=[appt.pk]), {"action": "status", "status": "Scheduled"})
        appt.refresh_from_db()
        self.assertEqual(appt.status, "Submitted")

    def test_decline_needs_a_reason_then_frees_the_slot_and_tells_why(self):
        appt = self.book()
        self.act(appt, "decline", reason="no")
        appt.refresh_from_db()
        self.assertEqual(appt.status, "Submitted")
        self.act(appt, "decline", reason="Atty. Shine is not available that day.")
        appt.refresh_from_db()
        self.assertEqual(appt.status, "Declined")
        self.assertTrue(Message.objects.filter(request=appt, role="system", text__icontains="not available that day").exists())
        self.assertTrue(Notification.objects.filter(user=self.maria, text__icontains="declined").exists())
        self.assertTrue(is_bookable(appt.appointment_date, appt.appointment_time))
        self.assertTrue(StatusHistory.objects.filter(request=appt, new_status="Declined", note__icontains="not available").exists())

    def test_cancel_only_for_confirmed_and_needs_a_reason(self):
        pending, confirmed = self.book(), self.book(user=self.juan, time="11:00 AM", status="Scheduled")
        self.act(pending, "cancel", reason="Something came up")
        pending.refresh_from_db()
        self.assertEqual(pending.status, "Submitted")
        self.act(confirmed, "cancel", reason="")
        confirmed.refresh_from_db()
        self.assertEqual(confirmed.status, "Scheduled")
        self.act(confirmed, "cancel", reason="Atty. Shine has a court hearing")
        confirmed.refresh_from_db()
        self.assertEqual(confirmed.status, "Cancelled")
        self.assertTrue(Notification.objects.filter(user=self.juan, text__icontains="cancelled").exists())

    def test_complete_only_after_the_day(self):
        future = self.book(status="Scheduled")
        self.act(future, "complete")
        future.refresh_from_db()
        self.assertEqual(future.status, "Scheduled")
        past = self.book(user=self.juan, day=today() - datetime.timedelta(days=3), time="2:00 PM", status="Scheduled")
        self.act(past, "complete", user=self.atty)
        past.refresh_from_db()
        self.assertEqual(past.status, "Completed")

    def test_closed_appointments_cannot_be_changed(self):
        done = self.book(status="Declined")
        self.act(done, "confirm")
        done.refresh_from_db()
        self.assertEqual(done.status, "Declined")

    # ----- reschedule -----
    def test_reschedule_moves_notifies_logs_and_keeps_status(self):
        appt = self.book(status="Scheduled")
        new_day = next_open_day(9)
        self.client.force_login(self.staff)
        r = self.client.post(reverse("staff_appointment_reschedule", args=[appt.pk]),
                             {"date": new_day.isoformat(), "time": "3:00 PM", "note": "Hearing that day"}, follow=True)
        self.assertEqual(r.status_code, 200)
        appt.refresh_from_db()
        self.assertEqual((appt.appointment_date, appt.appointment_time, appt.status), (new_day, "3:00 PM", "Scheduled"))
        self.assertTrue(Notification.objects.filter(user=self.maria, text__icontains="moved").exists())
        self.assertTrue(StatusHistory.objects.filter(request=appt, note__startswith="Moved to").exists())
        self.assertTrue(ActivityLog.objects.filter(action="appointment", detail__icontains="Moved from").exists())

    def test_reschedule_refuses_taken_weekend_holiday_blocked_and_past(self):
        appt, other = self.book(), self.book(user=self.juan, time="1:00 PM")
        day = appt.appointment_date
        weekend = day + datetime.timedelta(days=(5 - day.weekday()) % 7 or 7)
        holiday = next(d for d in sorted(HOLIDAYS) if d > today() and d.weekday() < 5)
        blocked_day = next_open_day(12)
        BlockedSlot.objects.create(date=blocked_day, time="9:00 AM", reason="Hearing")
        self.client.force_login(self.staff)
        for d, t in ((day, "1:00 PM"), (weekend, "9:00 AM"), (holiday, "9:00 AM"), (blocked_day, "9:00 AM"),
                     (today() - datetime.timedelta(days=1), "9:00 AM")):
            self.client.post(reverse("staff_appointment_reschedule", args=[appt.pk]), {"date": d.isoformat(), "time": t})
            appt.refresh_from_db()
            self.assertEqual((appt.appointment_date, appt.appointment_time), (day, "10:00 AM"), (d, t))
        self.assertEqual(other.appointment_time, "1:00 PM")

    # ----- closures and blocked slots -----
    def test_closing_a_day_notifies_booked_citizens_and_blocks_booking(self):
        appt = self.book(status="Scheduled")
        day = appt.appointment_date
        self.client.force_login(self.staff)
        self.client.post(reverse("staff_schedule"), {"action": "add_closure", "date": day.isoformat(), "reason": "Atty. out of town"}, follow=True)
        self.assertTrue(OfficeClosure.objects.filter(date=day).exists())
        self.assertTrue(Notification.objects.filter(user=self.maria, request=appt, text__icontains="closed").exists())
        self.assertTrue(ActivityLog.objects.filter(action="closure", actor=self.staff).exists())
        self.assertFalse(is_bookable(day, "2:00 PM"))
        page = self.client.get(reverse("staff_appointments"))
        self.assertContains(page, "Needs a new time")

    def test_closure_rules(self):
        day = next_open_day(6)
        self.client.force_login(self.atty)
        url = reverse("staff_schedule")
        weekend = day + datetime.timedelta(days=(5 - day.weekday()) % 7 or 7)
        for bad in (today().isoformat(), weekend.isoformat(), next(iter(d for d in sorted(HOLIDAYS) if d > today() and d.weekday() < 5)).isoformat(), "nonsense"):
            self.client.post(url, {"action": "add_closure", "date": bad, "reason": "Away"})
        self.client.post(url, {"action": "add_closure", "date": day.isoformat(), "reason": "x"})   # reason too short
        self.assertEqual(OfficeClosure.objects.count(), 0)
        self.client.post(url, {"action": "add_closure", "date": day.isoformat(), "reason": "Training day"})
        self.client.post(url, {"action": "add_closure", "date": day.isoformat(), "reason": "Again"})  # duplicate
        self.assertEqual(OfficeClosure.objects.count(), 1)

    def test_removing_a_closure_reopens_the_day(self):
        day = next_open_day(6)
        closure = OfficeClosure.objects.create(date=day, reason="Away")
        self.assertFalse(is_bookable(day, "9:00 AM"))
        self.client.force_login(self.staff)
        self.client.post(reverse("staff_schedule"), {"action": "remove_closure", "pk": closure.pk})
        self.assertTrue(is_bookable(day, "9:00 AM"))
        self.assertTrue(ActivityLog.objects.filter(action="closure", detail="Opened again").exists())

    def test_blocking_a_time_slot(self):
        day = next_open_day(6)
        self.client.force_login(self.staff)
        self.client.post(reverse("staff_schedule"), {"action": "add_slot", "date": day.isoformat(), "time": "1:00 PM", "reason": "Court hearing"})
        self.assertNotIn("1:00 PM", free_slots(day))
        self.assertFalse(is_bookable(day, "1:00 PM"))
        self.assertTrue(is_bookable(day, "9:00 AM"))
        slot = BlockedSlot.objects.get()
        self.assertEqual(slot.created_by, self.staff)
        self.client.post(reverse("staff_schedule"), {"action": "remove_slot", "pk": slot.pk})
        self.assertIn("1:00 PM", free_slots(day))

    def test_cannot_block_a_slot_a_citizen_already_has(self):
        appt = self.book()
        self.client.force_login(self.staff)
        self.client.post(reverse("staff_schedule"), {"action": "add_slot", "date": appt.appointment_date.isoformat(),
                                                     "time": appt.appointment_time, "reason": "Hearing"})
        self.assertEqual(BlockedSlot.objects.count(), 0)

    def test_blocking_every_slot_marks_the_day_full(self):
        from .data import TIME_SLOTS
        from .schedule import day_state
        day = next_open_day(6)
        for t in TIME_SLOTS:
            BlockedSlot.objects.create(date=day, time=t, reason="Away")
        self.assertEqual(day_state(day), "full")

    # ----- history and citizen side -----
    def test_history_lists_finished_appointments_with_filters(self):
        a = self.book(status="Declined")
        StatusHistory.objects.create(request=a, old_status="Submitted", new_status="Declined", changed_by=self.staff, note="Fully booked")
        self.book(user=self.juan, time="2:00 PM", status="Completed")
        self.book(user=self.juan, time="3:00 PM", status="Scheduled")
        self.client.force_login(self.staff)
        r = self.client.get(reverse("staff_appointment_history"))
        self.assertEqual(len(r.context["page"]), 2)
        self.assertContains(r, "Fully booked")
        r = self.client.get(reverse("staff_appointment_history"), {"status": "Completed"})
        self.assertEqual(len(r.context["page"]), 1)
        r = self.client.get(reverse("staff_appointment_history"), {"q": "maria"})
        self.assertEqual(len(r.context["page"]), 1)
        self.assertEqual(self.client.get(reverse("staff_appointment_history"), {"date_from": "bad"}).status_code, 200)

    def test_past_active_appointment_has_past_label_on_citizen_history(self):
        past = self.book(user=self.maria, day=today() - datetime.timedelta(days=2), status="Scheduled")
        self.assertEqual(past.appointment_label, "Past")
        self.client.force_login(self.maria)
        response = self.client.get(reverse("appointments"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "ap-st-past")
        self.assertContains(response, "Past")

    def test_upcoming_page_groups_by_state(self):
        self.book(status="Scheduled")
        self.book(user=self.juan, time="11:00 AM")
        self.book(user=self.juan, day=today() - datetime.timedelta(days=2), time="3:00 PM", status="Scheduled")
        self.client.force_login(self.staff)
        r = self.client.get(reverse("staff_appointments"))
        self.assertEqual((len(r.context["confirmed"]), len(r.context["past_open"])), (1, 1))
        self.assertContains(r, 'aria-current="page">Upcoming</a>')
        self.assertEqual(len(self.client.get(reverse("staff_appointment_requests")).context["rows"]), 1)

    def test_citizen_pages_still_work_and_see_the_change(self):
        appt = self.book()
        self.act(appt, "confirm")
        self.client.force_login(self.maria)
        self.assertEqual(self.client.get(reverse("appointments")).status_code, 200)
        self.assertEqual(self.client.get(reverse("my_requests")).status_code, 200)
        self.assertContains(self.client.get(reverse("request_detail", args=[appt.pk])), "confirmed")


# ---------- Module 5: Documents and Citizens ----------

DOC_MEDIA = tempfile.mkdtemp()
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 40
PDF = b"%PDF-1.4\n" + b"0" * 40
JPG = b"\xff\xd8\xff\xe0" + b"0" * 40


@override_settings(MEDIA_ROOT=DOC_MEDIA)
class DocumentsAndCitizensTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(DOC_MEDIA, ignore_errors=True)

    @classmethod
    def setUpTestData(cls):
        cls.maria = make("maria", "citizen")
        cls.juan = make("juan", "citizen")
        cls.staff = make("staff1", "staff", staff=True)
        cls.atty = make("atty", "attorney", superuser=True)
        cls.atty2 = make("atty2", "attorney", staff=True)

    def setUp(self):
        self.req = LegalRequest.objects.create(user=self.maria, kind="complain", practice_area="Not sure", title="Complaint against a landlord",
                                               details="He took my deposit", against="Landlord")

    def doc(self, kind="valid_id", name="id.png", content=PNG, req=None, user=None):
        from .models import Attachment
        return Attachment.objects.create(request=req or self.req, kind=kind, file=SimpleUploadedFile(name, content),
                                         uploaded_by=user or self.maria)

    def logs(self, action):
        return ActivityLog.objects.filter(action=action)

    def post_doc_request(self, text="A clear photo of the barangay certificate", req=None, **extra):
        return self.client.post(reverse("staff_document_request", args=[(req or self.req).pk]), {"text": text, **extra})

    # ----- access -----
    def test_anonymous_citizen_staff_attorney_access(self):
        d = self.doc()
        pages = [reverse("staff_documents"), reverse("staff_citizens"), reverse("staff_citizen_detail", args=[self.maria.pk])]
        posts = [reverse("staff_document_review", args=[d.pk]), reverse("staff_document_request", args=[self.req.pk]),
                 reverse("staff_citizen_flag", args=[self.maria.pk]), reverse("staff_citizen_unflag", args=[self.maria.pk])]
        for url in pages + posts:                                  # anonymous: sent to the login page, nothing changes
            r = self.client.get(url) if url in pages else self.client.post(url, {})
            self.assertEqual(r.status_code, 302, url)
            self.assertIn("/login/", r["Location"])
        self.client.force_login(self.juan)                         # a citizen: blocked on the server
        for url in pages:
            self.assertEqual(self.client.get(url).status_code, 403, url)
        for url in posts:
            self.assertEqual(self.client.post(url, {"text": "x" * 10, "reason": "x" * 10, "reviewed": "1"}).status_code, 403, url)
        d.refresh_from_db()
        self.req.refresh_from_db()
        self.assertFalse(d.reviewed)
        self.assertEqual(self.req.status, "Submitted")
        self.assertFalse(get_profile(self.maria).flagged_for_attorney)
        for user in (self.staff, self.atty):                       # staff and attorney can open every page
            self.client.force_login(user)
            for url in pages:
                self.assertEqual(self.client.get(url).status_code, 200, (user.username, url))
        for url in posts:                                          # changes are POST only
            self.assertEqual(self.client.get(url).status_code, 405, url)

    def test_staff_cannot_clear_the_attorney_flag_but_attorney_can(self):
        p = get_profile(self.maria)
        p.flagged_for_attorney, p.flag_reason, p.flagged_by = True, "Repeated complaints", self.staff
        p.save()
        self.client.force_login(self.staff)
        self.assertEqual(self.client.post(reverse("staff_citizen_unflag", args=[self.maria.pk])).status_code, 403)
        p.refresh_from_db()
        self.assertTrue(p.flagged_for_attorney)
        self.assertNotContains(self.client.get(reverse("staff_citizen_detail", args=[self.maria.pk])), "Clear flag")
        self.client.force_login(self.atty)
        self.assertContains(self.client.get(reverse("staff_citizen_detail", args=[self.maria.pk])), "Clear flag")
        self.client.post(reverse("staff_citizen_unflag", args=[self.maria.pk]))
        p.refresh_from_db()
        self.assertFalse(p.flagged_for_attorney)
        self.assertEqual((p.flag_reason, p.flagged_by, p.flagged_at), ("", None, None))
        self.assertTrue(self.logs("citizen").filter(actor=self.atty, detail__icontains="Cleared").exists())
        self.assertTrue(Notification.objects.filter(user=self.staff, text__icontains="cleared your flag").exists())   # the flagger hears back

    # ----- documents list -----
    def test_documents_tabs_filters_and_search(self):
        a = self.doc("valid_id", "front-id.png")
        b = self.doc("evidence", "contract.pdf", PDF)
        self.client.force_login(self.staff)
        url = reverse("staff_documents")
        r = self.client.get(url)
        self.assertEqual(r.context["tab"], "todo")
        self.assertEqual({x.pk for x in r.context["page"]}, {a.pk, b.pk})
        self.assertContains(r, "front-id.png")
        self.assertContains(r, reverse("attachment_file", args=[a.pk]))
        for query in ({"q": self.req.reference}, {"q": "Maria"}, {"q": "contract"}, {"q": "maria"}):
            self.assertTrue(len(self.client.get(url, query).context["page"]) >= 1, query)
        self.assertEqual({x.pk for x in self.client.get(url, {"kind": "evidence"}).context["page"]}, {b.pk})
        self.assertEqual(len(self.client.get(url, {"q": "nobody-here"}).context["page"]), 0)
        self.assertEqual(self.client.get(url, {"tab": "junk", "kind": "junk"}).status_code, 200)       # bad values fall back
        self.assertEqual(self.client.get(url, {"tab": "junk"}).context["tab"], "todo")
        self.assertEqual(len(self.client.get(url, {"tab": "done"}).context["page"]), 0)

    def test_documents_are_paginated_by_20(self):
        for i in range(21):
            self.doc(name=f"f{i}.png")
        self.client.force_login(self.staff)
        r = self.client.get(reverse("staff_documents"))
        self.assertEqual((len(r.context["page"]), r.context["page"].paginator.num_pages), (20, 2))
        self.assertEqual(len(self.client.get(reverse("staff_documents"), {"page": 2}).context["page"]), 1)
        self.assertEqual(self.client.get(reverse("staff_documents"), {"page": "junk"}).status_code, 200)

    # ----- reviewed flag -----
    def test_mark_reviewed_is_logged_and_repeating_changes_nothing(self):
        d = self.doc()
        self.client.force_login(self.staff)
        url = reverse("staff_document_review", args=[d.pk])
        self.client.post(url, {"reviewed": "1"})
        d.refresh_from_db()
        self.assertEqual((d.reviewed, d.reviewed_by), (True, self.staff))
        self.assertIsNotNone(d.reviewed_at)
        self.assertEqual(self.logs("document").count(), 1)
        self.client.post(url, {"reviewed": "1"})                                  # a double click is harmless
        self.assertEqual(self.logs("document").count(), 1)
        self.assertEqual(len(self.client.get(reverse("staff_documents"), {"tab": "done"}).context["page"]), 1)
        self.assertEqual(len(self.client.get(reverse("staff_documents")).context["page"]), 0)
        self.client.post(url, {"reviewed": "0"})                                   # put it back
        d.refresh_from_db()
        self.assertEqual((d.reviewed, d.reviewed_by, d.reviewed_at), (False, None, None))
        self.assertEqual(self.logs("document").count(), 2)
        self.assertEqual(self.client.post(reverse("staff_document_review", args=[99999]), {"reviewed": "1"}).status_code, 404)

    def test_return_address_cannot_leave_the_site(self):
        d = self.doc()
        self.client.force_login(self.staff)
        url = reverse("staff_document_review", args=[d.pk])
        docs = reverse("staff_documents")
        self.assertRedirects(self.client.post(url, {"reviewed": "1", "back": "?tab=todo&q=maria"}), f"{docs}?tab=todo&q=maria")
        for bad in ("https://evil.example/", "//evil.example", "/admin/", "?x\r\nLocation: https://evil.example", "?" + "a" * 400):
            r = self.client.post(url, {"reviewed": "1", "back": bad})
            self.assertEqual(r["Location"], docs, bad)
        r = self.client.post(url, {"reviewed": "1", "citizen": str(self.maria.pk)})   # from a citizen's page
        self.assertEqual(r["Location"], reverse("staff_citizen_detail", args=[self.maria.pk]) + "?tab=documents")
        r = self.client.post(url, {"reviewed": "1", "citizen": str(self.staff.pk)})   # a staff id is not a citizen: ignored
        self.assertEqual(r["Location"], docs)

    # ----- request missing documents -----
    def test_ask_for_a_missing_document(self):
        self.client.force_login(self.staff)
        r = self.post_doc_request()
        self.assertEqual(r.status_code, 302)
        self.req.refresh_from_db()
        self.assertEqual(self.req.status, "Need more info")
        msg = Message.objects.filter(request=self.req, role="staff").latest("created_at")
        self.assertTrue(msg.text.startswith("Additional information needed: Missing document."))
        self.assertIn("barangay certificate", msg.text)
        self.assertTrue(Notification.objects.filter(user=self.maria, request=self.req, text__icontains="needs a document").exists())
        self.assertTrue(all(len(n.text) <= 200 for n in Notification.objects.all()))
        self.assertTrue(StatusHistory.objects.filter(request=self.req, new_status="Need more info", changed_by=self.staff).exists())
        self.assertEqual(self.logs("document").filter(target=self.req.reference, detail__icontains="missing document").count(), 1)
        # it now shows in "Waiting for documents", with what was asked
        w = self.client.get(reverse("staff_documents"), {"tab": "waiting"})
        self.assertEqual([x.pk for x in w.context["page"]], [self.req.pk])
        self.assertContains(w, "barangay certificate")
        # asking again keeps the status and does not add a second history row
        self.post_doc_request("Also the lease contract")
        self.assertEqual(StatusHistory.objects.filter(request=self.req, new_status="Need more info").count(), 1)
        self.assertEqual(Message.objects.filter(request=self.req, role="staff").count(), 2)

    def test_ask_for_a_document_validation_failures(self):
        self.client.force_login(self.staff)
        for bad in ("", "no", "   ", "x" * 501):
            self.post_doc_request(bad)
        self.req.refresh_from_db()
        self.assertEqual(self.req.status, "Submitted")
        self.assertFalse(Message.objects.filter(request=self.req, role="staff").exists())
        self.assertFalse(Notification.objects.filter(user=self.maria).exists())
        self.assertFalse(self.logs("document").exists())
        self.req.status = "Closed"
        self.req.save()
        self.post_doc_request()                                                    # closed: refused
        self.req.refresh_from_db()
        self.assertEqual(self.req.status, "Closed")
        self.assertFalse(Notification.objects.filter(user=self.maria).exists())

    def test_waiting_tab_shows_when_the_citizen_sent_something(self):
        self.client.force_login(self.staff)
        self.post_doc_request()
        self.client.force_login(self.maria)
        self.client.post(reverse("request_add_document", args=[self.req.pk]), {"file": SimpleUploadedFile("cert.pdf", PDF)})
        self.client.force_login(self.staff)
        w = self.client.get(reverse("staff_documents"), {"tab": "waiting"})
        self.assertEqual(w.context["page"][0].new_docs, 1)
        self.assertContains(w, "1 new file sent")
        self.assertEqual(len(self.client.get(reverse("staff_documents")).context["page"]), 1)   # and the file is in "To review"

    # ----- private files and the file_view log -----
    def test_opening_a_file_is_private_and_logged(self):
        d = self.doc()
        url = reverse("attachment_file", args=[d.pk])
        self.assertEqual(self.client.get(url).status_code, 302)                    # anonymous
        self.client.force_login(self.juan)
        self.assertEqual(self.client.get(url).status_code, 404)                    # another citizen learns nothing
        self.assertFalse(self.logs("file_view").exists())
        self.client.force_login(self.maria)                                        # the owner: allowed, not logged
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertFalse(self.logs("file_view").exists())
        for who in (self.staff, self.atty):
            self.client.force_login(who)
            r = self.client.get(url)
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r["X-Content-Type-Options"], "nosniff")
            self.assertIn("no-store", r["Cache-Control"])
            self.assertTrue(self.logs("file_view").filter(actor=who, target=self.req.reference).exists())
        self.assertEqual(self.logs("file_view").count(), 2)

    def test_risky_file_types_download_instead_of_opening(self):
        d = self.doc("document", "page.html", b"<script>alert(1)</script>")
        self.client.force_login(self.staff)
        r = self.client.get(reverse("attachment_file", args=[d.pk]))
        self.assertIn("attachment", r["Content-Disposition"])

    def test_a_file_missing_from_the_disk_is_a_404_not_a_crash(self):
        import os
        d = self.doc(name="gone.png")
        os.remove(d.file.path)
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(reverse("attachment_file", args=[d.pk])).status_code, 404)
        self.assertContains(self.client.get(reverse("staff_documents")), "file missing")

    # ----- citizen uploads: validation -----
    def upload(self, name, content, req=None, user=None):
        self.client.force_login(user or self.maria)
        return self.client.post(reverse("request_add_document", args=[(req or self.req).pk]), {"file": SimpleUploadedFile(name, content)}, follow=True)

    def test_citizen_can_send_a_valid_document(self):
        self.req.assigned_to = self.staff
        self.req.save()
        for name, content in (("a.pdf", PDF), ("b.jpg", JPG), ("c.png", PNG), ("d.webp", b"RIFF\x00\x00\x00\x00WEBPVP8 " + b"0" * 20)):
            r = self.upload(name, content)
            self.assertContains(r, "Document sent")
        from .models import Attachment
        docs = Attachment.objects.filter(request=self.req, kind="document")
        self.assertEqual(docs.count(), 4)
        self.assertTrue(all(x.uploaded_by_id == self.maria.pk and not x.reviewed for x in docs))
        self.assertEqual(Message.objects.filter(request=self.req, role="citizen", text__startswith="I sent a document").count(), 4)
        self.assertTrue(Notification.objects.filter(user=self.staff, text__icontains="new document").exists())

    def test_bad_type_size_and_fake_files_are_rejected(self):
        from .models import Attachment
        cases = [("virus.exe", b"MZ" + b"0" * 20), ("page.html", b"<b>hi</b>"), ("notes.txt", b"hello"), ("noext", PDF),
                 ("fake.png", b"this is not an image"), ("fake.pdf", PNG), ("empty.pdf", b""),
                 ("big.pdf", PDF + b"0" * (5 * 1024 * 1024 + 10)), ("double.png.exe", PNG)]
        for name, content in cases:
            r = self.upload(name, content)
            self.assertEqual(r.status_code, 200, name)
            self.assertNotContains(r, "Document sent", msg_prefix=name)
        self.assertEqual(Attachment.objects.filter(request=self.req).count(), 0)
        self.assertFalse(Message.objects.filter(request=self.req, role="citizen", text__startswith="I sent").exists())
        self.client.force_login(self.maria)                                        # no file at all
        r = self.client.post(reverse("request_add_document", args=[self.req.pk]), {}, follow=True)
        self.assertContains(r, "Please choose a photo or PDF")
        self.assertContains(self.upload("big.pdf", PDF + b"0" * (5 * 1024 * 1024 + 10)), "too big")
        self.assertContains(self.upload("virus.exe", b"MZ00"), "photo (JPG, PNG, WEBP) or a PDF")

    def test_upload_rules_for_owner_closed_requests_and_limits(self):
        from .models import Attachment
        self.assertEqual(self.upload("a.pdf", PDF, user=self.juan).status_code, 404)       # not their request
        self.client.logout()
        r = self.client.post(reverse("request_add_document", args=[self.req.pk]), {"file": SimpleUploadedFile("a.pdf", PDF)})
        self.assertEqual(r.status_code, 302)                                               # anonymous: to login
        self.assertEqual(Attachment.objects.count(), 0)
        self.client.force_login(self.maria)
        self.assertEqual(self.client.get(reverse("request_add_document", args=[self.req.pk])).status_code, 405)
        self.req.status = "Closed"
        self.req.save()
        self.assertContains(self.upload("a.pdf", PDF), "closed")
        self.req.status = "Under review"
        self.req.save()
        for i in range(10):
            self.assertContains(self.upload(f"f{i}.pdf", PDF), "Document sent")
        self.assertContains(self.upload("one-more.pdf", PDF), "up to 10 documents")
        self.assertEqual(Attachment.objects.filter(request=self.req).count(), 10)

    def test_complaint_form_checks_upload_type_and_size(self):
        from django.core.exceptions import ValidationError
        from .forms import ComplaintForm
        form = ComplaintForm()
        for field in ("valid_id", "evidence"):
            with self.assertRaises(ValidationError):
                form.fields[field].clean(SimpleUploadedFile("x.exe", b"MZ"))
            with self.assertRaises(ValidationError):
                form.fields[field].clean(SimpleUploadedFile("big.pdf", b"0" * (5 * 1024 * 1024 + 1)))
            self.assertTrue(form.fields[field].clean(SimpleUploadedFile("ok.png", PNG)))

    def test_citizen_pages_still_work(self):
        d = self.doc()
        self.client.force_login(self.maria)
        for name, args in (("my_requests", []), ("request_detail", [self.req.pk]), ("messages_inbox", []), ("profile", []),
                           ("appointments", []), ("notifications", []), ("account_settings", [])):
            self.assertEqual(self.client.get(reverse(name, args=args)).status_code, 200, name)
        r = self.client.get(reverse("request_detail", args=[self.req.pk]))
        self.assertContains(r, "Send document")
        self.assertContains(r, d.filename)
        self.req.status = "Closed"
        self.req.save()
        self.assertNotContains(self.client.get(reverse("request_detail", args=[self.req.pk])), "Send document")

    # ----- migration backfill -----
    def test_backfill_gives_old_uploads_a_document_row(self):
        import importlib
        from django.apps import apps
        from .models import Attachment
        mig = importlib.import_module("core.migrations.0013_documents_and_citizen_flags")
        old = LegalRequest.objects.create(user=self.juan, kind="complain", practice_area="Not sure", title="Old one", details="x",
                                          against="Someone", valid_id=SimpleUploadedFile("old-id.png", PNG), evidence=SimpleUploadedFile("old-ev.pdf", PDF))
        self.assertEqual(Attachment.objects.filter(request=old).count(), 0)
        mig.backfill_attachments(apps, None)
        mig.backfill_attachments(apps, None)                                       # running twice adds nothing
        rows = Attachment.objects.filter(request=old)
        self.assertEqual({r.kind for r in rows}, {"valid_id", "evidence"})
        self.assertEqual(rows.count(), 2)
        self.assertTrue(all(r.uploaded_by_id == self.juan.pk and not r.reviewed for r in rows))

    # ----- citizens -----
    def test_citizen_list_shows_citizens_only_with_filters(self):
        get_profile(self.maria).phone = "09171234567"
        p = get_profile(self.maria)
        p.phone = "09171234567"
        p.save()
        IdVerification.objects.create(user=self.maria, id_type="UMID", status="verified")
        IdVerification.objects.create(user=self.juan, id_type="UMID", status="pending")
        self.client.force_login(self.staff)
        url = reverse("staff_citizens")
        r = self.client.get(url)
        self.assertEqual({u.pk for u in r.context["page"]}, {self.maria.pk, self.juan.pk})     # no staff, no attorney
        for query, expect in (({"q": "mari"}, {self.maria.pk}), ({"q": "juan@example"}, {self.juan.pk}), ({"q": "0917"}, {self.maria.pk}),
                              ({"id": "verified"}, {self.maria.pk}), ({"id": "pending"}, {self.juan.pk}), ({"id": "rejected"}, set()),
                              ({"id": "none"}, set()), ({"q": "staff1"}, set())):
            self.assertEqual({u.pk for u in self.client.get(url, query).context["page"]}, expect, query)
        self.assertEqual(self.client.get(url, {"id": "junk", "page": "junk"}).status_code, 200)
        pj = get_profile(self.juan)
        pj.flagged_for_attorney = True
        pj.save()
        r = self.client.get(url, {"flagged": "1"})
        self.assertEqual([u.pk for u in r.context["page"]], [self.juan.pk])
        self.assertEqual(next(iter(self.client.get(url).context["page"])).pk, self.juan.pk)    # flagged ones come first
        self.assertContains(r, "Flagged")

    def test_citizens_are_paginated_by_20(self):
        for i in range(22):
            make(f"extra{i}", "citizen")
        self.client.force_login(self.staff)
        r = self.client.get(reverse("staff_citizens"))
        self.assertEqual((len(r.context["page"]), r.context["page"].paginator.num_pages), (20, 2))

    def test_citizen_profile_pages(self):
        d = self.doc()
        IdVerification.objects.create(user=self.maria, id_type="UMID", status="pending")
        self.client.force_login(self.staff)
        base = reverse("staff_citizen_detail", args=[self.maria.pk])
        r = self.client.get(base)
        self.assertContains(r, "Verification")
        self.assertContains(r, "Pending")
        self.assertContains(r, "Flag for attorney review")
        r = self.client.get(base, {"tab": "requests"})
        self.assertContains(r, self.req.reference)
        r = self.client.get(base, {"tab": "documents"})
        self.assertContains(r, d.filename)
        self.assertContains(r, 'name="citizen"')
        self.assertEqual(self.client.get(base, {"tab": "junk"}).context["tab"], "overview")
        # staff and attorney accounts have no page here, and a missing id is a 404
        for pk in (self.staff.pk, self.atty.pk, 999999):
            self.assertEqual(self.client.get(reverse("staff_citizen_detail", args=[pk])).status_code, 404)
        # no deleting or deactivating from this page
        r = self.client.get(base)
        for word in ("Delete", "Deactivate", "Remove account"):
            self.assertNotContains(r, f">{word}")

    def test_flagging_a_citizen_for_the_attorney(self):
        self.client.force_login(self.staff)
        url = reverse("staff_citizen_flag", args=[self.maria.pk])
        for bad in ("", "no", "x" * 301):                                           # validation failures change nothing
            self.client.post(url, {"reason": bad})
        self.assertFalse(get_profile(self.maria).flagged_for_attorney)
        self.assertFalse(self.logs("citizen").exists())
        self.client.post(url, {"reason": "Three complaints against the same person in a month"})
        p = get_profile(self.maria)
        self.assertEqual((p.flagged_for_attorney, p.flagged_by), (True, self.staff))
        self.assertIn("Three complaints", p.flag_reason)
        self.assertIsNotNone(p.flagged_at)
        self.assertEqual(self.logs("citizen").filter(actor=self.staff, target="maria", detail__icontains="Flagged for attorney review").count(), 1)
        # the attorneys are notified; the staff member who flagged and the citizen are not
        self.assertEqual({n.user_id for n in Notification.objects.filter(text__icontains="flagged")}, {self.atty.pk, self.atty2.pk})
        self.assertFalse(Notification.objects.filter(user=self.maria).exists())
        # flagging again is refused and keeps the first reason
        self.client.post(url, {"reason": "A different reason entirely"})
        p.refresh_from_db()
        self.assertIn("Three complaints", p.flag_reason)
        self.assertEqual(self.logs("citizen").count(), 1)
        # the attorney sees it, and when she flags somebody she is not notified herself
        self.client.force_login(self.atty)
        self.assertContains(self.client.get(reverse("staff_citizen_detail", args=[self.maria.pk])), "Three complaints")
        before = Notification.objects.filter(user=self.atty).count()
        self.client.post(reverse("staff_citizen_flag", args=[self.juan.pk]), {"reason": "Needs my attention"})
        self.assertEqual(Notification.objects.filter(user=self.atty).count(), before)
        self.assertTrue(Notification.objects.filter(user=self.atty2, text__icontains="Juan").exists())

    def test_staff_and_attorney_accounts_cannot_be_flagged_or_changed_here(self):
        self.client.force_login(self.staff)
        for pk in (self.staff.pk, self.atty.pk, self.atty2.pk):
            self.assertEqual(self.client.post(reverse("staff_citizen_flag", args=[pk]), {"reason": "Trying this out"}).status_code, 404)
        self.client.force_login(self.atty)
        self.assertEqual(self.client.post(reverse("staff_citizen_unflag", args=[self.staff.pk])).status_code, 404)
        self.assertFalse(get_profile(self.staff).flagged_for_attorney)

    def test_there_is_no_way_to_delete_a_citizen_here(self):
        names = {p.name for p in __import__("core.urls", fromlist=["urlpatterns"]).urlpatterns if getattr(p, "name", None)}
        self.assertFalse({n for n in names if "delete" in n or "remove_citizen" in n or "deactivate" in n})
        self.client.force_login(self.atty)
        self.client.post(reverse("staff_citizen_detail", args=[self.maria.pk]), {"action": "delete"})   # POST on the page is not an action
        self.assertTrue(User.objects.filter(pk=self.maria.pk).exists())

    def test_sidebar_has_people_group_and_staff_pages_extend_the_app_shell(self):
        self.client.force_login(self.staff)
        r = self.client.get(reverse("staff_documents"))
        self.assertContains(r, "<p>People</p>")
        self.assertContains(r, reverse("staff_citizens"))
        for name, args in (("staff_documents", []), ("staff_citizens", []), ("staff_citizen_detail", [self.maria.pk])):
            r = self.client.get(reverse(name, args=args))
            self.assertContains(r, "staff-side")
            self.assertNotContains(r, "nav2")                                      # no public navbar


# ---------- Module 6: Messages (support chat) and Contact inquiries ----------

class MessagesAndContactTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.maria = make("maria", "citizen")
        cls.juan = make("juan", "citizen")
        cls.staff = make("staff1", "staff", staff=True)
        cls.staff2 = make("staff2", "staff", staff=True)
        cls.atty = make("atty", "attorney", superuser=True)
        cls.atty2 = make("atty2", "attorney", staff=True)

    def chat(self, user=None, handed=False, text="I need help with my land title", **extra):
        from .models import SupportChat, SupportMessage
        c = SupportChat.objects.create(user=user or self.maria, handed_to_staff=handed, **extra)
        SupportMessage.objects.create(chat=c, sender="user", text=text)
        return c

    def contact(self, **extra):
        from .models import ContactMessage
        data = dict(name="Maria Santos", email="maria@example.com", phone="0917", topic="General question", message="What are your office hours?")
        data.update(extra)
        return ContactMessage.objects.create(**data)

    def logs(self, action):
        return ActivityLog.objects.filter(action=action)

    def post(self, name, pk, user=None, **data):
        if user:
            self.client.force_login(user)
        return self.client.post(reverse(name, args=[pk]), data)

    # ----- access -----
    def test_access_for_anonymous_citizen_staff_and_attorney(self):
        c, k = self.chat(handed=True), self.contact()
        pages = [reverse("staff_messages"), reverse("staff_message_detail", args=[c.pk]), reverse("staff_contacts"), reverse("staff_contact_detail", args=[k.pk])]
        posts = [reverse(n, args=[c.pk]) for n in ("staff_message_reply", "staff_message_takeover", "staff_message_escalate", "staff_message_resolve")] + \
                [reverse(n, args=[k.pk]) for n in ("staff_contact_reply", "staff_contact_handle")]
        for url in pages:
            self.assertIn("/login/", self.client.get(url)["Location"], url)
        for url in posts:
            self.assertIn("/login/", self.client.post(url, {})["Location"], url)
        self.client.force_login(self.juan)
        for url in pages:
            self.assertEqual(self.client.get(url).status_code, 403, url)
        for url in posts:
            self.assertEqual(self.client.post(url, {"text": "hello there", "reason": "a reason", "handled": "1"}).status_code, 403, url)
        c.refresh_from_db()
        k.refresh_from_db()
        self.assertEqual((c.is_closed, c.escalated, c.assigned_to, k.is_handled, k.reply), (False, False, None, False, ""))
        for user in (self.staff, self.atty):
            self.client.force_login(user)
            for url in pages:
                self.assertEqual(self.client.get(url).status_code, 200, (user.username, url))
        for url in posts:
            self.assertEqual(self.client.get(url).status_code, 405, url)

    # ----- list -----
    def test_message_lists_tabs_filters_and_pagination(self):
        from .models import SupportChat
        ai, needs = self.chat(self.maria), self.chat(self.juan, handed=True, assigned_to=self.staff)
        done = self.chat(make("pedro", "citizen"), handed=True, is_closed=True)
        SupportChat.objects.create(user=self.maria)                                 # opened the widget, said nothing: not listed
        self.client.force_login(self.staff)
        url = reverse("staff_messages")
        ids = lambda **q: {x.pk for x in self.client.get(url, q).context["page"]}
        self.assertEqual(ids(), {needs.pk})
        self.assertEqual(ids(tab="ai"), {ai.pk})
        self.assertEqual(ids(tab="done"), {done.pk})
        self.assertEqual(ids(tab="junk", show="junk"), {needs.pk})
        self.assertEqual(ids(q="juan"), {needs.pk})
        self.assertEqual(ids(q="nobody"), set())
        self.assertEqual(ids(show="mine"), {needs.pk})                              # it is assigned to staff1
        self.assertEqual(ids(show="none"), set())
        self.assertEqual(ids(show="escalated"), set())
        free = self.chat(make("lola", "citizen"), handed=True)
        self.assertEqual(ids(show="none"), {free.pk})
        self.client.force_login(self.staff2)
        self.assertEqual(ids(show="mine"), set())
        self.client.force_login(self.staff)
        for i in range(21):
            self.chat(make(f"c{i}", "citizen"), handed=True)
        r = self.client.get(url)
        self.assertEqual((len(r.context["page"]), r.context["page"].paginator.num_pages), (20, 2))
        self.assertEqual(self.client.get(url, {"page": "junk"}).status_code, 200)

    # ----- take over from the AI -----
    def test_take_over_stops_the_ai_and_is_logged(self):
        from .models import SupportMessage
        c = self.chat()
        self.client.force_login(self.maria)
        self.client.post(reverse("support_send"), {"text": "Hello, I have a land question please"})
        bots = SupportMessage.objects.filter(chat=c, sender="bot").count()
        self.assertGreaterEqual(bots, 1)                                           # the AI answers while nobody has taken over
        self.post("staff_message_takeover", c.pk, self.staff)
        c.refresh_from_db()
        self.assertEqual((c.handed_to_staff, c.assigned_to), (True, self.staff))
        self.assertTrue(SupportMessage.objects.filter(chat=c, sender="sys", text__icontains="joined").exists())
        self.assertTrue(self.logs("message").filter(actor=self.staff, detail__icontains="Took over").exists())
        self.client.force_login(self.maria)
        r = self.client.post(reverse("support_send"), {"text": "Are you there? I still need help"})
        self.assertTrue(r.json()["staff"])
        self.assertEqual(SupportMessage.objects.filter(chat=c, sender="bot").count(), bots)   # the AI stays quiet now

    def test_assigned_chat_cannot_be_grabbed_by_other_staff_but_the_attorney_can(self):
        c = self.chat(handed=True, assigned_to=self.staff)
        self.post("staff_message_takeover", c.pk, self.staff2)
        c.refresh_from_db()
        self.assertEqual(c.assigned_to, self.staff)
        self.assertFalse(self.logs("message").exists())
        self.post("staff_message_takeover", c.pk, self.atty)
        c.refresh_from_db()
        self.assertEqual(c.assigned_to, self.atty)

    # ----- reply -----
    def test_reply_needs_a_takeover_is_validated_notified_and_logged(self):
        from .models import SupportMessage
        c = self.chat()
        self.post("staff_message_reply", c.pk, self.staff, text="Good day, how can I help?")   # the AI still has it: refused
        self.assertFalse(SupportMessage.objects.filter(chat=c, sender="staff").exists())
        self.post("staff_message_takeover", c.pk)
        for bad in ("", "   ", "x" * 1001):
            self.post("staff_message_reply", c.pk, text=bad)
        self.assertFalse(SupportMessage.objects.filter(chat=c, sender="staff").exists())
        self.post("staff_message_reply", c.pk, text="Good day, how can I help?")
        m = SupportMessage.objects.get(chat=c, sender="staff")
        self.assertEqual((m.staff, m.text), (self.staff, "Good day, how can I help?"))
        self.assertEqual(Notification.objects.filter(user=self.maria, text__icontains="replied in your support chat").count(), 1)
        self.post("staff_message_reply", c.pk, text="A second line")                         # no notification spam while unread
        self.assertEqual(Notification.objects.filter(user=self.maria, text__icontains="replied in your support chat").count(), 1)
        self.assertEqual(self.logs("message").filter(detail__icontains="Replied").count(), 2)
        self.client.force_login(self.maria)                                                 # the citizen sees it under Messages
        self.assertContains(self.client.get(reverse("messages_inbox"), {"r": "support"}), "Good day, how can I help?")

    # ----- escalate and resolve -----
    def test_escalate_to_the_attorney(self):
        from .models import SupportMessage
        c = self.chat(handed=True, assigned_to=self.staff)
        for bad in ("", "no", "x" * 301):
            self.post("staff_message_escalate", c.pk, self.staff, reason=bad)
        c.refresh_from_db()
        self.assertFalse(c.escalated)
        self.post("staff_message_escalate", c.pk, reason="She threatens to sue the barangay")
        c.refresh_from_db()
        self.assertEqual((c.escalated, c.escalated_by), (True, self.staff))
        self.assertIn("threatens", c.escalation_reason)
        self.assertEqual({n.user_id for n in Notification.objects.filter(text__icontains="passed a support chat")}, {self.atty.pk, self.atty2.pk})
        self.assertTrue(self.logs("message").filter(detail__icontains="Escalated").exists())
        self.post("staff_message_escalate", c.pk, reason="Another reason here")             # already with her: nothing changes
        self.assertEqual(self.logs("message").filter(detail__icontains="Escalated").count(), 1)
        self.client.force_login(self.maria)                                                 # the citizen is told, but never sees why
        r = self.client.get(reverse("messages_inbox"), {"r": "support"})
        self.assertContains(r, "passed to Atty. Shine")
        self.assertNotContains(r, "threatens")
        self.client.force_login(self.atty)
        self.assertContains(self.client.get(reverse("staff_message_detail", args=[c.pk])), "threatens")
        self.assertEqual({x.pk for x in self.client.get(reverse("staff_messages"), {"show": "escalated"}).context["page"]}, {c.pk})

    def test_resolve_and_the_attorney_only_rule_for_escalated_chats(self):
        from .models import SupportChat, SupportMessage
        plain = self.chat(handed=True)
        self.post("staff_message_resolve", plain.pk, self.staff)
        plain.refresh_from_db()
        self.assertEqual((plain.is_closed, plain.resolved_by), (True, self.staff))
        self.assertTrue(SupportMessage.objects.filter(chat=plain, sender="sys", text__icontains="resolved").exists())
        self.assertTrue(Notification.objects.filter(user=self.maria, text__icontains="marked resolved").exists())
        self.assertTrue(self.logs("message").filter(detail__icontains="Marked resolved").exists())
        before = SupportMessage.objects.filter(chat=plain).count()                          # a resolved chat takes no more actions
        self.post("staff_message_resolve", plain.pk)
        self.post("staff_message_reply", plain.pk, text="Too late to reply")
        self.assertEqual(SupportMessage.objects.filter(chat=plain).count(), before)
        self.client.force_login(self.maria)                                                 # the citizen can start a fresh chat
        self.client.post(reverse("support_send"), {"text": "I have another question for you"})
        self.assertEqual(SupportChat.objects.filter(user=self.maria).count(), 2)
        esc = self.chat(self.juan, handed=True, escalated=True, escalated_by=self.staff, escalation_reason="Sensitive")
        self.assertEqual(self.post("staff_message_resolve", esc.pk, self.staff).status_code, 403)
        esc.refresh_from_db()
        self.assertFalse(esc.is_closed)
        self.client.force_login(self.staff)
        r = self.client.get(reverse("staff_message_detail", args=[esc.pk]))
        self.assertNotContains(r, "Mark resolved")
        self.assertContains(r, "Only Atty. Shine can resolve")
        self.post("staff_message_resolve", esc.pk, self.atty)
        esc.refresh_from_db()
        self.assertTrue(esc.is_closed)

    # ----- contact inquiries -----
    def test_contact_lists_tabs_filters_and_pagination(self):
        new, old = self.contact(), self.contact(name="Pedro", email="p@example.com", topic="Feedback", message="Great service", is_handled=True)
        self.client.force_login(self.staff)
        url = reverse("staff_contacts")
        ids = lambda **q: {x.pk for x in self.client.get(url, q).context["page"]}
        self.assertEqual(ids(), {new.pk})
        self.assertEqual(ids(tab="handled"), {old.pk})
        self.assertEqual(ids(tab="junk", topic="junk"), {new.pk})
        self.assertEqual(ids(q="office hours"), {new.pk})
        self.assertEqual(ids(q="maria@"), {new.pk})
        self.assertEqual(ids(topic="Feedback"), set())
        self.assertEqual(ids(tab="handled", topic="Feedback"), {old.pk})
        for i in range(21):
            self.contact(name=f"N{i}")
        r = self.client.get(url)
        self.assertEqual((len(r.context["page"]), r.context["page"].paginator.num_pages), (20, 2))

    def test_reply_to_an_inquiry_emails_notifies_and_logs(self):
        from django.core import mail
        k = self.contact()
        self.client.force_login(self.staff)
        for bad in ("", "no", "x" * 1501):
            self.post("staff_contact_reply", k.pk, text=bad)
        k.refresh_from_db()
        self.assertEqual((k.reply, k.is_handled, len(mail.outbox)), ("", False, 0))
        self.post("staff_contact_reply", k.pk, text="We are open Monday to Friday, 9 AM to 5 PM.")
        k.refresh_from_db()
        self.assertEqual((k.is_handled, k.handled_by, k.replied_by), (True, self.staff, self.staff))
        self.assertIsNotNone(k.replied_at)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["maria@example.com"])
        self.assertIn("9 AM to 5 PM", mail.outbox[0].body)
        self.assertTrue(mail.outbox[0].subject.startswith("Re: General question"))
        self.assertTrue(Notification.objects.filter(user=self.maria, text__icontains="replied to your message").exists())   # she has an account
        self.assertEqual(self.logs("contact").filter(detail__icontains="Replied").count(), 1)
        self.post("staff_contact_reply", k.pk, text="A second reply should not go out")      # one reply per inquiry
        self.assertEqual((len(mail.outbox), self.logs("contact").count()), (1, 1))
        self.assertContains(self.client.get(reverse("staff_contact_detail", args=[k.pk])), "9 AM to 5 PM")
        self.assertFalse(Notification.objects.filter(user=self.juan).exists())

    def test_a_failed_email_still_saves_the_reply_and_tells_staff(self):
        from unittest import mock
        k = self.contact(email="nobody@example.com")
        self.client.force_login(self.staff)
        with mock.patch("core.staff_views.send_mail", side_effect=OSError("smtp down")):
            r = self.client.post(reverse("staff_contact_reply", args=[k.pk]), {"text": "Here is your answer"}, follow=True)
        k.refresh_from_db()
        self.assertEqual((k.reply, k.is_handled), ("Here is your answer", True))
        self.assertContains(r, "email could not be sent")
        self.assertFalse(Notification.objects.exists())                                      # no account with that email

    def test_mark_handled_without_a_reply_is_logged_and_repeatable(self):
        k = self.contact()
        self.post("staff_contact_handle", k.pk, self.staff, handled="1")
        self.post("staff_contact_handle", k.pk, handled="1")
        k.refresh_from_db()
        self.assertEqual((k.is_handled, k.handled_by, k.reply), (True, self.staff, ""))
        self.assertEqual(self.logs("contact").count(), 1)
        self.post("staff_contact_handle", k.pk, handled="0")
        k.refresh_from_db()
        self.assertEqual((k.is_handled, k.handled_by, k.handled_at), (False, None, None))
        self.assertEqual(self.logs("contact").count(), 2)
        self.assertEqual(self.post("staff_contact_handle", 99999, handled="1").status_code, 404)

    def test_account_deletion_requests_are_not_deletable_by_staff(self):
        k = self.contact(message="Account deletion request.")
        self.client.force_login(self.staff)
        r = self.client.get(reverse("staff_contact_detail", args=[k.pk]))
        self.assertContains(r, "Staff cannot delete accounts")
        self.assertTrue(User.objects.filter(pk=self.maria.pk).exists())

    def test_public_contact_page_and_sidebar_still_work(self):
        self.assertEqual(self.client.get(reverse("contact")).status_code, 200)
        r = self.client.post(reverse("contact"), {"name": "Ana Reyes", "email": "ana@example.com", "topic": "General question", "message": "Do you handle land cases here?"})
        self.assertEqual(r.status_code, 302)
        self.client.force_login(self.staff)
        r = self.client.get(reverse("staff_contacts"))
        self.assertContains(r, "Ana Reyes")
        self.assertContains(r, "<p>Inbox</p>")
        for name in ("staff_messages", "staff_contacts"):
            r = self.client.get(reverse(name))
            self.assertContains(r, "staff-side")
            self.assertNotContains(r, "nav2")


class AnnouncementsAndFaqTests(TestCase):
    """Module 7: staff manage announcements and FAQs; the public page, chat and AI helper follow their state."""

    @classmethod
    def setUpTestData(cls):
        from .models import FAQ
        cls.citizen = make("maria", "citizen")
        cls.staff = make("staff1", "staff", staff=True)
        cls.atty = make("atty", "attorney", superuser=True)
        cls.faq = FAQ.objects.create(question="What are the office hours?", answer="Monday to Friday, 9 AM to 5 PM.",
                                     keywords="hours,oras", order=1, category="office")

    def ann_data(self, **over):
        data = {"title": "Barangay legal clinic", "type": "Event", "summary": "Free legal questions at the hall.",
                "content": "First paragraph of the text.\r\n\r\nSecond paragraph here.", "details": "When: Dec 20, 9 AM\nCost: Free",
                "image": "img/ann-1.jpg", "published_on": today().isoformat()}
        data.update(over)
        return data

    def faq_data(self, **over):
        data = {"question": "How do I cancel my booking?", "answer": "Open Appointments and tap Cancel.",
                "category": "appointments", "keywords": "cancel, Re-schedule , cancel", "order": "5", "is_active": "on"}
        data.update(over)
        return data

    def ann(self, status="published", days=0, title="Live one"):
        from .models import Announcement
        return Announcement.objects.create(title=title, type="Notice", summary="A summary line here.", content="Body text of it.",
                                           details="", image="img/ann-2.jpg", status=status,
                                           published_on=today() + datetime.timedelta(days=days))

    # ---- access ----
    def test_access_rules(self):
        from .models import Announcement
        a = Announcement.objects.first()
        gets = [reverse("staff_announcements"), reverse("staff_announcement_new"), reverse("staff_announcement_edit", args=[a.pk]),
                reverse("staff_faqs"), reverse("staff_faq_new"), reverse("staff_faq_edit", args=[self.faq.pk])]
        posts = [reverse("staff_announcement_status", args=[a.pk]), reverse("staff_faq_status", args=[self.faq.pk])]
        for url in gets + posts:
            r = self.client.post(url, {"action": "archive"}) if url in posts else self.client.get(url)
            self.assertEqual(r.status_code, 302, url)
            self.assertIn("/login/", r["Location"])
        self.client.force_login(self.citizen)
        for url in gets:
            self.assertEqual(self.client.get(url).status_code, 403, url)
        for url in posts:
            self.assertEqual(self.client.post(url, {"action": "archive"}).status_code, 403, url)
        a.refresh_from_db(); self.faq.refresh_from_db()
        self.assertEqual(a.status, "published")
        self.assertFalse(self.faq.is_archived)
        for user in (self.staff, self.atty):
            self.client.force_login(user)
            for url in gets:
                self.assertEqual(self.client.get(url).status_code, 200, (user.username, url))

    def test_status_changes_need_post(self):
        from .models import Announcement
        self.client.force_login(self.staff)
        a = Announcement.objects.first()
        self.assertEqual(self.client.get(reverse("staff_announcement_status", args=[a.pk])).status_code, 405)
        self.assertEqual(self.client.get(reverse("staff_faq_status", args=[self.faq.pk])).status_code, 405)

    def test_sidebar_has_content_group(self):
        self.client.force_login(self.staff)
        html = self.client.get(reverse("staff_dashboard")).content.decode()
        self.assertIn("<p>Content</p>", html)
        self.assertIn(reverse("staff_announcements"), html)
        self.assertIn(reverse("staff_faqs"), html)

    # ---- announcements ----
    def test_migration_seeded_the_three_announcements(self):
        from .models import Announcement
        titles = list(Announcement.objects.filter(status="published").values_list("title", flat=True))
        self.assertEqual(len(titles), 3)
        self.assertEqual(titles[0], "Free legal clinic in Brgy. Ibabang Dupay")
        clinic = Announcement.objects.get(title__startswith="Free legal clinic")
        self.assertEqual(len(clinic.paragraphs()), 3)
        self.assertEqual(clinic.detail_pairs()[0], ("When", "Dec 12, 2026 \u00b7 9:00 AM to 12:00 NN"))

    def test_public_page_keeps_output_shape_and_date_format(self):
        r = self.client.get(reverse("announcements"))
        first = r.context["items"][0]
        self.assertEqual(set(first), {"date", "type", "title", "body", "color", "img", "paras", "details"})
        self.assertEqual(first["date"], "Dec 5, 2026")
        self.assertEqual(first["color"], "#ec1c6b")
        self.assertTrue(first["img"].endswith("img/ann-2.jpg"))
        self.assertEqual(first["details"][2], {"k": "Cost", "v": "Free"})

    def test_public_page_shows_only_live_announcements(self):
        self.ann("published", 0, "Live today")
        self.ann("draft", -1, "A draft")
        self.ann("archived", -1, "Old archived")
        self.ann("published", 3, "Future one")
        titles = [a["title"] for a in self.client.get(reverse("announcements")).context["items"]]
        self.assertEqual(titles[0], "Live today")
        for hidden in ("A draft", "Old archived", "Future one"):
            self.assertNotIn(hidden, titles)

    def test_public_page_text_is_escaped(self):
        self.ann("published", 0, "<script>alert(1)</script>")
        html = self.client.get(reverse("announcements")).content.decode()
        self.assertNotIn("<script>alert(1)</script>", html)

    def test_public_page_with_nothing_live(self):
        from .models import Announcement
        Announcement.objects.update(status="archived")
        r = self.client.get(reverse("announcements"))
        self.assertContains(r, "No announcements yet.")

    def test_create_draft_and_publish_are_logged(self):
        from .models import Announcement
        self.client.force_login(self.staff)
        r = self.client.post(reverse("staff_announcement_new"), self.ann_data(publish="0"))
        self.assertEqual(r.status_code, 302)
        a = Announcement.objects.get(title="Barangay legal clinic")
        self.assertEqual((a.status, a.created_by, a.updated_by), ("draft", self.staff, self.staff))
        self.assertEqual(a.content, "First paragraph of the text.\n\nSecond paragraph here.")
        self.assertEqual(a.detail_pairs(), [("When", "Dec 20, 9 AM"), ("Cost", "Free")])
        self.assertNotIn("Barangay legal clinic", [x["title"] for x in self.client.get(reverse("announcements")).context["items"]])
        self.client.post(reverse("staff_announcement_status", args=[a.pk]), {"action": "publish"})
        a.refresh_from_db()
        self.assertEqual(a.status, "published")
        self.assertEqual(self.client.get(reverse("announcements")).context["items"][0]["title"], "Barangay legal clinic")
        logs = list(ActivityLog.objects.filter(action="announcement").order_by("pk").values_list("actor", "target", "detail"))
        self.assertEqual(len(logs), 2)
        self.assertEqual(logs[0][:2], (self.staff.pk, f"Announcement #{a.pk}"))
        self.assertIn("Created draft", logs[0][2])
        self.assertIn("Published", logs[1][2])

    def test_create_and_publish_at_once(self):
        from .models import Announcement
        self.client.force_login(self.atty)
        self.client.post(reverse("staff_announcement_new"), self.ann_data(publish="1"))
        self.assertEqual(Announcement.objects.get(title="Barangay legal clinic").status, "published")

    def test_edit_keeps_status_and_records_editor(self):
        a = self.ann("published", 0, "Before")
        self.client.force_login(self.atty)
        r = self.client.post(reverse("staff_announcement_edit", args=[a.pk]), self.ann_data(title="After edit", publish="1"))
        self.assertEqual(r.status_code, 302)
        a.refresh_from_db()
        self.assertEqual((a.title, a.status, a.updated_by), ("After edit", "published", self.atty))
        self.assertTrue(ActivityLog.objects.filter(action="announcement", detail__contains="Edited").exists())

    def test_unpublish_archive_restore(self):
        a = self.ann("published", 0, "Cycle")
        self.client.force_login(self.staff)
        url = reverse("staff_announcement_status", args=[a.pk])
        self.client.post(url, {"action": "unpublish"}); a.refresh_from_db()
        self.assertEqual(a.status, "draft")
        self.client.post(url, {"action": "archive"}); a.refresh_from_db()
        self.assertEqual(a.status, "archived")
        self.client.post(url, {"action": "publish"}); a.refresh_from_db()   # archived can't jump straight to published
        self.assertEqual(a.status, "archived")
        r = self.client.get(reverse("staff_announcement_edit", args=[a.pk]))   # restore first, then edit
        self.assertEqual(r.status_code, 302)
        self.client.post(url, {"action": "restore"}); a.refresh_from_db()
        self.assertEqual(a.status, "draft")
        self.client.post(url, {"action": "delete"}); a.refresh_from_db()
        self.assertEqual(a.status, "draft")
        self.assertEqual(ActivityLog.objects.filter(action="announcement").count(), 3)

    def test_scheduled_announcement_shows_in_staff_list_but_not_public(self):
        self.ann("published", 5, "Next week")
        self.client.force_login(self.staff)
        self.assertContains(self.client.get(reverse("staff_announcements")), "Scheduled")
        self.client.logout()
        self.assertNotIn("Next week", [x["title"] for x in self.client.get(reverse("announcements")).context["items"]])

    def test_announcement_validation(self):
        from .models import Announcement
        self.client.force_login(self.staff)
        before = Announcement.objects.count()
        bad = [{"title": "Hi"}, {"summary": "short"}, {"content": "tiny"},
               {"details": "No colon here"}, {"details": "\n".join(f"K{i}: v" for i in range(9))}, {"details": ": value"},
               {"image": "../../settings.py"}, {"type": "Party"}, {"published_on": "2019-01-01"},
               {"published_on": (today() + datetime.timedelta(days=400)).isoformat()}, {"content": "x " * 2100}]
        for over in bad:
            r = self.client.post(reverse("staff_announcement_new"), self.ann_data(**over))
            self.assertEqual(r.status_code, 200, over)
            self.assertTrue(r.context["form"].errors, over)
        self.assertEqual(Announcement.objects.count(), before)
        self.assertFalse(ActivityLog.objects.filter(action="announcement").exists())

    def test_staff_list_tabs_and_search(self):
        self.ann("draft", 0, "Draft about water")
        self.client.force_login(self.staff)
        r = self.client.get(reverse("staff_announcements"), {"tab": "draft", "q": "water"})
        self.assertContains(r, "Draft about water")
        self.assertContains(r, "Drafts (1)")
        self.assertContains(r, "Published (3)")
        r = self.client.get(reverse("staff_announcements"), {"tab": "draft", "q": "nothing-like-this"})
        self.assertContains(r, "No announcements match")
        self.assertNotContains(r, 'class="pop', html=False)

    def test_back_link_cannot_leave_the_site(self):
        a = self.ann("published", 0, "Back test")
        self.client.force_login(self.staff)
        r = self.client.post(reverse("staff_announcement_status", args=[a.pk]), {"action": "unpublish", "back": "//evil.example.com"})
        self.assertEqual(r["Location"], reverse("staff_announcements"))
        r = self.client.post(reverse("staff_announcement_status", args=[a.pk]), {"action": "archive", "back": "?tab=draft&page=2"})
        self.assertEqual(r["Location"], reverse("staff_announcements") + "?tab=draft&page=2")

    # ---- FAQ ----
    def test_faq_create_normalizes_keywords_and_logs(self):
        from .models import FAQ
        self.client.force_login(self.staff)
        r = self.client.post(reverse("staff_faq_new"), self.faq_data())
        self.assertEqual(r.status_code, 302)
        f = FAQ.objects.get(question="How do I cancel my booking?")
        self.assertEqual((f.keywords, f.category, f.order, f.is_active, f.is_archived), ("cancel,re-schedule", "appointments", 5, True, False))
        log = ActivityLog.objects.get(action="faq")
        self.assertEqual((log.actor, log.target), (self.staff, f"FAQ #{f.pk}"))

    def test_faq_validation(self):
        from .models import FAQ
        self.client.force_login(self.staff)
        bad = [{"keywords": "id, book"}, {"keywords": ",".join(f"word{i}" for i in range(11))},
               {"question": "what are the OFFICE hours?"}, {"question": "Hi"}, {"answer": "Short"},
               {"order": "-1"}, {"order": "5000"}, {"category": "secret"}, {"keywords": "a" * 41}]
        for over in bad:
            r = self.client.post(reverse("staff_faq_new"), self.faq_data(**over))
            self.assertEqual(r.status_code, 200, over)
            self.assertTrue(r.context["form"].errors, over)
        self.assertEqual(FAQ.objects.count(), 1)

    def test_faq_edit_same_question_allowed(self):
        self.client.force_login(self.atty)
        r = self.client.post(reverse("staff_faq_edit", args=[self.faq.pk]),
                             self.faq_data(question="What are the office hours?", answer="Monday to Friday, 8 AM to 5 PM."))
        self.assertEqual(r.status_code, 302)
        self.faq.refresh_from_db()
        self.assertEqual(self.faq.answer, "Monday to Friday, 8 AM to 5 PM.")

    def test_faq_duplicate_check_includes_archived(self):
        self.faq.is_archived, self.faq.is_active = True, False
        self.faq.save()
        self.client.force_login(self.staff)
        r = self.client.post(reverse("staff_faq_new"), self.faq_data(question="WHAT ARE THE OFFICE HOURS?"))
        self.assertEqual(r.status_code, 200)
        self.assertIn("question", r.context["form"].errors)

    def test_hide_and_archive_remove_faq_from_chat_and_bot(self):
        from . import views as core_views
        from .supportbot import SORRY, bot_reply
        self.assertEqual(bot_reply("what time oras ng office", core_views.support_faqs())[0], self.faq.answer)
        self.assertEqual([f["question"] for f in self.client.get(reverse("home")).context["faqs"]], ["What are the office hours?"])
        self.client.force_login(self.staff)
        url = reverse("staff_faq_status", args=[self.faq.pk])
        self.client.post(url, {"action": "hide"})
        self.faq.refresh_from_db()
        self.assertFalse(self.faq.is_active)
        self.assertEqual(bot_reply("what time oras ng office", core_views.support_faqs())[0], SORRY)
        self.client.post(url, {"action": "show"})
        self.client.post(url, {"action": "archive"})
        self.faq.refresh_from_db()
        self.assertEqual((self.faq.is_active, self.faq.is_archived), (False, True))
        self.assertEqual(core_views.support_faqs(), [])
        self.client.logout()
        self.assertEqual(self.client.get(reverse("home")).context["faqs"], [])
        self.client.force_login(self.staff)
        self.client.post(url, {"action": "show"})          # an archived FAQ can't be shown without restoring it
        self.faq.refresh_from_db()
        self.assertFalse(self.faq.is_active)
        self.assertEqual(self.client.get(reverse("staff_faq_edit", args=[self.faq.pk])).status_code, 302)
        self.client.post(url, {"action": "restore"})
        self.faq.refresh_from_db()
        self.assertEqual((self.faq.is_active, self.faq.is_archived), (False, False))
        self.assertEqual(ActivityLog.objects.filter(action="faq").count(), 4)

    def test_archived_row_with_active_flag_is_still_kept_out_of_chat(self):
        """Safeguard: even if is_active was set back on an archived FAQ (e.g. in the admin), the chat ignores it."""
        from . import views as core_views
        self.faq.is_archived = True
        self.faq.save()
        self.assertEqual(core_views.support_faqs(), [])

    def test_only_first_12_reach_chat_and_rest_are_marked(self):
        from .models import FAQ
        for i in range(13):
            FAQ.objects.create(question=f"Extra question number {i}?", answer="An answer for it.", keywords="", order=10 + i)
        self.client.force_login(self.staff)
        r = self.client.get(reverse("staff_faqs"))
        self.assertContains(r, 'badge-yellow">Not in chat', count=2)
        self.assertContains(r, "Active (14)")
        self.assertEqual(len(self.client.get(reverse("home")).context["faqs"]), 12)

    def test_faq_filters(self):
        from .models import FAQ
        FAQ.objects.create(question="Do I need an account?", answer="Yes, to send a request.", keywords="account", category="account")
        self.client.force_login(self.staff)
        r = self.client.get(reverse("staff_faqs"), {"category": "account"})
        self.assertContains(r, "Do I need an account?")
        self.assertNotContains(r, "What are the office hours?")
        r = self.client.get(reverse("staff_faqs"), {"q": "oras"})
        self.assertContains(r, "What are the office hours?")

    def test_citizen_pages_still_work(self):
        self.client.force_login(self.citizen)
        for name in ("home", "announcements", "my_requests", "messages_inbox", "notifications", "profile"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)


class FeedbackReportsProfileTests(TestCase):
    """Module 8: Feedback (K), Reports (L) and My profile (N)."""

    @classmethod
    def setUpTestData(cls):
        from .models import Feedback
        cls.citizen = make("maria", "citizen")
        cls.other = make("juan", "citizen")
        cls.staff = make("staff1", "staff", staff=True)
        cls.staff2 = make("staff2", "staff", staff=True)
        cls.atty = make("atty", "attorney", superuser=True)
        cls.r1 = LegalRequest.objects.create(user=cls.citizen, kind="ask", practice_area="Family Law", title="=cmd|' /C calc'!A0",
                                             details="d", reference="INQ-1", status="Closed")
        cls.r2 = LegalRequest.objects.create(user=cls.other, kind="complain", practice_area="Labor Law", title="Unpaid wages",
                                             details="d", reference="CMP-2", status="Resolved")
        cls.r3 = LegalRequest.objects.create(user=cls.citizen, kind="book", practice_area="Family Law", title="Visit", details="d",
                                             reference="APT-3", status="Scheduled", appointment_date=today(), appointment_time="9:00 AM",
                                             mode="In person")
        cls.f1 = Feedback.objects.create(request=cls.r1, rating=2, comment='=HYPERLINK("x") Slow reply')
        cls.f2 = Feedback.objects.create(request=cls.r2, rating=5, comment="")

    PAGES = ["staff_feedback", "staff_reports", "staff_profile"]

    # ----- access -----
    def test_anonymous_goes_to_login(self):
        for name in self.PAGES:
            r = self.client.get(reverse(name))
            self.assertEqual(r.status_code, 302, name)
            self.assertIn("/login/", r["Location"])
        for fmt in ("pdf", "xlsx"):
            self.assertEqual(self.client.get(reverse("staff_report_export", args=[fmt]))["Location"][:7], "/login/")

    def test_citizen_is_blocked_on_the_server(self):
        self.client.force_login(self.citizen)
        for name in self.PAGES:
            self.assertEqual(self.client.get(reverse(name)).status_code, 403, name)
        for fmt in ("pdf", "xlsx"):
            self.assertEqual(self.client.get(reverse("staff_report_export", args=[fmt])).status_code, 403)
        self.assertEqual(self.client.post(reverse("staff_profile"), {"section": "details", "full_name": "X Y", "email": "x@y.com"}).status_code, 403)
        self.assertEqual(ActivityLog.objects.count(), 0)

    def test_staff_and_attorney_can_open_pages_and_sidebar_links_exist(self):
        for user in (self.staff, self.atty):
            self.client.force_login(user)
            for name in self.PAGES:
                r = self.client.get(reverse(name))
                self.assertEqual(r.status_code, 200, (user.username, name))
                for link in (reverse("staff_feedback"), reverse("staff_reports"), reverse("staff_profile")):
                    self.assertContains(r, f'href="{link}"')
        for name in ("staff_reports", "staff_feedback"):
            self.assertContains(self.client.get(reverse(name)), 'class="staff-side"')

    # ----- feedback -----
    def test_feedback_lists_real_records_and_filters(self):
        self.client.force_login(self.staff)
        r = self.client.get(reverse("staff_feedback"))
        self.assertContains(r, "INQ-1")
        self.assertContains(r, "CMP-2")
        self.assertContains(r, "average rating 3.5 of 5")
        low = self.client.get(reverse("staff_feedback"), {"rating": "low"})
        self.assertContains(low, "INQ-1")
        self.assertNotContains(low, "CMP-2")
        self.assertContains(self.client.get(reverse("staff_feedback"), {"q": "Slow"}), "INQ-1")
        self.assertContains(self.client.get(reverse("staff_feedback"), {"q": "nothing-matches"}), "No feedback matches")

    def test_feedback_bad_filters_do_not_crash_and_page_is_read_only(self):
        self.client.force_login(self.staff)
        for params in ({"rating": "99"}, {"date_from": "nope"}, {"date_from": "2026-12-31", "date_to": "2026-01-01"}, {"page": "abc"}):
            self.assertEqual(self.client.get(reverse("staff_feedback"), params).status_code, 200, params)
        self.assertContains(self.client.get(reverse("staff_feedback"), {"date_from": "2026-12-31", "date_to": "2026-01-01"}), "end date must be on or after")
        before = self.f1.rating
        self.client.post(reverse("staff_feedback"), {"rating": 1})
        self.f1.refresh_from_db()
        self.assertEqual(self.f1.rating, before)

    def test_feedback_comment_is_escaped(self):
        from .models import Feedback
        Feedback.objects.filter(pk=self.f2.pk).update(comment="<script>alert(1)</script>")
        self.client.force_login(self.staff)
        r = self.client.get(reverse("staff_feedback"))
        self.assertNotContains(r, "<script>alert(1)</script>")
        self.assertContains(r, "&lt;script&gt;")

    # ----- reports -----
    def test_report_preview_for_each_type(self):
        self.client.force_login(self.staff)
        for rep, text in (("requests", "By practice area"), ("appointments", "By meeting type"), ("feedback", "By rating")):
            r = self.client.get(reverse("staff_reports"), {"report": rep})
            self.assertContains(r, text)
            self.assertContains(r, "Download PDF")
        self.assertContains(self.client.get(reverse("staff_reports"), {"report": "appointments"}), "APT-3")
        self.assertNotContains(self.client.get(reverse("staff_reports"), {"report": "appointments"}), "INQ-1")
        self.assertEqual(self.client.get(reverse("staff_reports"), {"report": "bogus"}).status_code, 200)   # falls back to Requests

    def test_exports_are_real_files_and_logged(self):
        self.client.force_login(self.staff)
        for rep in ("requests", "appointments", "feedback"):
            pdf = self.client.get(reverse("staff_report_export", args=["pdf"]), {"report": rep})
            self.assertEqual(pdf.status_code, 200)
            self.assertEqual(pdf["Content-Type"], "application/pdf")
            self.assertTrue(pdf.content.startswith(b"%PDF"))
            self.assertIn("attachment", pdf["Content-Disposition"])
            self.assertIn("no-store", pdf["Cache-Control"])
            xl = self.client.get(reverse("staff_report_export", args=["xlsx"]), {"report": rep})
            self.assertEqual(xl.status_code, 200)
            self.assertTrue(xl.content.startswith(b"PK"))
        self.assertEqual(ActivityLog.objects.filter(action="report", actor=self.staff).count(), 6)
        self.assertEqual(set(ActivityLog.objects.filter(action="report").values_list("target", flat=True)),
                         {"Requests report", "Appointments report", "Feedback report"})

    def test_excel_rows_match_filters_and_formulas_are_neutralised(self):
        import io
        from openpyxl import load_workbook
        self.client.force_login(self.atty)
        xl = self.client.get(reverse("staff_report_export", args=["xlsx"]), {"report": "feedback", "rating": "2"})
        rows = [[c.value for c in row] for row in load_workbook(io.BytesIO(xl.content))["Report"].iter_rows()]
        data = [r for r in rows if r[0] in ("INQ-1", "CMP-2")]
        self.assertEqual([r[0] for r in data], ["INQ-1"])
        self.assertTrue(data[0][3].startswith("'="))       # a comment that looks like a formula is plain text
        xl = self.client.get(reverse("staff_report_export", args=["xlsx"]), {"report": "requests"})
        flat = [c.value for row in load_workbook(io.BytesIO(xl.content))["Report"].iter_rows() for c in row]
        self.assertFalse(any(isinstance(v, str) and v.startswith("=") for v in flat))

    def test_export_validation_and_methods(self):
        self.client.force_login(self.staff)
        bad = self.client.get(reverse("staff_report_export", args=["pdf"]), {"report": "requests", "date_from": "2026-12-10", "date_to": "2026-01-01"})
        self.assertEqual(bad.status_code, 302)
        self.assertIn(reverse("staff_reports"), bad["Location"])
        self.assertEqual(self.client.get(reverse("staff_report_export", args=["pdf"]), {"report": "requests", "status": "Nope"}).status_code, 302)
        self.assertEqual(self.client.get(reverse("staff_report_export", args=["csv"])).status_code, 404)
        self.assertEqual(self.client.post(reverse("staff_report_export", args=["pdf"])).status_code, 405)
        self.assertEqual(ActivityLog.objects.filter(action="report").count(), 0)   # failed downloads are not logged as exports

    def test_report_has_no_private_contact_data(self):
        p = get_profile(self.citizen)
        p.phone, p.address = "09171234567", "12 Secret Street"
        p.save()
        self.client.force_login(self.staff)
        html = self.client.get(reverse("staff_reports"), {"report": "requests"}).content.decode()
        self.assertNotIn("09171234567", html)
        self.assertNotIn("Secret Street", html)

    # ----- my profile -----
    def test_save_details_is_logged_and_resets_verification(self):
        self.client.force_login(self.staff)
        r = self.client.post(reverse("staff_profile"), {"section": "details", "full_name": "Ana Maria Santos", "email": "NEW@Example.com", "phone": "0917 123 4567"})
        self.assertRedirects(r, reverse("staff_profile") + "?tab=details")
        self.staff.refresh_from_db()
        prof = get_profile(self.staff)
        self.assertEqual((self.staff.first_name, self.staff.last_name, self.staff.email), ("Ana Maria", "Santos", "new@example.com"))
        self.assertEqual(prof.phone, "09171234567")
        self.assertFalse(prof.phone_verified)
        self.assertFalse(prof.email_verified)
        self.assertTrue(ActivityLog.objects.filter(action="profile", actor=self.staff).exists())

    def test_details_validation(self):
        self.client.force_login(self.staff)
        r = self.client.post(reverse("staff_profile"), {"section": "details", "full_name": "", "email": "nope", "phone": "123"})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Please enter your full name.")
        self.assertContains(r, "Enter a valid mobile number")
        dup = self.client.post(reverse("staff_profile"), {"section": "details", "full_name": "Staff One", "email": self.atty.email, "phone": ""})
        self.assertContains(dup, "Another account already uses this email.")
        self.staff.refresh_from_db()
        self.assertEqual(self.staff.email, "staff1@example.com")
        self.assertEqual(ActivityLog.objects.filter(action="profile").count(), 0)

    def test_staff_cannot_change_role_or_permissions_here(self):
        self.client.force_login(self.staff)
        self.client.post(reverse("staff_profile"), {"section": "details", "full_name": "Staff One", "email": "staff1@example.com",
                                                    "role": "attorney", "is_superuser": "on", "is_staff": "", "username": "hacker", "is_active": ""})
        self.staff.refresh_from_db()
        self.assertEqual(self.staff.username, "staff1")
        self.assertTrue(self.staff.is_staff)
        self.assertFalse(self.staff.is_superuser)
        self.assertEqual(get_profile(self.staff).role, "staff")

    def test_only_own_profile_is_touched(self):
        self.client.force_login(self.staff)
        self.client.post(reverse("staff_profile") + f"?user={self.staff2.pk}", {"section": "details", "full_name": "Changed Name", "email": "c@example.com", "user": self.staff2.pk})
        self.staff2.refresh_from_db()
        self.assertEqual(self.staff2.first_name, "Staff2")

    def test_notification_settings(self):
        self.client.force_login(self.staff)
        self.client.post(reverse("staff_profile"), {"section": "notifications", "notify_weekly": "on"})
        prof = get_profile(self.staff)
        self.assertEqual((prof.notify_messages, prof.notify_reminders, prof.notify_weekly), (False, False, True))
        self.assertTrue(ActivityLog.objects.filter(action="profile", detail__icontains="notification").exists())

    def test_password_change(self):
        self.client.force_login(self.staff)
        url = reverse("staff_profile")
        wrong = self.client.post(url, {"section": "password", "old_password": "nope", "new_password1": "Newpass123", "new_password2": "Newpass123"})
        self.assertContains(wrong, "Your current password is not correct.")
        weak = self.client.post(url, {"section": "password", "old_password": "pass12345", "new_password1": "abcdefgh", "new_password2": "abcdefgh"})
        self.assertContains(weak, "Use at least 8 characters with a number.")
        mismatch = self.client.post(url, {"section": "password", "old_password": "pass12345", "new_password1": "Newpass123", "new_password2": "Other12345"})
        self.assertContains(mismatch, "Passwords do not match.")
        same = self.client.post(url, {"section": "password", "old_password": "pass12345", "new_password1": "pass12345", "new_password2": "pass12345"})
        self.assertContains(same, "have not used")
        self.staff.refresh_from_db()
        self.assertTrue(self.staff.check_password("pass12345"))
        ok = self.client.post(url, {"section": "password", "old_password": "pass12345", "new_password1": "Newpass123", "new_password2": "Newpass123"})
        self.assertRedirects(ok, url + "?tab=password")
        self.staff.refresh_from_db()
        self.assertTrue(self.staff.check_password("Newpass123"))
        self.assertEqual(self.client.get(reverse("staff_dashboard")).status_code, 200)   # still signed in
        entry = ActivityLog.objects.get(action="profile", detail="Changed own password")
        self.assertNotIn("Newpass123", entry.detail + entry.target)

    # ----- the rest still works -----
    def test_citizen_pages_and_older_staff_pages_still_work(self):
        self.client.force_login(self.citizen)
        for name in ("my_requests", "profile", "account_settings", "announcements", "home"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)
        self.client.force_login(self.atty)
        for name in ("staff_dashboard", "staff_requests", "staff_documents", "staff_citizens", "staff_messages", "staff_announcements", "staff_faqs", "staff_activity"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)

    def test_activity_page_shows_the_report_action(self):
        self.client.force_login(self.atty)
        self.client.get(reverse("staff_report_export", args=["pdf"]), {"report": "feedback"})
        r = self.client.get(reverse("staff_activity"), {"action": "report"})
        self.assertContains(r, "Feedback report")


class StaffUiPolishTests(TestCase):
    """Module 8 UI pass: mobile menu, quick date ranges, low ratings, activity filter pattern."""

    @classmethod
    def setUpTestData(cls):
        from .models import Feedback
        cls.staff = make("staff1", "staff", staff=True)
        cls.citizen = make("maria", "citizen")
        req = LegalRequest.objects.create(user=cls.citizen, kind="ask", practice_area="Family Law", title="Q", details="D", reference="INQ-9", status="Closed")
        Feedback.objects.create(request=req, rating=1, comment="Bad")

    def test_every_staff_page_has_the_menu_button(self):
        self.client.force_login(self.staff)
        for name in ("staff_dashboard", "staff_requests", "staff_feedback", "staff_reports", "staff_profile", "staff_activity"):
            r = self.client.get(reverse(name))
            self.assertContains(r, "staff-menu-btn", msg_prefix=name)
            self.assertContains(r, 'id="staff-links"', msg_prefix=name)

    def test_report_quick_ranges_use_the_real_dates(self):
        self.client.force_login(self.staff)
        r = self.client.get(reverse("staff_reports"), {"report": "feedback", "rating": "1"})
        for label in ("This month", "Last 30 days", "This year"):
            self.assertContains(r, label)
        self.assertContains(r, f"date_from={today().replace(day=1).isoformat()}")
        self.assertContains(r, "rating=1")                       # other filters are kept
        self.assertContains(self.client.get(reverse("staff_reports"), {"report": "feedback", "date_from": today().isoformat(), "date_to": today().isoformat()}), "Bad")

    def test_low_rating_is_marked_and_empty_state_offers_a_way_out(self):
        self.client.force_login(self.staff)
        self.assertContains(self.client.get(reverse("staff_feedback")), "sfb-low")
        r = self.client.get(reverse("staff_feedback"), {"q": "zzz"})
        self.assertContains(r, "Clear filters")

    def test_activity_filters_use_the_standard_pattern(self):
        self.client.force_login(self.staff)
        r = self.client.get(reverse("staff_activity"))
        self.assertContains(r, "staff-filters")
        self.assertNotContains(r, "border-color:#000")
        self.assertEqual(self.client.get(reverse("staff_activity"), {"action": "report", "who": "x", "q": "a"}).status_code, 200)


@override_settings(MEDIA_ROOT=TMP_MEDIA)
class LiveConnectionTests(TestCase):
    """Citizen actions reach the office, staff queues are counted live, and citizen pages still work."""

    @classmethod
    def setUpTestData(cls):
        cls.maria = make("maria", "citizen")
        cls.staff = make("staff1", "staff", staff=True)
        cls.staff2 = make("staff2", "staff", staff=True)
        cls.atty = make("atty", "attorney", superuser=True)
        cls.req = LegalRequest.objects.create(user=cls.maria, kind="complain", practice_area="Family Law",
                                              title="Noise complaint", details="d")
        Message.objects.create(request=cls.req, sender=cls.maria, role="citizen", text="hello")

    def alerts(self, user):
        return list(user.notifications.values_list("text", flat=True))

    # ----- who gets told -----
    def test_unassigned_request_alerts_every_active_staff_account_but_no_citizen(self):
        from .models import notify_staff
        self.staff2.is_active = False
        self.staff2.save()
        notify_staff("Something happened", self.req)
        for person in (self.staff, self.atty):
            self.assertEqual(self.alerts(person), ["Something happened"])
        self.assertEqual(self.alerts(self.staff2), [])
        self.assertEqual(self.alerts(self.maria), [])

    def test_assigned_request_alerts_only_the_person_handling_it(self):
        from .models import notify_staff
        self.req.assigned_to = self.staff
        self.req.save()
        notify_staff("Citizen wrote", self.req)
        self.assertEqual(self.alerts(self.staff), ["Citizen wrote"])
        self.assertEqual(self.alerts(self.atty), [])

    def test_same_unread_alert_is_not_repeated(self):
        from .models import notify_staff
        for _ in range(3):
            notify_staff("Maria replied", self.req)
        self.assertEqual(self.staff.notifications.count(), 1)
        self.staff.notifications.update(is_read=True)
        notify_staff("Maria replied", self.req)
        self.assertEqual(self.staff.notifications.count(), 2)

    # ----- citizen actions -> staff alerts -----
    def test_new_question_alerts_staff(self):
        self.client.force_login(self.maria)
        r = self.client.post(reverse("request_new", args=["ask"]), {
            "practice_area": "Family Law", "title": "Can my landlord raise the rent?", "details": "He wants more every month.",
            "agree_privacy": "on", "agree_terms": "on"})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(any("New legal question from Maria" in t and "landlord" in t for t in self.alerts(self.staff)))

    def test_citizen_chat_reply_alerts_staff_and_moves_request_up(self):
        self.client.force_login(self.maria)
        self.client.post(reverse("messages_inbox") + f"?r={self.req.pk}", {"text": "Any update please?"})
        self.assertTrue(Message.objects.filter(request=self.req, role="citizen", text="Any update please?").exists())
        self.assertIn('Maria replied on "Noise complaint"', self.alerts(self.staff))

    def test_citizen_document_alerts_staff_even_when_unassigned(self):
        self.client.force_login(self.maria)
        self.client.post(reverse("request_add_document", args=[self.req.pk]), {"file": SimpleUploadedFile("a.pdf", PDF)})
        self.assertIn(f"{self.req.reference}: the citizen sent a new document", self.alerts(self.staff))

    def test_cancelled_appointment_alerts_staff(self):
        appt = LegalRequest.objects.create(user=self.maria, kind="book", practice_area="Not sure", title="Land title",
                                           details="d", appointment_date=next_open_day(2), appointment_time="10:00 AM",
                                           mode="In person", status="Submitted")
        self.client.force_login(self.maria)
        self.client.post(reverse("cancel_appointment", args=[appt.pk]))
        self.assertIn(f"Maria cancelled appointment {appt.reference}", self.alerts(self.staff))

    def test_contact_form_and_real_person_request_alert_staff(self):
        self.client.post(reverse("contact"), {"name": "Pedro Cruz", "email": "pedro@example.com", "phone": "",
                                              "topic": "General question", "message": "What are your office hours please?"})
        self.assertTrue(any(t.startswith("New contact inquiry from Pedro Cruz") for t in self.alerts(self.staff)))
        from .models import SupportChat
        from .views import hand_to_staff
        hand_to_staff(SupportChat.objects.create(user=self.maria))
        self.assertIn("Maria asked to talk to a real person", self.alerts(self.staff))

    # ----- the staff notifications page -----
    def test_staff_notifications_page_access_and_actions(self):
        from .models import notify
        url = reverse("staff_notifications")
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(self.maria)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.staff)
        notify(self.staff, "Plain alert")
        notify(self.staff, "About a request", self.req)
        r = self.client.get(url)
        self.assertContains(r, "Plain alert")
        self.assertEqual(self.staff.notifications.filter(is_read=False).count(), 2)       # looking does not mark anything read
        a = self.staff.notifications.get(text="Plain alert")
        self.assertEqual(self.client.get(reverse("open_notification", args=[a.pk]))["Location"], url)
        b = self.staff.notifications.get(text="About a request")
        self.assertEqual(self.client.get(reverse("open_notification", args=[b.pk]))["Location"], reverse("staff_request_detail", args=[self.req.pk]))
        self.client.post(url, {"action": "read_all"})
        self.assertEqual(self.staff.notifications.filter(is_read=False).count(), 0)

    def test_notifications_page_only_shows_my_own_alerts(self):
        from .models import notify
        notify(self.staff2, "Private to staff two")
        self.client.force_login(self.staff)
        self.assertNotContains(self.client.get(reverse("staff_notifications")), "Private to staff two")

    # ----- live sidebar numbers match the pages they link to -----
    def test_sidebar_numbers_match_the_queue_pages(self):
        from .models import ContactMessage, notify
        ContactMessage.objects.create(name="A", email="a@example.com", topic="General question", message="hello there")
        notify(self.staff, "Unread alert")
        self.client.force_login(self.staff)
        r = self.client.get(reverse("staff_requests"), {"needs_reply": "1"})
        live = r.context["live"]
        self.assertEqual(live["requests"], len(r.context["page"]))
        self.assertEqual(live["contacts"], len(self.client.get(reverse("staff_contacts")).context["page"]))
        self.assertEqual(live["unread"], 1)
        self.assertEqual(live["total"], sum(v for k, v in live.items() if k != "total"))
        html = r.content.decode()
        self.assertIn('data-live="staff-links"', html)
        self.assertIn(f'data-total="{live["total"]}"', html)
        self.assertIn("slive-n", html)

    def test_sidebar_counts_change_when_staff_answer(self):
        self.client.force_login(self.staff)
        before = self.client.get(reverse("staff_dashboard")).context["live"]["requests"]
        self.assertEqual(before, 1)
        self.client.post(reverse("staff_request_detail", args=[self.req.pk]), {"action": "reply", "text": "Received."})
        self.assertEqual(self.client.get(reverse("staff_dashboard")).context["live"]["requests"], 0)

    def test_citizens_and_public_pages_do_no_staff_counting(self):
        self.client.force_login(self.maria)
        self.assertNotIn("live", self.client.get(reverse("my_requests")).context)
        self.client.logout()
        self.assertNotIn("live", self.client.get(reverse("home")).context)

    # ----- the parts that refresh are on the pages -----
    def test_staff_pages_mark_their_live_parts(self):
        self.client.force_login(self.staff)
        expected = {"staff_requests": "list", "staff_messages": "list", "staff_documents": "list", "staff_contacts": "list",
                    "staff_id_checks": "list", "staff_citizens": "list", "staff_appointment_requests": "list",
                    "staff_notifications": "notes"}
        for name, part in expected.items():
            r = self.client.get(reverse(name))
            self.assertEqual(r.status_code, 200, name)
            self.assertContains(r, f'data-live="{part}"')
            self.assertContains(r, "js/live-refresh.js")
        r = self.client.get(reverse("staff_request_detail", args=[self.req.pk]))
        for part in ("chat", "history", "details"):
            self.assertContains(r, f'data-live="{part}"')

    def test_citizen_pages_still_work_and_refresh(self):
        self.client.force_login(self.maria)
        pages = {"my_requests": [], "appointments": [], "notifications": [], "messages_inbox": [],
                 "request_detail": [self.req.pk], "profile": []}
        for name, args in pages.items():
            self.assertEqual(self.client.get(reverse(name, args=args)).status_code, 200, name)
        self.assertContains(self.client.get(reverse("my_requests")), 'data-live="rq-list"')
        self.assertContains(self.client.get(reverse("request_detail", args=[self.req.pk])), 'data-live="steps"')
        bell = self.client.get(reverse("home")).content.decode()
        for part in ("bell-dot", "bell-list", "bell-links"):
            self.assertIn(f'data-live="{part}"', bell)

    def test_staff_chat_part_is_not_marked_on_the_citizen_chat(self):
        self.client.force_login(self.maria)
        self.assertNotContains(self.client.get(reverse("messages_inbox"), {"r": self.req.pk}), 'data-live="chat"')


class ConnectedFlowTests(TestCase):
    """Citizen action -> saved -> the office is told (and the other way round). Added with the 'connect everything' pass."""

    @classmethod
    def setUpTestData(cls):
        def make(name, staff=False, email_ok=False):
            u = User.objects.create_user(name, f"{name}@example.com", "demo12345", is_staff=staff, first_name=name.title())
            p = u.profile if hasattr(u, "profile") else None
            from .models import get_profile
            p = get_profile(u)
            p.phone, p.phone_verified, p.email_verified = f"0917000{len(name):04d}", True, email_ok
            p.role = "staff" if staff else "citizen"
            p.save()
            return u
        cls.staff, cls.maria = make("staffer", True, True), make("maria", False, True)

    def finished(self, status="Resolved"):
        return LegalRequest.objects.create(user=self.maria, kind="ask", practice_area="Not sure", title="Q", details="d", status=status)

    def test_citizen_rating_is_saved_once_and_staff_are_told(self):
        req = self.finished()
        self.client.force_login(self.maria)
        self.client.post(reverse("request_rate", args=[req.pk]), {"rating": 5, "comment": "Great help"})
        self.client.post(reverse("request_rate", args=[req.pk]), {"rating": 1})   # second try is ignored
        from .models import Feedback
        self.assertEqual(Feedback.objects.get(request=req).rating, 5)
        self.assertTrue(self.staff.notifications.filter(text__contains="rated").exists())
        self.client.force_login(self.staff)
        self.assertContains(self.client.get(reverse("staff_feedback")), "Great help")

    def test_cannot_rate_an_unfinished_request_or_a_bad_score(self):
        open_req = self.finished("Under review")
        self.client.force_login(self.maria)
        self.client.post(reverse("request_rate", args=[open_req.pk]), {"rating": 5})
        done = self.finished()
        self.client.post(reverse("request_rate", args=[done.pk]), {"rating": 9})
        from .models import Feedback
        self.assertEqual(Feedback.objects.count(), 0)

    def test_notification_email_follows_the_settings_switch(self):
        from django.core import mail
        from .models import notify, get_profile
        notify(self.maria, "The office replied")
        self.assertEqual(len(mail.outbox), 1)
        p = get_profile(self.maria); p.notify_messages = False; p.save()
        notify(self.maria, "Another reply")
        self.assertEqual(len(mail.outbox), 1)

    def test_reminder_command_is_sent_once(self):
        from django.core.management import call_command
        day = today() + datetime.timedelta(days=1)
        LegalRequest.objects.create(user=self.maria, kind="book", practice_area="Not sure", title="a", details="d", status="Scheduled",
                                    appointment_date=day, appointment_time="9:00 AM", mode="In person")
        call_command("send_reminders"); call_command("send_reminders")
        self.assertEqual(self.maria.notifications.filter(text__startswith="Reminder").count(), 1)

    def test_booked_slot_cannot_be_blocked_and_closed_reschedule_does_not_crash(self):
        day = next_open_day(3)
        appt = LegalRequest.objects.create(user=self.maria, kind="book", practice_area="Not sure", title="a", details="d", status="Scheduled",
                                           appointment_date=day, appointment_time="9:00 AM", mode="In person")
        self.client.force_login(self.staff)
        self.client.post(reverse("staff_schedule"), {"action": "add_slot", "date": day.isoformat(), "time": "9:00 AM", "reason": "Hearing"})
        self.assertFalse(BlockedSlot.objects.exists())   # the form refuses: move or decline the booking first
        appt.status = "Cancelled"; appt.save()
        self.assertEqual(self.client.get(reverse("staff_appointment_reschedule", args=[appt.pk])).status_code, 302)


FIX_MEDIA = tempfile.mkdtemp()


@override_settings(MEDIA_ROOT=FIX_MEDIA)
class LiveFixTests(TestCase):
    """Cancel button only on pending bookings, reviewed documents shown to the citizen, live/reload regions present."""

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(FIX_MEDIA, ignore_errors=True)

    @classmethod
    def setUpTestData(cls):
        cls.maria = make("maria", "citizen")
        cls.staff = make("staff1", "staff", staff=True)

    def book(self, status, time="10:00 AM"):
        return LegalRequest.objects.create(user=self.maria, kind="book", practice_area="Not sure", title="Land title",
                                           details="Help", appointment_date=next_open_day(2), appointment_time=time,
                                           mode="In person", status=status)

    def test_cancel_button_only_on_pending_booking(self):
        self.client.force_login(self.maria)
        pending, confirmed = self.book("Submitted"), self.book("Scheduled", "11:00 AM")
        self.assertContains(self.client.get(reverse("request_detail", args=[pending.pk])), "Cancel this appointment?")
        self.assertNotContains(self.client.get(reverse("request_detail", args=[confirmed.pk])), "Cancel this appointment?")

    def test_citizen_sees_reviewed_document_in_live_region(self):
        from .models import Attachment
        req = LegalRequest.objects.create(user=self.maria, kind="complain", practice_area="Not sure", title="Complaint",
                                          details="d", against="Landlord")
        doc = Attachment.objects.create(request=req, kind="valid_id", file=SimpleUploadedFile("id.png", b"\x89PNG data"),
                                        uploaded_by=self.maria)
        self.client.force_login(self.maria)
        r = self.client.get(reverse("request_detail", args=[req.pk]))
        self.assertContains(r, 'data-live="docs"')
        self.assertNotContains(r, "Reviewed by the office")
        doc.reviewed = True
        doc.save()
        self.assertContains(self.client.get(reverse("request_detail", args=[req.pk])), "Reviewed by the office")

    def test_announcements_page_reloads_on_change(self):
        self.client.force_login(self.maria)
        self.assertContains(self.client.get(reverse("announcements")), 'data-live="ann" data-live-reload')

    def test_booking_calendar_is_live_and_drops_blocked_slot(self):
        IdVerification.objects.create(user=self.maria, id_type="UMID", front="", back="", status=IdVerification.VERIFIED)
        self.client.force_login(self.maria)
        day = next_open_day(3)
        r = self.client.get(reverse("request_new", args=["book"]))
        self.assertContains(r, 'data-live="bkcal"')
        self.assertIn("10:00 AM", r.context["calendar"]["days"][day.isoformat()]["t"])
        BlockedSlot.objects.create(date=day, time="10:00 AM", reason="Hearing")
        r = self.client.get(reverse("request_new", args=["book"]))
        self.assertNotIn("10:00 AM", r.context["calendar"]["days"][day.isoformat()]["t"])

    def test_pulse_needs_login_and_changes_when_data_changes(self):
        self.assertEqual(self.client.get(reverse("live_pulse")).status_code, 302)
        self.client.force_login(self.maria)
        first = self.client.get(reverse("live_pulse")).json()["v"]
        self.assertEqual(first, self.client.get(reverse("live_pulse")).json()["v"])
        BlockedSlot.objects.create(date=next_open_day(4), time="2:00 PM", reason="Hearing")
        self.assertNotEqual(first, self.client.get(reverse("live_pulse")).json()["v"])

    def test_staff_pages_have_live_regions(self):
        from .models import ContactMessage
        msg = ContactMessage.objects.create(name="Ana", email="ana@example.com", topic="General", message="Hello there office")
        self.client.force_login(self.staff)
        for name, marker in (("staff_schedule", 'data-live="sched" data-live-reload'), ("staff_announcements", 'data-live="list"'),
                             ("staff_faqs", 'data-live="list"'), ("staff_feedback", 'data-live="list"'),
                             ("staff_appointment_history", 'data-live="list"')):
            self.assertContains(self.client.get(reverse(name)), marker)
        self.assertContains(self.client.get(reverse("staff_citizen_detail", args=[self.maria.pk])), 'data-live="info"')
        self.assertContains(self.client.get(reverse("staff_contact_detail", args=[msg.pk])), 'data-live="contact" data-live-reload')
        self.client.force_login(self.maria)
        self.assertContains(self.client.get(reverse("profile")), 'data-live="idstatus"')

    def test_booking_on_closed_day_tells_citizen_to_pick_new_time(self):
        appt = self.book("Submitted")
        self.client.force_login(self.maria)
        self.assertNotContains(self.client.get(reverse("appointments")), "The office is closed this day")
        OfficeClosure.objects.create(date=appt.appointment_date, reason="Away")
        r = self.client.get(reverse("appointments"))
        self.assertContains(r, "The office is closed this day")
        self.assertNotContains(r, "Waiting for confirmation")
