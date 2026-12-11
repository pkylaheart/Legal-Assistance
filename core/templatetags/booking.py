from django import template

register = template.Library()


@register.filter
def hour_span(start):
    """'9:00 AM' -> '9:00 AM – 10:00 AM' (each consultation is 1 hour, like the prototype's span())."""
    try:
        clock, ap = start.split(" ")
        hour, minute = clock.split(":")
        hour = int(hour)
    except (ValueError, AttributeError):
        return start or ""
    end_hour = 1 if hour == 12 else hour + 1
    end_ap = ("PM" if ap == "AM" else "AM") if hour == 11 else ap
    return f"{start} – {end_hour}:{minute} {end_ap}"


@register.filter
def mode_label(mode):
    """Stored value -> the prototype's words: Face to face / Online."""
    return "Online" if (mode or "").startswith("Online") else "Face to face"
