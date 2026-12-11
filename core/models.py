from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone

from .data import AREA_CHOICES, ID_TYPES, TIME_CHOICES


class Profile(models.Model):
    """Extra info for every user (citizen, staff, or the attorney)."""

    ROLE_CHOICES = [
        ("citizen", "Citizen"),
        ("staff", "Staff"),
        ("attorney", "Attorney"),
    ]

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    phone = models.CharField(max_length=20, blank=True)
    # "Town, Province" picked at sign-up (old accounts may still hold a barangay name)
    city = models.CharField(max_length=80, blank=True)
    address = models.CharField(max_length=200, blank=True)
    barangay = models.CharField(max_length=80, blank=True)
    # Settings > Notifications (prototype defaults: on, on, off)
    notify_messages = models.BooleanField(default=True)
    notify_reminders = models.BooleanField(default=True)
    notify_weekly = models.BooleanField(default=False)
    role = models.CharField(max_length=10, choices=ROLE_CHOICES, default="citizen")
    # A citizen must verify their mobile number before they can send requests.
    # This stops fake/troll accounts. Email is optional and can be verified later in Settings.
    phone_verified = models.BooleanField(default=False)
    email_verified = models.BooleanField(default=False)
    # Staff can flag a citizen for Atty. Shine's attention. Only the attorney clears it. The citizen is never told.
    flagged_for_attorney = models.BooleanField(default=False)
    flag_reason = models.CharField(max_length=300, blank=True)
    flagged_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    flagged_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"{self.user.username} ({self.role})"


class IdVerification(models.Model):
    """The one-time ID check a citizen must pass before booking (prototype: idStatus none/pending/verified/rejected).

    No row = "none". Staff approve or reject in the admin (and later on the staff pages).
    The photos are private: they are only opened through the staff-only view, never as public files.
    """

    PENDING = "pending"
    VERIFIED = "verified"
    REJECTED = "rejected"
    STATUS_CHOICES = [(PENDING, "Pending"), (VERIFIED, "Verified"), (REJECTED, "Rejected")]
    HOW_CHOICES = [("scan", "Scanned with phone camera"), ("upload", "Uploaded photos")]

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="id_check")
    id_type = models.CharField(max_length=40, choices=[(t, t) for t in ID_TYPES])
    front = models.FileField(upload_to="id-checks/")
    back = models.FileField(upload_to="id-checks/")
    how = models.CharField(max_length=10, choices=HOW_CHOICES, default="upload")
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=PENDING)
    reject_reason = models.CharField(max_length=200, blank=True)
    submitted_at = models.DateTimeField(default=timezone.now)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="+")

    def __str__(self):
        return f"{self.user.username}: {self.id_type} ({self.status})"


def id_status(user):
    """'none', 'pending', 'verified' or 'rejected' for this user."""
    row = IdVerification.objects.filter(user=user).only("status").first()
    return row.status if row else "none"


class VerificationCode(models.Model):
    """A 6-digit code sent by text or email.

    We never save the real code, only a hashed (scrambled) version, just like passwords.
    """

    VERIFY_PHONE = "verify_phone"
    VERIFY_EMAIL = "verify_email"
    RESET_PASSWORD = "reset_password"
    PURPOSE_CHOICES = [
        (VERIFY_PHONE, "Verify phone"),
        (VERIFY_EMAIL, "Verify email"),
        (RESET_PASSWORD, "Reset password"),
    ]
    CHANNEL_CHOICES = [("sms", "Text message"), ("email", "Email")]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="codes")
    purpose = models.CharField(max_length=20, choices=PURPOSE_CHOICES)
    channel = models.CharField(max_length=10, choices=CHANNEL_CHOICES)
    sent_to = models.CharField(max_length=254)
    code_hash = models.CharField(max_length=128)
    attempts = models.PositiveSmallIntegerField(default=0)
    used = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["user", "purpose", "created_at"], name="core_verifi_user_id_3f1b2a_idx")]

    def __str__(self):
        return f"{self.get_purpose_display()} code for {self.user.username}"


def get_profile(user):
    """Return the user's profile, creating it if it doesn't exist yet."""
    profile, _ = Profile.objects.get_or_create(user=user)
    return profile


class LegalRequest(models.Model):
    """One request from a citizen: a legal question, a complaint, or an appointment."""

    ASK = "ask"
    COMPLAIN = "complain"
    BOOK = "book"
    KIND_CHOICES = [
        (ASK, "Legal question"),
        (COMPLAIN, "Complaint"),
        (BOOK, "Appointment"),
    ]

    STATUS_CHOICES = [
        ("Submitted", "Submitted"),
        ("Under review", "Under review"),
        ("Need more info", "Need more info"),
        ("Scheduled", "Scheduled"),
        ("Answered", "Answered"),
        ("Referred to Atty. Shine", "Referred to Atty. Shine"),
        ("Referred to another office", "Referred to another office"),
        ("Action in progress", "Action in progress"),
        ("Completed", "Completed"),
        ("Resolved", "Resolved"),
        ("Closed", "Closed"),
        ("Declined", "Declined"),
        ("Cancelled", "Cancelled"),
    ]

    # The progress bar shown to citizens for each kind of request
    STEPS = {
        ASK: ["Submitted", "Under review", "Answered", "Closed"],
        COMPLAIN: ["Submitted", "Under review", "Need more info", "Action in progress", "Resolved"],
        BOOK: ["Submitted", "Under review", "Scheduled", "Completed"],
    }

    PREFIX = {ASK: "INQ", COMPLAIN: "CMP", BOOK: "APT"}

    MODE_CHOICES = [("In person", "Face to face"), ("Online (video call)", "Online")]
    OUTCOME_CHOICES = [
        ("Legal advice only", "Legal advice only"),
        ("Demand letter", "Demand letter"),
        ("Mediation / settlement", "Mediation / settlement"),
        ("File a case", "File a case"),
    ]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="legal_requests")
    kind = models.CharField(max_length=10, choices=KIND_CHOICES)
    reference = models.CharField(max_length=20, blank=True)
    practice_area = models.CharField(max_length=60, choices=AREA_CHOICES)
    title = models.CharField(max_length=150)
    details = models.TextField()

    # Complaint fields
    against = models.CharField("Complaint against", max_length=150, blank=True)
    incident_date = models.DateField(null=True, blank=True)
    incident_place = models.CharField(max_length=200, blank=True)
    outcome_wanted = models.CharField(max_length=40, choices=OUTCOME_CHOICES, blank=True)
    valid_id = models.FileField(upload_to="ids/", blank=True)
    evidence = models.FileField(upload_to="evidence/", blank=True)

    # Appointment fields
    mode = models.CharField(max_length=30, choices=MODE_CHOICES, blank=True)
    appointment_date = models.DateField(null=True, blank=True)
    appointment_time = models.CharField(max_length=10, blank=True)

    status = models.CharField(max_length=40, choices=STATUS_CHOICES, default="Submitted")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    first_response_at = models.DateTimeField(null=True, blank=True)
    # The staff member handling this request (set from the staff portal)
    assigned_to = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name="assigned_requests")

    class Meta:
        ordering = ["-updated_at"]
        indexes = [
            models.Index(fields=["user", "kind", "updated_at"], name="core_req_user_kind_idx"),
            models.Index(fields=["status", "updated_at"], name="core_req_status_upd_idx"),
            models.Index(fields=["kind", "appointment_date"], name="core_req_kind_appt_idx"),
            models.Index(fields=["updated_at"], name="core_req_updated_idx"),
        ]
        constraints = [
            # One live appointment per day and time, enforced by the database (two people clicking at once cannot both win)
            models.UniqueConstraint(
                fields=["appointment_date", "appointment_time"],
                condition=models.Q(kind="book") & ~models.Q(status__in=["Declined", "Closed", "Cancelled"]),
                name="one_live_booking_per_slot",
            ),
        ]

    def __str__(self):
        return f"{self.reference} - {self.title}"

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        # Make the reference number after the first save, e.g. CMP-2026-0007
        if not self.reference:
            self.reference = f"{self.PREFIX[self.kind]}-{self.created_at.year}-{self.pk:04d}"
            super().save(update_fields=["reference"])

    # Appointment status in plain words, for the citizen's Appointments page
    ACTIVE_APPOINTMENT = ["Submitted", "Under review", "Need more info", "Scheduled"]

    @property
    def appointment_label(self):
        if self.status in ("Cancelled", "Declined"):
            return "Cancelled"
        if self.status in ("Completed", "Closed", "Resolved"):
            return "Done"
        # A booking whose date has passed but is still active needs staff follow-up.
        # Do not display it as a future confirmation or a normal pending booking.
        if self.appointment_date and self.appointment_date < timezone.localdate() and self.status in self.ACTIVE_APPOINTMENT:
            return "Past"
        if self.status == "Scheduled":
            return "Confirmed"
        return "Pending"

    @property
    def day_closed(self):
        """True when staff closed the office on this booking's day after it was made (the citizen must pick a new time)."""
        return bool(self.appointment_date) and OfficeClosure.objects.filter(date=self.appointment_date).exists()

    @property
    def is_active_appointment(self):
        return self.kind == self.BOOK and self.status in self.ACTIVE_APPOINTMENT

    @property
    def step_number(self):
        steps = self.STEPS.get(self.kind, [])
        return (steps.index(self.status) + 1) if self.status in steps else 1

    @property
    def step_bars(self):
        """True/False for each step, for the small progress bar."""
        steps = self.STEPS.get(self.kind, [])
        return [i < self.step_number for i in range(len(steps))]

    @property
    def badge(self):
        """CSS class for the status badge color."""
        if self.status in ("Need more info", "Declined", "Cancelled"):
            return "badge-red"
        if self.status in ("Completed", "Closed"):
            return "badge-grey"
        if self.status in ("Submitted", "Under review"):
            return "badge-yellow"
        return "badge-green"

    @property
    def is_open(self):
        return self.status not in ("Completed", "Resolved", "Closed", "Declined")

    def progress(self):
        """List of steps with 'done', 'current', or 'todo' for the progress bar."""
        steps = list(self.STEPS[self.kind])
        if self.status not in steps:
            steps.append(self.status)
        current = steps.index(self.status)
        result = []
        for i, label in enumerate(steps):
            if i < current:
                state = "done"
            elif i == current:
                state = "current"
            else:
                state = "todo"
            result.append({"label": label, "state": state})
        return result

    def last_message(self):
        return self.messages.order_by("-created_at").first()

    # Finished in a good way: the citizen may rate the help once (a declined or cancelled request is not rated)
    RATEABLE = ["Answered", "Completed", "Resolved", "Closed"]

    @property
    def has_feedback(self):
        return Feedback.objects.filter(request_id=self.pk).exists()

    @property
    def can_rate(self):
        return self.status in self.RATEABLE and not self.has_feedback


class Message(models.Model):
    """One chat message inside a request."""

    ROLE_CHOICES = [
        ("citizen", "Citizen"),
        ("staff", "Staff"),
        ("attorney", "Attorney"),
        ("system", "System"),
    ]

    request = models.ForeignKey(LegalRequest, on_delete=models.CASCADE, related_name="messages")
    sender = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    role = models.CharField(max_length=10, choices=ROLE_CHOICES)
    text = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]
        indexes = [models.Index(fields=["request", "created_at"], name="core_msg_req_created_idx")]

    def __str__(self):
        return f"{self.role}: {self.text[:40]}"

    @property
    def sender_name(self):
        if self.role == "system":
            return "System"
        if self.role == "attorney":
            return "Atty. Shine"
        if self.role == "staff":
            return "Legal Assistance Team"
        if self.sender:
            return self.sender.get_full_name() or self.sender.username
        return "Citizen"


class Notification(models.Model):
    """Shows up under the bell icon."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications")
    request = models.ForeignKey(LegalRequest, on_delete=models.CASCADE, null=True, blank=True)
    text = models.CharField(max_length=200)
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["user", "is_read"], name="core_notif_user_read_idx"),
            models.Index(fields=["user", "created_at"], name="core_notif_user_new_idx"),
        ]

    def __str__(self):
        return self.text


def notify(user, text, legal_request=None):
    """Add a bell notification, and email it when the person switched that on in Settings."""
    from .emails import email_alert
    item = Notification.objects.create(user=user, text=text, request=legal_request)
    email_alert(user, text, legal_request)
    return item


def notify_staff(text, legal_request=None):
    """Tell the office that a citizen did something.

    Goes to the staff member handling the request; when nobody is assigned (or there is no request) it goes to every
    active staff account. The same unread alert is never repeated, so a busy chat is one line, not twenty.
    """
    from django.contrib.auth import get_user_model
    from .emails import email_alert
    owner = legal_request.assigned_to if legal_request is not None else None
    if owner is not None and owner.is_active and owner.is_staff:
        people = [owner]
    else:
        people = list(get_user_model().objects.filter(is_staff=True, is_active=True))
    text = text[:200]
    for person in people:
        if not Notification.objects.filter(user=person, request=legal_request, text=text, is_read=False).exists():
            Notification.objects.create(user=person, text=text, request=legal_request)
            email_alert(person, text, legal_request)


# ---------- Tables added for tracking, the support chat, and office settings ----------

class StatusHistory(models.Model):
    """Every time a request's status changes. Used for analytics and as an audit trail."""

    request = models.ForeignKey(LegalRequest, on_delete=models.CASCADE, related_name="history")
    old_status = models.CharField(max_length=40, blank=True)
    new_status = models.CharField(max_length=40)
    changed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    note = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]
        verbose_name_plural = "status history"
        indexes = [models.Index(fields=["request", "created_at"], name="core_hist_req_idx")]

    def __str__(self):
        return f"{self.request.reference}: {self.old_status or '-'} → {self.new_status}"


class Attachment(models.Model):
    """Files attached to a request (valid ID, photos, receipts, documents)."""

    KIND_CHOICES = [("valid_id", "Valid ID"), ("evidence", "Evidence"), ("document", "Document")]

    request = models.ForeignKey(LegalRequest, on_delete=models.CASCADE, related_name="attachments")
    kind = models.CharField(max_length=20, choices=KIND_CHOICES, default="document")
    file = models.FileField(upload_to="attachments/%Y/%m/")
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    uploaded_at = models.DateTimeField(auto_now_add=True)
    # Staff check each file once (is it readable, is it the right paper). Used by the staff Documents page.
    reviewed = models.BooleanField(default=False)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    reviewed_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"{self.get_kind_display()} for {self.request.reference}"

    @property
    def filename(self):
        return self.file.name.rsplit("/", 1)[-1] if self.file else ""

    @property
    def size_label(self):
        """'1.2 MB', or '' when the file is missing from the disk."""
        try:
            size = self.file.size
        except (OSError, ValueError):
            return ""
        return f"{size / 1024 / 1024:.1f} MB" if size >= 1024 * 1024 else f"{max(size // 1024, 1)} KB"


class ContactMessage(models.Model):
    """Messages sent from the Contact page."""

    TOPIC_CHOICES = [
        ("General question", "General question"),
        ("Appointment concern", "Appointment concern"),
        ("Feedback", "Feedback"),
    ]

    name = models.CharField(max_length=100)
    email = models.EmailField()
    phone = models.CharField(max_length=20, blank=True)
    topic = models.CharField(max_length=40, choices=TOPIC_CHOICES, default="General question")
    message = models.TextField(max_length=2000)
    is_handled = models.BooleanField(default=False)
    handled_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    handled_at = models.DateTimeField(null=True, blank=True)
    # The answer staff sent back (by email, and as a notification when the sender has an account)
    reply = models.TextField(blank=True, max_length=1500)
    replied_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    replied_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.name}: {self.topic}"


class FAQ(models.Model):
    """Questions and answers used by the support chat. Staff can edit these in the admin."""

    question = models.CharField(max_length=200)
    answer = models.TextField()
    keywords = models.CharField(max_length=200, blank=True, help_text="Words that trigger this answer, separated by commas.")
    CATEGORY_CHOICES = [
        ("general", "General"),
        ("appointments", "Appointments"),
        ("requests", "Requests and complaints"),
        ("account", "Account and ID"),
        ("office", "Office and contact"),
    ]
    CHAT_LIMIT = 12   # the chat widget and the AI helper only use the first 12 active FAQs

    order = models.PositiveSmallIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    category = models.CharField(max_length=20, choices=CATEGORY_CHOICES, default="general")
    is_archived = models.BooleanField(default=False)   # archived = kept for the record, never shown (no hard delete)

    class Meta:
        ordering = ["order", "question"]
        verbose_name = "FAQ"
        verbose_name_plural = "FAQs"

    def __str__(self):
        return self.question

    @classmethod
    def for_chat(cls):
        """The FAQs the chat widget and the AI helper may use (same order and limit everywhere)."""
        return cls.objects.filter(is_active=True, is_archived=False)


class Announcement(models.Model):
    """News on the public Announcements page. Staff write, publish and archive them (no hard delete)."""

    TYPE_CHOICES = [("Notice", "Notice"), ("Event", "Event"), ("Office closed", "Office closed"), ("Reminder", "Reminder")]
    STATUS_CHOICES = [("draft", "Draft"), ("published", "Published"), ("archived", "Archived")]
    # Uploaded media is not served publicly, so the picture is one of the images bundled with the site.
    IMAGE_CHOICES = [("img/ann-1.jpg", "Picture 1"), ("img/ann-2.jpg", "Picture 2"), ("img/ann-3.jpg", "Picture 3")]

    title = models.CharField(max_length=120)
    type = models.CharField(max_length=20, choices=TYPE_CHOICES, default="Notice")
    summary = models.CharField(max_length=240, help_text="One or two short sentences shown on the banner.")
    content = models.TextField(help_text="The full text. A blank line starts a new paragraph.")
    details = models.TextField(blank=True, help_text="One \"Label: value\" per line, for example \"When: Dec 12, 9 AM\".")
    image = models.CharField(max_length=40, choices=IMAGE_CHOICES, default="img/ann-1.jpg")
    published_on = models.DateField(help_text="Date shown on the site. A published announcement goes live on this day.")
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default="draft")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-published_on", "-pk"]
        indexes = [models.Index(fields=["status", "published_on"], name="core_ann_status_date_idx")]

    def __str__(self):
        return self.title

    def paragraphs(self):
        """Blank lines split the text into paragraphs; single line breaks inside a paragraph become spaces."""
        out = []
        for block in self.content.replace("\r\n", "\n").split("\n\n"):
            text = " ".join(block.split())
            if text:
                out.append(text)
        return out

    def detail_pairs(self):
        pairs = []
        for line in self.details.replace("\r\n", "\n").split("\n"):
            if ":" in line:
                k, v = line.split(":", 1)
                if k.strip() and v.strip():
                    pairs.append((k.strip(), v.strip()))
        return pairs

    @property
    def is_scheduled(self):
        return self.status == "published" and self.published_on > timezone.localdate()

    @property
    def is_live(self):
        return self.status == "published" and self.published_on <= timezone.localdate()


class SupportChat(models.Model):
    """One conversation in the floating support chat."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="support_chats")
    handed_to_staff = models.BooleanField(default=False, help_text="True when the person tapped 'Talk to a real person'.")
    assigned_to = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="assigned_chats")
    is_closed = models.BooleanField(default=False)
    # Staff can pass a chat up to Atty. Shine; only she resolves an escalated chat.
    escalated = models.BooleanField(default=False)
    escalated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    escalated_at = models.DateTimeField(null=True, blank=True)
    escalation_reason = models.CharField(max_length=300, blank=True)   # internal: the citizen never sees it
    resolved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    resolved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]
        indexes = [models.Index(fields=["user", "is_closed", "updated_at"], name="core_chat_user_open_idx")]

    def __str__(self):
        who = self.user.username if self.user else "Guest"
        return f"Chat #{self.pk} ({who})"


class SupportMessage(models.Model):
    SENDER_CHOICES = [("user", "Citizen"), ("bot", "AI helper"), ("staff", "Staff"), ("sys", "System")]

    chat = models.ForeignKey(SupportChat, on_delete=models.CASCADE, related_name="messages")
    sender = models.CharField(max_length=10, choices=SENDER_CHOICES)
    staff = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    text = models.TextField(max_length=2000)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]
        indexes = [models.Index(fields=["chat", "created_at"], name="core_supmsg_chat_idx")]

    def __str__(self):
        return f"{self.get_sender_display()}: {self.text[:40]}"


class OfficeClosure(models.Model):
    """Holidays and days Atty. Shine is away. The booking calendar blocks these days."""

    date = models.DateField(unique=True)
    reason = models.CharField(max_length=100)

    class Meta:
        ordering = ["date"]

    def __str__(self):
        return f"{self.date:%b %d, %Y}: {self.reason}"


class BlockedSlot(models.Model):
    """One time slot staff made unavailable on one day (e.g. Atty. Shine is in a hearing). The booking calendar skips it."""

    date = models.DateField()
    time = models.CharField(max_length=10, choices=TIME_CHOICES)
    reason = models.CharField(max_length=100)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["date", "time"]
        constraints = [models.UniqueConstraint(fields=["date", "time"], name="one_block_per_slot")]

    def __str__(self):
        return f"{self.date:%b %d, %Y} {self.time}: {self.reason}"


class Feedback(models.Model):
    """Rating (1 to 5) a citizen gives after their request is finished."""

    request = models.OneToOneField(LegalRequest, on_delete=models.CASCADE, related_name="feedback")
    rating = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(5)])
    comment = models.TextField(max_length=1000, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.rating}/5 for {self.request.reference}"


class LoginAttempt(models.Model):
    """Every login try. Used to block someone after too many wrong passwords."""

    username = models.CharField(max_length=150)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    success = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["username", "created_at"], name="core_logina_usernam_7c2e1d_idx"),
            models.Index(fields=["ip_address", "created_at"], name="core_logina_ip_addr_9a4f3b_idx"),
        ]

    def __str__(self):
        return f"{self.username} ({'ok' if self.success else 'failed'})"


class ActivityLog(models.Model):
    """Who did what, and when, on the staff side (audit trail)."""

    ACTION_CHOICES = [
        ("request_status", "Request status changed"),
        ("request_reply", "Replied to a request"),
        ("request_assign", "Request assigned"),
        ("id_decision", "ID verification decision"),
        ("appointment", "Appointment update"),
        ("closure", "Office closure or schedule"),
        ("document", "Document reviewed or requested"),
        ("file_view", "Private file opened"),
        ("citizen", "Citizen account"),
        ("message", "Support chat"),
        ("announcement", "Announcement"),
        ("faq", "FAQ"),
        ("contact", "Contact inquiry"),
        ("feedback", "Feedback"),
        ("report", "Report exported"),
        ("profile", "Staff profile"),
    ]

    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="activity")
    actor_name = models.CharField(max_length=150, blank=True)   # kept even if the account is later removed
    action = models.CharField(max_length=20, choices=ACTION_CHOICES)
    target = models.CharField(max_length=80, blank=True)
    detail = models.CharField(max_length=300, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["action", "created_at"], name="core_act_action_idx"),
            models.Index(fields=["actor", "created_at"], name="core_act_actor_idx"),
        ]

    def __str__(self):
        return f"{self.actor_name or 'System'}: {self.get_action_display()} {self.target}".strip()
