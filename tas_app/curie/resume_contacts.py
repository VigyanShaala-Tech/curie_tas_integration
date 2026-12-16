"""Format checks for resume contact details and optional links."""

import re
import unicodedata
from urllib.parse import urlsplit

_DOMAIN = re.compile(
    r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:[a-z]{2,63}|xn--[a-z0-9-]{1,59})",
    re.IGNORECASE | re.ASCII,
)
_PHONE = re.compile(r"\+?(?:[0-9]|\([0-9]+\))(?:[0-9 -]|\([0-9]+\))*")
_EMAIL_LOCAL = re.compile(r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]+", re.IGNORECASE | re.ASCII)
_SCHEME = re.compile(r"[a-z][a-z0-9+.-]*:", re.IGNORECASE | re.ASCII)
_AUTHORITY = re.compile(r"https://([^/?#]+)", re.IGNORECASE | re.ASCII)


def _valid_email(value):
    local, separator, domain = value.strip().partition("@")
    return bool(
        separator and _EMAIL_LOCAL.fullmatch(local) and _DOMAIN.fullmatch(domain)
        and not (local.startswith(".") or local.endswith(".") or ".." in local)
    )


def _valid_phone(value):
    phone = value.strip()
    digits = re.sub(r"[^0-9]", "", phone)
    valid_length = (
        bool(re.fullmatch(r"[1-9][0-9]{7,14}", digits)) if phone.startswith("+") else len(digits) == 10
    )
    return bool(_PHONE.fullmatch(phone) and not phone.endswith("-") and valid_length)


def _https_url(value):
    text = value.strip()
    if not text or any(ch.isspace() or unicodedata.category(ch) == "Cc" or ch == "\\" for ch in text):
        return None
    if re.search(r"%(?![0-9a-f]{2})", text, re.IGNORECASE):
        return None
    address = text if _SCHEME.match(text) else f"https://{text}"
    authority = _AUTHORITY.match(address)
    if not authority or "@" in authority.group(1):
        return None
    try:
        url = urlsplit(address)
        host = (url.hostname or "").encode("idna").decode("ascii")
        if _DOMAIN.fullmatch(host) and url.port != 0:
            return url
    except (UnicodeError, ValueError):
        return None
    return None


def _valid_linkedin(value):
    url = _https_url(value)
    return bool(
        url and url.port in (None, 443)
        and (url.hostname == "linkedin.com" or url.hostname.endswith(".linkedin.com"))
        and re.fullmatch(r"/in/[a-zA-Z0-9_%-]+/?", url.path)
    )


def resume_contact_errors(snapshot):
    personal = snapshot["personalInfo"]
    errors = {}
    checks = (
        ("email", _valid_email, "Enter a valid email address, such as name@example.com.", True),
        (
            "phone", _valid_phone,
            "Enter a 10-digit phone number or an international number with a country code, such as +91 98765 43210.",
            True,
        ),
        (
            "linkedin", _valid_linkedin,
            "Enter a LinkedIn profile link, such as https://www.linkedin.com/in/yourname.", False,
        ),
        ("website", _https_url, "Enter a valid HTTPS website link, such as https://github.com/yourname.", False),
    )
    for field, validate, message, required in checks:
        value = personal.get(field)
        if not required and (value is None or isinstance(value, str) and not value.strip()):
            continue
        if not isinstance(value, str) or not validate(value):
            errors[field] = message
    publications = snapshot.get("publications")
    if isinstance(publications, list):
        for i, entry in enumerate(publications):
            link = entry.get("link") if isinstance(entry, dict) else None
            if link is not None and (not isinstance(link, str) or link.strip() and not _https_url(link)):
                errors[f"publications.{i}.link"] = f"Publication {i + 1}: Enter a valid HTTPS publication link."
    return errors
