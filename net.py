"""HTTP for the posting features: httpx with the Windows certificate store first, certifi as fallback.

(Plain Python certificates failed on at least one user machine - antivirus HTTPS scanning - so the updater
and everything here try the system store before anything else.)
"""
import http.server
import os
import ssl

import httpx


class LocalServer(http.server.ThreadingHTTPServer):
    """The small servers this app runs itself (sign-in callback, phone page).

    On Windows the usual "reuse address" option would let two programs listen on one port without an error,
    so it stays off there: a busy port must fail loudly.
    """
    allow_reuse_address = os.name != "nt"
    daemon_threads = True

_VERIFY = []  # the option that worked last time goes first


def _verify_options():
    if _VERIFY:
        return list(_VERIFY)
    opts = []
    try:
        import truststore
        opts.append(truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT))
    except Exception:
        pass
    opts.append(True)  # httpx default: certifi bundle
    return opts


class ApiError(RuntimeError):
    """An API answered with an error. `.status` = HTTP code, `.code` = the API's own error code/reason."""

    def __init__(self, message, status=0, code="", body=""):
        super().__init__(message)
        self.status, self.code, self.body = status, str(code or ""), body


def request(method, url, *, timeout=90, **kw):
    """One HTTP request. Tries the next certificate option only when the connection itself failed."""
    last = None
    for v in _verify_options():
        try:
            with httpx.Client(verify=v, timeout=timeout, follow_redirects=False) as c:
                r = c.request(method, url, **kw)
            _VERIFY[:] = [v]
            return r
        except httpx.ConnectError as e:  # includes certificate verification failures
            last = e
        except httpx.HTTPError as e:
            raise ApiError(f"การเชื่อมต่อกับ {httpx.URL(url).host} มีปัญหา: {type(e).__name__} {e}") from e
    raise ApiError(f"เชื่อมต่อ {httpx.URL(url).host} ไม่ได้: {last}")


def error_parts(data, raw=""):
    """(code, message) out of the error formats of Google, Meta and TikTok."""
    err = data.get("error") if isinstance(data, dict) else None
    if isinstance(err, dict):
        msg = err.get("error_user_msg") or err.get("message") or ""
        code = err.get("code", "")
        errs = err.get("errors")
        if isinstance(errs, list) and errs and isinstance(errs[0], dict) and errs[0].get("reason"):
            code = errs[0]["reason"]  # Google: the reason says more than the HTTP code
        if err.get("error_subcode"):
            code = f"{code}/{err['error_subcode']}"
        return str(code), str(msg)
    if isinstance(err, str):
        return err, str(data.get("error_description") or "")
    return "", (raw or "")[:400]


def parse(r, what):
    """JSON body of a successful answer; ApiError carrying the server's own explanation otherwise."""
    try:
        data = r.json() if r.content else {}
    except ValueError:
        data = None
    if r.status_code >= 400 or data is None:
        code, msg = error_parts(data, r.text)
        raise ApiError(f"{what} ไม่สำเร็จ (HTTP {r.status_code}{', ' + code if code else ''}): {msg}".strip(),
                       r.status_code, code, r.text)
    return data


def call(method, url, what, **kw):
    return parse(request(method, url, **kw), what)


def read_slice(path, start, length):
    with open(path, "rb") as f:
        f.seek(start)
        return f.read(length)


def file_chunks(path, start=0, chunk=256 * 1024, progress=None):
    """Yield a file from `start` in pieces, reporting the share sent so far via progress(fraction)."""
    total = max(os.path.getsize(path) - start, 1)
    sent = 0
    with open(path, "rb") as f:
        f.seek(start)
        while True:
            data = f.read(chunk)
            if not data:
                break
            sent += len(data)
            yield data
            if progress:
                progress(min(sent / total, 1.0))
