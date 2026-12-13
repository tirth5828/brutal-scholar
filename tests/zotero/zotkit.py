"""Helpers for the Zotero tests (workstream K2). Imported by name: `from zotkit import ...`.

Nothing here opens a socket. Zotero may really be running on the machine that runs the tests,
so every test hands the transport a fake opener; a real request to 127.0.0.1:23119 is never made.
"""
import email.message
import io
import json
import urllib.error

API = "http://127.0.0.1:23119/api/users/0"


class _Answer:
    def __init__(self, url, status, headers, body):
        self.status, self._url, self._body = status, url, body
        self.headers = email.message.Message()
        for k, v in headers.items():
            self.headers[k] = v

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def geturl(self):
        return self._url

    def read(self, n=-1):
        return self._body


class FakeZotero:
    """Stands in for urllib's opener in front of Zotero's local API.

    `routes` maps a URL (exactly as sent) or a URL prefix ending in "*" to (status, headers, body) or an
    exception. Anything else answers 404. Every Request is kept in `requests`.
    """

    def __init__(self, routes=None, down=None):
        self.routes = dict(routes or {})
        self.down = down                    # an exception every request raises (Zotero is not running)
        self.requests = []

    def open(self, request, timeout=None):
        self.requests.append(request)
        if self.down is not None:
            raise self.down
        url = request.full_url
        answer = self.routes.get(url)
        if answer is None:
            answer = next((v for k, v in self.routes.items() if k.endswith("*") and url.startswith(k[:-1])), None)
        if answer is None:
            answer = (404, {"Content-Type": "text/plain"}, b"Not found")
        if callable(answer):
            answer = answer(url)
        if isinstance(answer, Exception):
            raise answer
        status, headers, body = answer
        if isinstance(body, (list, dict)):
            body = json.dumps(body).encode("utf-8")
        if status >= 400:
            msg = email.message.Message()
            for k, v in headers.items():
                msg[k] = v
            raise urllib.error.HTTPError(url, status, "error", msg, io.BytesIO(body))
        return _Answer(url, status, headers, body)

    @property
    def urls(self):
        return [r.full_url for r in self.requests]


def ok(body):
    return (200, {"Content-Type": "application/json"}, body)


def pages(items):
    """A route that serves `items` page by page, as Zotero does, honouring `limit` and `start`."""
    import urllib.parse

    def answer(url):
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
        start, limit = int(q.get("start", 0)), int(q.get("limit", 25))
        return (200, {"Content-Type": "application/json", "Total-Results": str(len(items))},
                items[start:start + limit])
    return answer


def refused():
    return urllib.error.URLError(ConnectionRefusedError(10061, "No connection could be made"))


def item(key, title, *, item_type="journalArticle", doi=None, creators=None, date="2021", children=0, **data):
    """One top-level item as Zotero's local API returns it."""
    d = {"key": key, "version": 1, "itemType": item_type, "title": title,
         "creators": creators if creators is not None else [{"creatorType": "author", "firstName": "Ada",
                                                             "lastName": "Example"}],
         "date": date, "collections": [], "tags": [], **data}
    if doi:
        d["DOI"] = doi
    return {"key": key, "version": 1, "library": {"type": "user", "id": 0},
            "links": {"self": {"href": f"{API}/items/{key}"}},
            "meta": {"numChildren": children, "parsedDate": date}, "data": d}


def pdf_attachment(key, parent, path=None, *, content_type="application/pdf", link_mode="imported_file", **data):
    """A PDF attachment; `path` is the file on this machine Zotero reports, as a file:// link."""
    links = {"self": {"href": f"{API}/items/{key}"}}
    if path is not None:
        links["enclosure"] = {"type": content_type, "href": path.resolve().as_uri() if hasattr(path, "as_uri")
                              else str(path)}
    d = {"key": key, "itemType": "attachment", "linkMode": link_mode, "contentType": content_type,
         "title": "Full Text PDF", **data}
    if parent:
        d["parentItem"] = parent
    return {"key": key, "version": 1, "library": {"type": "user", "id": 0}, "links": links,
            "meta": {"numChildren": 0}, "data": d}
