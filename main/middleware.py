from urllib.parse import unquote

from django.core.exceptions import BadRequest


def refuse_nul_in_query(get_response):
    """Answer "bad request" to an address with a NUL character (%00) after its question mark. Postgres cannot look
    one up, so a page that searches for the value would give a server error."""
    def middleware(request):
        if '\x00' in unquote(request.META.get('QUERY_STRING', '')):
            raise BadRequest('The address has a NUL character (%00) after its question mark.')
        return get_response(request)
    return middleware
