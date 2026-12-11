from django.core.exceptions import ValidationError


class PasswordRuleValidator:
    """Same rule as the design: at least 8 characters, with a number in it."""

    message = "Use at least 8 characters with a number."

    def validate(self, password, user=None):
        if len(password) < 8 or not any(ch.isdigit() for ch in password):
            raise ValidationError(self.message, code="password_rule")

    def get_help_text(self):
        return self.message


UPLOAD_EXTENSIONS = {"jpg", "jpeg", "png", "webp", "pdf"}
UPLOAD_MAX_BYTES = 5 * 1024 * 1024   # 5 MB
INLINE_TYPES = {"image/jpeg", "image/png", "image/webp", "application/pdf"}   # safe to show in the browser


def validate_upload(file):
    """Only photos and PDFs, up to 5 MB. Used for IDs (and later for documents)."""
    ext = file.name.rsplit(".", 1)[-1].lower() if "." in file.name else ""
    if ext not in UPLOAD_EXTENSIONS:
        raise ValidationError("Please upload a photo (JPG, PNG, WEBP) or a PDF.", code="file_type")
    if file.size > UPLOAD_MAX_BYTES:
        raise ValidationError("That file is too big. The limit is 5 MB.", code="file_size")
