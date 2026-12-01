from django.utils.http import url_has_allowed_host_and_scheme


def next_or(request, fallback):
    """Where to go after a form: the form's `next` if it's on this site, else fallback.

    Every form posts `next` (the page it came from). url_has_allowed_host_and_scheme
    refuses other sites, so a crafted link can't use our form to send someone to a
    look-alike page (an "open redirect").
    """
    target = request.POST.get("next", "")
    if url_has_allowed_host_and_scheme(
        target, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return target
    return fallback
