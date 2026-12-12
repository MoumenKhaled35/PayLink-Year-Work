"""Ready-made message templates: (event, channel) -> locale -> (subject, body).
Placeholders come from the event payload: reference, total, reason."""
from broker.events import PAYMENT_COMPLETED, PAYMENT_FAILED, PAYMENT_PENDING
from notifications.domain.models import Channel

DEFAULT_LOCALE = "en"
S, P, E = Channel.SMS, Channel.PUSH, Channel.EMAIL

TEMPLATES = {
    (PAYMENT_COMPLETED, S): {
        "en": ("", "PayLink: payment {reference} completed. Total charged: {total} EGP."),
        "ar": ("", "PayLink: تمت عملية الدفع {reference} بنجاح. الإجمالي المخصوم: {total} جنيه."),
    },
    (PAYMENT_COMPLETED, P): {
        "en": ("Payment completed", "{reference}: {total} EGP paid."),
        "ar": ("تمت عملية الدفع", "{reference}: تم دفع {total} جنيه."),
    },
    (PAYMENT_COMPLETED, E): {
        "en": ("Your PayLink receipt {reference}",
               "Your payment {reference} was completed.\nTotal charged: {total} EGP."),
        "ar": ("إيصال PayLink {reference}",
               "تمت عملية الدفع {reference} بنجاح.\nالإجمالي المخصوم: {total} جنيه."),
    },
    (PAYMENT_FAILED, S): {
        "en": ("", "PayLink: payment {reference} failed ({reason}). {total} EGP was released "
                   "back to your wallet."),
        "ar": ("", "PayLink: فشلت عملية الدفع {reference} ({reason}). تم إرجاع {total} جنيه "
                   "إلى محفظتك."),
    },
    (PAYMENT_FAILED, P): {
        "en": ("Payment failed", "{reference}: {reason}. Funds released."),
        "ar": ("فشلت عملية الدفع", "{reference}: {reason}. تم إرجاع المبلغ."),
    },
    (PAYMENT_FAILED, E): {
        "en": ("Payment {reference} failed",
               "Your payment {reference} failed: {reason}.\n"
               "{total} EGP was released to your wallet."),
        "ar": ("فشلت عملية الدفع {reference}",
               "فشلت عملية الدفع {reference}: {reason}.\nتم إرجاع {total} جنيه إلى محفظتك."),
    },
    (PAYMENT_PENDING, S): {
        "en": ("", "PayLink: your payment {reference} is still processing. Your money is held "
                   "safely; we will tell you the result."),
        "ar": ("", "PayLink: عملية الدفع {reference} لسه قيد المعالجة. أموالك محجوزة بأمان "
                   "وهنبلغك بالنتيجة."),
    },
    (PAYMENT_PENDING, P): {
        "en": ("Payment processing", "{reference} is still processing. Funds are held."),
        "ar": ("قيد المعالجة", "{reference} لسه قيد المعالجة. المبلغ محجوز."),
    },
}


class UnknownTemplate(Exception):
    pass


class _Defaults(dict):
    def __missing__(self, key):
        return ""


def render(event_name: str, channel: Channel, locale: str, payload: dict) -> tuple[str, str]:
    try:
        by_locale = TEMPLATES[(event_name, channel)]
    except KeyError:
        raise UnknownTemplate(f"no template for {event_name}/{channel.value}") from None
    subject, body = by_locale.get(locale) or by_locale[DEFAULT_LOCALE]
    values = _Defaults({**payload, "reason": payload.get("reason") or "unspecified reason"})
    return subject.format_map(values), body.format_map(values)
