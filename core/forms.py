import re

from django import forms
from django.contrib.auth.forms import AuthenticationForm, PasswordChangeForm, SetPasswordForm, UserCreationForm
from django.contrib.auth.models import User
from django.core.validators import validate_email

from .data import AREA_CHOICES, ID_TYPES, TIME_CHOICES, TOWN_CHOICES
from .models import FAQ, Announcement, ContactMessage, LegalRequest, Profile
from .schedule import day_state, is_bookable
from .validators import validate_upload
from .textcheck import JUNK_DETAILS_MSG, JUNK_TITLE_MSG, RUDE_MSG, is_gibberish, is_rude


CITY_CHOICES = [("", "Choose your city or town…")] + TOWN_CHOICES
CITY_ERRORS = {"required": "Choose your city or town from the list.", "invalid_choice": "Choose your city or town from the list."}


def normalize_phone(value):
    """Accept 0917 123 4567, 09171234567 or +639171234567 and return 09171234567."""
    digits = re.sub(r"[\s\-()]", "", value or "")
    if digits.startswith("+63"):
        digits = "0" + digits[3:]
    elif digits.startswith("63") and len(digits) == 12:
        digits = "0" + digits[2:]
    if not re.fullmatch(r"09\d{9}", digits):
        raise forms.ValidationError("Enter a valid mobile number, like 09171234567.")
    return digits


def phone_taken(phone, exclude_user=None):
    """True if another account already verified this number (one number = one account)."""
    qs = Profile.objects.filter(phone=phone, phone_verified=True)
    if exclude_user is not None:
        qs = qs.exclude(user=exclude_user)
    return qs.exists()


class RegisterForm(UserCreationForm):
    """Sign up with full name, email, mobile number and city or town. People log in with their email."""

    full_name = forms.CharField(label="Full name", max_length=100)
    email = forms.EmailField(label="Email")
    phone = forms.CharField(label="Mobile number", max_length=20)
    city = forms.ChoiceField(label="City / Municipality", choices=CITY_CHOICES, error_messages=CITY_ERRORS)
    agree_privacy = forms.BooleanField(label="I agree that my information will be used only to handle my requests (Data Privacy Act, RA 10173).")

    error_messages = {**UserCreationForm.error_messages, "password_mismatch": "Passwords do not match."}

    field_order = ["full_name", "email", "phone", "city", "password1", "password2", "agree_privacy"]

    class Meta:
        model = User
        fields = ["email"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["password1"].label = "Password"
        self.fields["password2"].label = "Confirm password"
        for name in ("password1", "password2"):
            self.fields[name].help_text = ""

    def clean_full_name(self):
        name = " ".join(self.cleaned_data["full_name"].split())
        if len(name.split()) < 2:
            raise forms.ValidationError("Enter your first and last name.")
        return name

    def clean_phone(self):
        phone = normalize_phone(self.cleaned_data["phone"])
        if phone_taken(phone):
            raise forms.ValidationError("This number is already used by another account.")
        return phone

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        # Sign-ups that never verified their number do not count (they get replaced)
        if User.objects.filter(email__iexact=email).exclude(is_staff=False, profile__phone_verified=False).exists():
            raise forms.ValidationError("An account with this email already exists.")
        return email

    def save(self, commit=True):
        user = super().save(commit=False)
        first, _, last = self.cleaned_data["full_name"].rpartition(" ")
        user.first_name, user.last_name = first[:150], last[:150]
        user.email = self.cleaned_data["email"]
        user.username = make_username(user.email)
        if commit:
            user.save()
            Profile.objects.update_or_create(
                user=user,
                defaults={"phone": self.cleaned_data["phone"], "city": self.cleaned_data["city"]},
            )
        return user


def make_username(email):
    """People log in with their email, but Django still needs a unique username behind the scenes."""
    base = re.sub(r"[^a-z0-9._-]", "", email.split("@")[0].lower())[:30] or "user"
    name, n = base, 1
    while User.objects.filter(username=name).exists():
        n += 1
        name = f"{base}{n}"
    return name


class EmailLoginForm(AuthenticationForm):
    """Login with email (staff can still use their username)."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["username"].label = "Email"
        self.fields["username"].widget.attrs.update({"autocomplete": "email", "inputmode": "email"})

    def clean_username(self):
        value = (self.cleaned_data.get("username") or "").strip()
        if "@" in value:
            try:
                validate_email(value)
            except forms.ValidationError:
                raise forms.ValidationError("Enter a valid email address.")
        elif not User.objects.filter(username__iexact=value, is_staff=True).exists():
            # only staff may still log in with a plain username
            raise forms.ValidationError("Enter a valid email address.")
        return value


class ProfileForm(forms.Form):
    full_name = forms.CharField(label="Full name", max_length=100, error_messages={"required": "Please enter your full name."})
    email = forms.EmailField()
    phone = forms.CharField(label="Mobile number", max_length=20, disabled=True)  # prototype: read-only, "message the office" to change
    city = forms.ChoiceField(label="City / Municipality", choices=CITY_CHOICES, error_messages=CITY_ERRORS)
    address = forms.CharField(label="House no. and street", max_length=200, required=False,
                              widget=forms.TextInput(attrs={"placeholder": "e.g. 123 Quezon Ave."}))
    barangay = forms.CharField(label="Barangay", max_length=80, required=False,
                               widget=forms.TextInput(attrs={"placeholder": "e.g. Brgy. Ibabang Dupay"}))

    def __init__(self, *args, user=None, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)
        for f in self.fields.values():
            f.widget.attrs["class"] = "pf-in"
        self.fields["phone"].widget.attrs["readonly"] = True

    def clean_phone(self):
        phone = normalize_phone(self.cleaned_data["phone"])
        if phone_taken(phone, exclude_user=self.user):
            raise forms.ValidationError("This number is already used by another account.")
        return phone

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(email__iexact=email).exclude(pk=getattr(self.user, "pk", None)).exists():
            raise forms.ValidationError("Another account already uses this email.")
        return email


class CodeForm(forms.Form):
    code = forms.CharField(
        label="6-digit code", max_length=6, min_length=6,
        error_messages={"required": "Enter all 6 digits.", "min_length": "Enter all 6 digits.", "max_length": "Enter all 6 digits."},
        widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "one-time-code", "pattern": "[0-9]{6}", "class": "code-input", "aria-label": "6-digit code", "maxlength": "6"}),
    )

    def clean_code(self):
        code = self.cleaned_data["code"].strip()
        if not code.isdigit():
            raise forms.ValidationError("Enter all 6 digits.")
        return code


class NewPasswordForm(SetPasswordForm):
    """Step 3 of forgot password: same rules and wording as sign-up."""

    error_messages = {**SetPasswordForm.error_messages, "password_mismatch": "Passwords do not match."}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["new_password1"].label = "New password"
        self.fields["new_password2"].label = "Confirm new password"
        self.fields["new_password1"].help_text = ""


class ForgotPasswordForm(forms.Form):
    VIA_CHOICES = [("sms", "Text message"), ("email", "Email")]
    via = forms.ChoiceField(label="Send the code by", choices=VIA_CHOICES, widget=forms.RadioSelect, initial="sms")
    phone = forms.CharField(label="Mobile number", max_length=20, required=False)
    email = forms.EmailField(label="Email", required=False)

    def clean(self):
        data = super().clean()
        if data.get("via") == "sms":
            data["phone"] = normalize_phone(data.get("phone"))
        elif not data.get("email"):
            self.add_error("email", "Enter your email.")
        return data


class ContactForm(forms.ModelForm):
    class Meta:
        model = ContactMessage
        fields = ["name", "email", "phone", "topic", "message"]
        labels = {
            "name": "Full name",
            "email": "Email",
            "phone": "Phone",
            "topic": "Topic",
            "message": "Message",
        }
        widgets = {
            "name": forms.TextInput(attrs={"autocomplete": "name"}),
            "email": forms.EmailInput(attrs={"autocomplete": "email"}),
            "phone": forms.TextInput(attrs={"autocomplete": "tel", "inputmode": "tel"}),
            "topic": forms.Select(),
            "message": forms.Textarea(attrs={"rows": 7, "maxlength": 2000}),
        }


class ConsentForm(forms.ModelForm):
    """Every request form has these two checkboxes at the end."""

    agree_privacy = forms.BooleanField(
        label="I agree that my information will be used only for this request (Data Privacy Act, RA 10173).",
        error_messages={"required": "Please tick both boxes to send."},
    )
    agree_terms = forms.BooleanField(error_messages={"required": "Please tick both boxes to send."})


class AskForm(ConsentForm):
    class Meta:
        model = LegalRequest
        fields = ["practice_area", "title", "details"]
        labels = {"title": "Your question", "details": "More details"}
        widgets = {
            "title": forms.TextInput(attrs={"placeholder": "Example: Can my employer keep my final pay?"}),
            "details": forms.Textarea(attrs={"rows": 5}),
        }
        error_messages = {
            "title": {"required": "Please write your question."},
            "details": {"required": "Please add some details."},
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["agree_terms"].label = "I understand the answer is general legal information only."

    def clean(self):
        cleaned = super().clean()
        title = (cleaned.get("title") or "").strip()
        details = (cleaned.get("details") or "").strip()
        if (title or details) and is_rude(title + " " + details):
            self.add_error("title" if title and is_rude(title) else "details", RUDE_MSG)
        else:
            if title and is_gibberish(title, 2):
                self.add_error("title", JUNK_TITLE_MSG)
            if details and is_gibberish(details, 4):
                self.add_error("details", JUNK_DETAILS_MSG)
        return cleaned


class ComplaintForm(ConsentForm):
    class Meta:
        model = LegalRequest
        fields = ["practice_area", "against", "incident_date", "incident_place", "details", "valid_id", "evidence"]
        labels = {
            "against": "Who is your complaint against?",
            "incident_date": "When did it happen?",
            "incident_place": "Where did it happen?",
            "details": "What happened?",
            "valid_id": "Valid ID (photo)",
            "evidence": "Evidence (optional)",
        }
        widgets = {
            "against": forms.TextInput(attrs={"placeholder": "Name of person or company"}),
            "incident_date": forms.DateInput(attrs={"type": "date"}),
            "details": forms.Textarea(attrs={"rows": 5}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["agree_terms"].label = "I certify that the information I gave is true and correct."
        for name in ["against", "incident_date", "incident_place"]:   
            self.fields[name].required = True
        self.fields["against"].error_messages["required"] = "Please fill in who it is against."
        self.fields["incident_place"].error_messages["required"] = "Please fill in where it happened."
        self.fields["details"].error_messages["required"] = "Please describe what happened."
        self.fields["valid_id"].required = True          # a real photo or PDF is needed, not just a tick
        self.fields["valid_id"].error_messages["required"] = "Please upload your valid ID."
        for name in ("valid_id", "evidence"):   # only photos and PDFs up to 5 MB, same rule as the ID check
            self.fields[name].validators.append(validate_upload)

    def clean(self):
        cleaned = super().clean()
        details = (cleaned.get("details") or "").strip()
        if details:
            if is_rude(details):
                self.add_error("details", RUDE_MSG)
            elif is_gibberish(details, 4):
                self.add_error("details", JUNK_DETAILS_MSG)
        return cleaned


SLOT_TAKEN_MSG = "Sorry, that time was just taken. Please pick another time."
PICK_DAY_MSG = "Please pick an open day first."
PICK_TIME_MSG = "Please pick a time first."
NO_CONCERN_MSG = "Tell us briefly what your concern is."


class BookingForm(forms.ModelForm):
    """Booking = the prototype's 4 steps: day, time, how to meet, concern. No consent boxes (the prototype has none).

    Messages are the prototype's own. Step of each field (used to reopen the right step on an error):
    appointment_date 0, appointment_time 1, mode 2, details 3.
    """

    appointment_time = forms.ChoiceField(choices=TIME_CHOICES, error_messages={"required": PICK_TIME_MSG, "invalid_choice": PICK_TIME_MSG})

    class Meta:
        model = LegalRequest
        fields = ["appointment_date", "appointment_time", "mode", "details"]

    def __init__(self, *args, moving=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.moving = moving
        self.fields["appointment_date"].required = True
        self.fields["appointment_date"].error_messages.update({"required": PICK_DAY_MSG, "invalid": PICK_DAY_MSG})
        self.fields["mode"].required = True
        self.fields["mode"].error_messages.update({"required": "Please choose how you want to meet.", "invalid_choice": "Please choose how you want to meet."})
        # Moving an appointment keeps its first concern (prototype: no concern check when rescheduling)
        self.fields["details"].required = not moving
        self.fields["details"].error_messages["required"] = NO_CONCERN_MSG

    def clean_details(self):
        text = (self.cleaned_data.get("details") or "").strip()
        if not text and not self.moving:
            raise forms.ValidationError(NO_CONCERN_MSG)
        if len(text) > 2000:
            raise forms.ValidationError("Please keep it under 2,000 characters.")
        return text

    def clean(self):
        cleaned = super().clean()
        day = cleaned.get("appointment_date")
        time = cleaned.get("appointment_time")
        if day and "appointment_date" not in self.errors:
            exclude = self.moving.pk if self.moving else None
            if day_state(day, exclude) not in ("open", "few", "full"):
                self.add_error("appointment_date", PICK_DAY_MSG)
            elif time and not is_bookable(day, time, exclude):
                self.add_error("appointment_time", SLOT_TAKEN_MSG)
        return cleaned


class IdForm(forms.Form):
    """The one-time ID check. Both photos (front and back) are required and go to staff for review."""

    id_type = forms.ChoiceField(
        choices=[("", "Choose your ID")] + [(t, t) for t in ID_TYPES],
        error_messages={"required": "Please choose your ID type.", "invalid_choice": "Please choose your ID type."},
    )
    id_how = forms.ChoiceField(choices=[("scan", "scan"), ("upload", "upload")], required=False)
    id_front = forms.FileField(required=True, validators=[validate_upload],
                               error_messages={"required": "Please add a photo of the front of your ID."})
    id_back = forms.FileField(required=True, validators=[validate_upload],
                              error_messages={"required": "Please add a photo of the back of your ID."})

    def clean_id_how(self):
        return self.cleaned_data.get("id_how") or "upload"


REQUEST_FORMS = {
    LegalRequest.ASK: AskForm,
    LegalRequest.COMPLAIN: ComplaintForm,
    LegalRequest.BOOK: BookingForm,
}


class CitizenFeedbackForm(forms.Form):
    """The citizen's 1 to 5 rating (and an optional comment) after a request is finished."""
    rating = forms.IntegerField(min_value=1, max_value=5,
                                error_messages={"required": "Please choose 1 to 5 stars.", "invalid": "Please choose 1 to 5 stars.",
                                                "min_value": "Please choose 1 to 5 stars.", "max_value": "Please choose 1 to 5 stars."})
    comment = forms.CharField(required=False, max_length=1000, widget=forms.Textarea(attrs={
        "rows": 3, "maxlength": 1000, "placeholder": "Anything you would like to tell us? (optional)"}))

    def clean_comment(self):
        text = (self.cleaned_data.get("comment") or "").strip()
        if text and is_rude(text):
            raise forms.ValidationError(RUDE_MSG)
        return text


class MessageForm(forms.Form):
    text = forms.CharField(label="Message", widget=forms.Textarea(attrs={"rows": 2, "placeholder": "Type your message..."}))


class StatusForm(forms.Form):
    status = forms.ChoiceField(choices=LegalRequest.STATUS_CHOICES)


class AssignForm(forms.Form):
    """Pick which staff member handles a request (empty = unassigned)."""
    staff = forms.ModelChoiceField(queryset=User.objects.none(), required=False, empty_label="Unassigned")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["staff"].queryset = User.objects.filter(is_staff=True, is_active=True).order_by("first_name", "username")
        self.fields["staff"].label_from_instance = lambda u: u.get_full_name() or u.username


class MoreInfoForm(forms.Form):
    text = forms.CharField(label="What do you need?", max_length=1000, widget=forms.Textarea(attrs={
        "rows": 3, "class": "input", "placeholder": "Tell the citizen exactly what to send or explain..."}))


class IdReviewForm(forms.Form):
    """Staff decision on one ID check. A rejection must say why (the citizen reads it)."""
    decision = forms.ChoiceField(choices=[("approve", "Approve"), ("reject", "Reject")])
    reason = forms.CharField(required=False, max_length=200)
    seen_status = forms.CharField(max_length=10)   # the status the staff member saw; stops two people clashing

    def clean(self):
        data = super().clean()
        if data.get("decision") == "reject":
            reason = (data.get("reason") or "").strip()
            if len(reason) < 5:
                self.add_error("reason", "Please tell the citizen why the ID was rejected (at least 5 characters).")
            data["reason"] = reason
        else:
            data["reason"] = ""
        return data


# ---------- Staff: appointments (Module 4) ----------

class AppointmentReasonForm(forms.Form):
    """Declining or cancelling an appointment: the citizen reads the reason, so it is required."""
    reason = forms.CharField(label="Reason for the citizen", min_length=5, max_length=300, widget=forms.Textarea(attrs={
        "rows": 2, "placeholder": "Tell the citizen why (they will see this)."}),
        error_messages={"required": "Please tell the citizen why.", "min_length": "Please write at least 5 characters."})

    def clean_reason(self):
        return self.cleaned_data["reason"].strip()


class AppointmentRescheduleForm(forms.Form):
    date = forms.DateField(widget=forms.DateInput(attrs={"type": "date", "class": "input"}), error_messages={"required": "Please pick a day.", "invalid": "Please pick a valid day."})
    time = forms.ChoiceField(widget=forms.Select(attrs={"class": "input"}), choices=[("", "Choose a time")] + list(TIME_CHOICES), error_messages={"required": "Please pick a time.", "invalid_choice": "Please pick one of the office hours."})
    note = forms.CharField(required=False, max_length=200, label="Note for the citizen (optional)",
                           widget=forms.TextInput(attrs={"class": "input", "placeholder": "e.g. Atty. Shine has a hearing that day"}))

    def __init__(self, *args, appointment=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.appointment = appointment

    def clean(self):
        from .schedule import slot_problem
        data = super().clean()
        if data.get("date") and data.get("time"):
            problem = slot_problem(data["date"], data["time"], exclude_pk=self.appointment.pk if self.appointment else None)
            if problem:
                self.add_error(None, problem)
        return data


class ClosureForm(forms.Form):
    date = forms.DateField(widget=forms.DateInput(attrs={"type": "date", "class": "input"}), error_messages={"required": "Please pick a day.", "invalid": "Please pick a valid day."})
    reason = forms.CharField(max_length=100, min_length=3, label="Reason", widget=forms.TextInput(attrs={"class": "input", "placeholder": "e.g. Atty. Shine out of town"}),
                             error_messages={"required": "Please give a short reason.", "min_length": "Please write at least 3 characters."})

    def clean_date(self):
        from .data import HOLIDAYS
        from .models import OfficeClosure
        from .schedule import today
        day = self.cleaned_data["date"]
        if day <= today():
            raise forms.ValidationError("Pick a day after today.")
        if day.weekday() >= 5:
            raise forms.ValidationError("The office is already closed on weekends.")
        if day in HOLIDAYS:
            raise forms.ValidationError(f"That day is already a holiday ({HOLIDAYS[day]}).")
        if OfficeClosure.objects.filter(date=day).exists():
            raise forms.ValidationError("That day is already marked closed.")
        return day

    def clean_reason(self):
        return self.cleaned_data["reason"].strip()


class BlockedSlotForm(forms.Form):
    date = forms.DateField(widget=forms.DateInput(attrs={"type": "date", "class": "input"}), error_messages={"required": "Please pick a day.", "invalid": "Please pick a valid day."})
    time = forms.ChoiceField(widget=forms.Select(attrs={"class": "input"}), choices=[("", "Choose a time")] + list(TIME_CHOICES), error_messages={"required": "Please pick a time.", "invalid_choice": "Please pick one of the office hours."})
    reason = forms.CharField(max_length=100, min_length=3, label="Reason", widget=forms.TextInput(attrs={"class": "input", "placeholder": "e.g. Court hearing"}),
                             error_messages={"required": "Please give a short reason.", "min_length": "Please write at least 3 characters."})

    def clean_reason(self):
        return self.cleaned_data["reason"].strip()

    def clean(self):
        from .models import BlockedSlot, LegalRequest
        from .schedule import NOT_TAKING_A_SLOT, today, unavailable_reason
        data = super().clean()
        day, time = data.get("date"), data.get("time")
        if day and time:
            if day <= today():
                self.add_error("date", "Pick a day after today.")
            elif unavailable_reason(day):
                self.add_error("date", f"The office is already closed that day ({unavailable_reason(day)}).")
            elif BlockedSlot.objects.filter(date=day, time=time).exists():
                self.add_error("time", "That time is already blocked.")
            elif LegalRequest.objects.filter(kind="book", appointment_date=day, appointment_time=time).exclude(status__in=NOT_TAKING_A_SLOT).exists():
                self.add_error("time", "A citizen already has an appointment then. Move or decline it first.")
        return data


# ---------- Staff: documents and citizens (Module 5) ----------

class DocumentRequestForm(forms.Form):
    """Staff ask a citizen for a missing document. The citizen reads this, so it must say what to send."""
    text = forms.CharField(label="What should the citizen send?", min_length=5, max_length=500, widget=forms.Textarea(attrs={
        "rows": 3, "placeholder": "e.g. A clear photo of the barangay certificate, both sides."}))

    def clean_text(self):
        return " ".join(self.cleaned_data["text"].split())


class FlagForm(forms.Form):
    """Flag a citizen for Atty. Shine. The reason is internal: the citizen never sees it."""
    reason = forms.CharField(label="Why should Atty. Shine look at this citizen?", min_length=5, max_length=300,
                             widget=forms.Textarea(attrs={"rows": 3}))

    def clean_reason(self):
        return " ".join(self.cleaned_data["reason"].split())


FILE_SIGNATURES = {"pdf": (b"%PDF",), "jpg": (b"\xff\xd8\xff",), "jpeg": (b"\xff\xd8\xff",), "png": (b"\x89PNG\r\n\x1a\n",), "webp": (b"RIFF",)}


class CitizenDocumentForm(forms.Form):
    """A citizen sends one more document for their own request (a photo or a PDF, up to 5 MB)."""
    file = forms.FileField(error_messages={"required": "Please choose a photo or PDF to send."}, validators=[validate_upload])

    def clean_file(self):
        f = self.cleaned_data["file"]
        if f.size == 0:
            raise forms.ValidationError("That file is empty. Please choose another one.")
        ext = f.name.rsplit(".", 1)[-1].lower()
        head = f.read(12)
        f.seek(0)
        if not head.startswith(FILE_SIGNATURES[ext]) or (ext == "webp" and head[8:12] != b"WEBP"):
            raise forms.ValidationError("That file does not look like a real photo or PDF. Please choose another one.")
        return f


# ---------- Staff: messages and contact inquiries (Module 6) ----------

class ChatReplyForm(forms.Form):
    """One staff reply in a support chat. The citizen sees it in the chat and under Messages."""
    text = forms.CharField(max_length=1000, widget=forms.Textarea(attrs={"rows": 3, "placeholder": "Write your reply..."}))

    def clean_text(self):
        text = self.cleaned_data["text"].strip()
        if not text:
            raise forms.ValidationError("Please type a message first.")
        return text


class EscalateForm(forms.Form):
    """Passing a chat to Atty. Shine needs a reason she can read. The citizen does not see it."""
    reason = forms.CharField(min_length=5, max_length=300, widget=forms.Textarea(attrs={"rows": 3}))

    def clean_reason(self):
        return " ".join(self.cleaned_data["reason"].split())


class ContactReplyForm(forms.Form):
    text = forms.CharField(label="Your reply", min_length=5, max_length=1500, widget=forms.Textarea(attrs={
        "rows": 6, "placeholder": "Write the answer the citizen will receive by email..."}))

    def clean_text(self):
        return self.cleaned_data["text"].strip()


# ---------- Staff: announcements and FAQ (Module 7) ----------

def _one_line(text):
    return " ".join((text or "").split())


class AnnouncementForm(forms.ModelForm):
    """Staff write an announcement. Everything is shown as plain text on the public page (never as HTML)."""
    MAX_DETAILS = 8
    MAX_PARAGRAPHS = 12

    class Meta:
        model = Announcement
        fields = ["title", "type", "summary", "content", "details", "image", "published_on"]
        labels = {"summary": "Short summary", "content": "Full text", "details": "Details (optional)",
                  "image": "Banner picture", "published_on": "Date"}
        widgets = {
            "title": forms.TextInput(attrs={"class": "input", "maxlength": 120, "placeholder": "e.g. Free legal clinic in Brgy. Ibabang Dupay"}),
            "type": forms.Select(attrs={"class": "input"}),
            "summary": forms.Textarea(attrs={"class": "input", "rows": 2, "maxlength": 240}),
            "content": forms.Textarea(attrs={"class": "input", "rows": 9, "maxlength": 4000}),
            "details": forms.Textarea(attrs={"class": "input", "rows": 4, "placeholder": "When: Dec 12, 2026 · 9:00 AM\nWhere: Barangay hall\nCost: Free"}),
            "image": forms.RadioSelect,
            "published_on": forms.DateInput(attrs={"type": "date", "class": "input"}, format="%Y-%m-%d"),
        }
        error_messages = {
            "title": {"required": "Please write a title."},
            "summary": {"required": "Please write a short summary."},
            "content": {"required": "Please write the full text."},
            "published_on": {"required": "Please pick a date.", "invalid": "Please pick a valid date."},
            "image": {"required": "Please pick a picture.", "invalid_choice": "Please pick one of the pictures."},
            "type": {"invalid_choice": "Please pick one of the types."},
        }

    def clean_title(self):
        text = _one_line(self.cleaned_data["title"])
        if len(text) < 5:
            raise forms.ValidationError("Please write a title of at least 5 characters.")
        return text

    def clean_summary(self):
        text = _one_line(self.cleaned_data["summary"])
        if len(text) < 10:
            raise forms.ValidationError("Please write a summary of at least 10 characters.")
        if len(text) > 240:
            raise forms.ValidationError("Keep the summary to 240 characters or fewer.")
        return text

    def clean_content(self):
        text = self.cleaned_data["content"].replace("\r\n", "\n").replace("\r", "\n").strip()
        if len(text) < 20:
            raise forms.ValidationError("Please write at least 20 characters of full text.")
        if len(text) > 4000:
            raise forms.ValidationError("Keep the full text to 4,000 characters or fewer.")
        blocks = [b for b in re.split(r"\n\s*\n", text) if b.strip()]
        if len(blocks) > self.MAX_PARAGRAPHS:
            raise forms.ValidationError(f"Use at most {self.MAX_PARAGRAPHS} paragraphs.")
        return "\n\n".join(b.strip() for b in blocks)

    def clean_details(self):
        lines = [line.strip() for line in (self.cleaned_data.get("details") or "").replace("\r", "\n").split("\n") if line.strip()]
        if len(lines) > self.MAX_DETAILS:
            raise forms.ValidationError(f"Use at most {self.MAX_DETAILS} detail lines.")
        out = []
        for n, line in enumerate(lines, 1):
            label, sep, value = line.partition(":")
            label, value = _one_line(label), _one_line(value)
            if not sep or not label or not value:
                raise forms.ValidationError(f'Line {n} must look like "Label: value", for example "When: Dec 12, 9 AM".')
            if len(label) > 30:
                raise forms.ValidationError(f"Line {n}: keep the label to 30 characters or fewer.")
            if len(value) > 150:
                raise forms.ValidationError(f"Line {n}: keep the value to 150 characters or fewer.")
            out.append(f"{label}: {value}")
        return "\n".join(out)

    def clean_published_on(self):
        import datetime
        from django.utils import timezone
        day = self.cleaned_data["published_on"]
        now = timezone.localdate()
        if day < datetime.date(2020, 1, 1) or day > now + datetime.timedelta(days=365):
            raise forms.ValidationError("Pick a date between 2020 and one year from today.")
        return day


class FAQForm(forms.ModelForm):
    """One question for the support chat. Keywords are matched inside what the citizen types, so very short ones are refused."""
    MAX_KEYWORDS = 10
    MIN_KEYWORD = 3

    class Meta:
        model = FAQ
        fields = ["question", "answer", "category", "keywords", "order", "is_active"]
        labels = {"is_active": "Show in the chat", "order": "Order (lower comes first)"}
        help_texts = {"keywords": "Words that trigger this answer, separated by commas. At least 3 letters each, up to 10."}
        widgets = {
            "question": forms.TextInput(attrs={"class": "input", "maxlength": 200, "placeholder": "e.g. How do I book a consultation?"}),
            "answer": forms.Textarea(attrs={"class": "input", "rows": 5, "maxlength": 1000}),
            "category": forms.Select(attrs={"class": "input"}),
            "keywords": forms.TextInput(attrs={"class": "input", "placeholder": "book, appointment, schedule"}),
            "order": forms.NumberInput(attrs={"class": "input", "min": 0, "max": 999}),
        }
        error_messages = {
            "question": {"required": "Please write the question."},
            "answer": {"required": "Please write the answer."},
            "order": {"invalid": "Please enter a whole number."},
            "category": {"invalid_choice": "Please pick one of the categories."},
        }

    def clean_question(self):
        text = _one_line(self.cleaned_data["question"])
        if len(text) < 5:
            raise forms.ValidationError("Please write a question of at least 5 characters.")
        same = FAQ.objects.filter(question__iexact=text)   # archived ones count too, so restoring never makes a duplicate
        if self.instance.pk:
            same = same.exclude(pk=self.instance.pk)
        if same.exists():
            raise forms.ValidationError("This question already exists (it may be hidden or archived).")
        return text

    def clean_answer(self):
        text = self.cleaned_data["answer"].replace("\r\n", "\n").strip()
        if len(text) < 10:
            raise forms.ValidationError("Please write an answer of at least 10 characters.")
        if len(text) > 1000:
            raise forms.ValidationError("Keep the answer to 1,000 characters or fewer.")
        return text

    def clean_keywords(self):
        words = []
        for raw in (self.cleaned_data.get("keywords") or "").split(","):
            word = _one_line(raw).lower()
            if not word:
                continue
            if len(word) < self.MIN_KEYWORD:
                raise forms.ValidationError(f'"{word}" is too short. Keywords need at least {self.MIN_KEYWORD} letters, '
                                            "because a short one would match almost every chat message.")
            if len(word) > 40:
                raise forms.ValidationError(f'Keep each keyword to 40 characters or fewer ("{word[:20]}…").')
            if word not in words:
                words.append(word)
        if len(words) > self.MAX_KEYWORDS:
            raise forms.ValidationError(f"Use at most {self.MAX_KEYWORDS} keywords.")
        text = ",".join(words)
        if len(text) > 200:
            raise forms.ValidationError("The keywords are too long all together. Remove a few.")
        return text

    def clean_order(self):
        value = self.cleaned_data["order"]
        if value is None or value > 999:
            raise forms.ValidationError("Use a number from 0 to 999.")
        return value



# ---------- Staff: feedback, reports, profile (Module 8) ----------

class _DatesForm(forms.Form):
    """Two optional dates. The 'from' day may not come after the 'to' day."""
    date_from = forms.DateField(required=False, label="From", widget=forms.DateInput(attrs={"type": "date", "class": "input"}),
                                error_messages={"invalid": "Pick a valid start date."})
    date_to = forms.DateField(required=False, label="To", widget=forms.DateInput(attrs={"type": "date", "class": "input"}),
                              error_messages={"invalid": "Pick a valid end date."})

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for f in self.fields.values():
            f.widget.attrs.setdefault("class", "input")

    def clean(self):
        data = super().clean()
        if data.get("date_from") and data.get("date_to") and data["date_from"] > data["date_to"]:
            self.add_error("date_to", "The end date must be on or after the start date.")
        return data


RATING_CHOICES = [("", "Any rating")] + [(str(n), f"{n} of 5") for n in (5, 4, 3, 2, 1)]


class FeedbackFilterForm(_DatesForm):
    q = forms.CharField(required=False, max_length=100, label="Search",
                        widget=forms.TextInput(attrs={"class": "input", "placeholder": "Name or reference", "maxlength": 100}))
    rating = forms.ChoiceField(required=False, choices=RATING_CHOICES + [("low", "Low (1 or 2)")], label="Rating")


class ReportFilterForm(_DatesForm):
    """Filters for one report. Fields that do not apply to the chosen report are simply ignored."""
    status = forms.ChoiceField(required=False, choices=[("", "Any status")] + list(LegalRequest.STATUS_CHOICES), label="Status")
    kind = forms.ChoiceField(required=False, choices=[("", "Any type")] + list(LegalRequest.KIND_CHOICES), label="Type")
    area = forms.ChoiceField(required=False, choices=[("", "Any practice area")] + list(AREA_CHOICES), label="Practice area")
    rating = forms.ChoiceField(required=False, choices=RATING_CHOICES, label="Rating")


class StaffProfileForm(forms.Form):
    """A staff member's own details. The role and the username cannot be changed here."""
    full_name = forms.CharField(label="Full name", max_length=100, error_messages={"required": "Please enter your full name."})
    email = forms.EmailField(label="Email")
    phone = forms.CharField(label="Mobile number", max_length=20, required=False)

    def __init__(self, *args, user=None, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)
        for f in self.fields.values():
            f.widget.attrs["class"] = "input"

    def clean_full_name(self):
        name = " ".join(self.cleaned_data["full_name"].split())
        if len(name) < 2:
            raise forms.ValidationError("Please enter your full name.")
        return name

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(email__iexact=email).exclude(pk=getattr(self.user, "pk", None)).exists():
            raise forms.ValidationError("Another account already uses this email.")
        return email

    def clean_phone(self):
        value = self.cleaned_data["phone"].strip()
        if not value:
            return ""
        phone = normalize_phone(value)
        if phone_taken(phone, exclude_user=self.user):
            raise forms.ValidationError("This number is already used by another account.")
        return phone


class StaffNotifyForm(forms.Form):
    notify_messages = forms.BooleanField(required=False, label="Email me when a citizen sends a message")
    notify_reminders = forms.BooleanField(required=False, label="Remind me about appointments for the day")
    notify_weekly = forms.BooleanField(required=False, label="Email me a weekly summary of requests")


class StaffPasswordForm(PasswordChangeForm):
    """Needs the current password. Same password rules as sign-up (the project validators)."""

    error_messages = {**PasswordChangeForm.error_messages, "password_mismatch": "Passwords do not match.",
                      "password_incorrect": "Your current password is not correct."}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["old_password"].label = "Current password"
        self.fields["new_password1"].label = "New password"
        self.fields["new_password2"].label = "Confirm new password"
        self.fields["new_password1"].help_text = "At least 8 characters, with a number."
        self.fields["new_password2"].help_text = ""
        for f in self.fields.values():
            f.widget.attrs["class"] = "input"
            f.widget.attrs.pop("autofocus", None)   # no heavy focus ring on page load

    def clean_new_password1(self):
        pw = self.cleaned_data["new_password1"]
        if self.user.check_password(pw):
            raise forms.ValidationError("Choose a password you have not used on this account.")
        return pw
