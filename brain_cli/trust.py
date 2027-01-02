"""Trust for Account Centre and the hub.

Certificate checking stays on. The system store is used, and the public
ISRG Root X1 certificate is added beside it. The sites' chain already leads
to that root. Nothing here turns verification or hostname checks off.
"""

from __future__ import annotations

import errno
import http.client
import os
import socket
import ssl
import urllib.request
from collections.abc import Mapping

# Self-signed ISRG Root X1, as published by Let's Encrypt.
# SHA-256 fingerprint 96:BC:EC:06:26:49:76:F3:74:60:77:9A:CF:28:C5:A7:CF:E8:A3:C0:AA:E1:1A:8F:FC:EE:05:C0:BD:DF:08:C6
ISRG_ROOT_X1 = """\
-----BEGIN CERTIFICATE-----
MIIFazCCA1OgAwIBAgIRAIIQz7DSQONZRGPgu2OCiwAwDQYJKoZIhvcNAQELBQAw
TzELMAkGA1UEBhMCVVMxKTAnBgNVBAoTIEludGVybmV0IFNlY3VyaXR5IFJlc2Vh
cmNoIEdyb3VwMRUwEwYDVQQDEwxJU1JHIFJvb3QgWDEwHhcNMTUwNjA0MTEwNDM4
WhcNMzUwNjA0MTEwNDM4WjBPMQswCQYDVQQGEwJVUzEpMCcGA1UEChMgSW50ZXJu
ZXQgU2VjdXJpdHkgUmVzZWFyY2ggR3JvdXAxFTATBgNVBAMTDElTUkcgUm9vdCBY
MTCCAiIwDQYJKoZIhvcNAQEBBQADggIPADCCAgoCggIBAK3oJHP0FDfzm54rVygc
h77ct984kIxuPOZXoHj3dcKi/vVqbvYATyjb3miGbESTtrFj/RQSa78f0uoxmyF+
0TM8ukj13Xnfs7j/EvEhmkvBioZxaUpmZmyPfjxwv60pIgbz5MDmgK7iS4+3mX6U
A5/TR5d8mUgjU+g4rk8Kb4Mu0UlXjIB0ttov0DiNewNwIRt18jA8+o+u3dpjq+sW
T8KOEUt+zwvo/7V3LvSye0rgTBIlDHCNAymg4VMk7BPZ7hm/ELNKjD+Jo2FR3qyH
B5T0Y3HsLuJvW5iB4YlcNHlsdu87kGJ55tukmi8mxdAQ4Q7e2RCOFvu396j3x+UC
B5iPNgiV5+I3lg02dZ77DnKxHZu8A/lJBdiB3QW0KtZB6awBdpUKD9jf1b0SHzUv
KBds0pjBqAlkd25HN7rOrFleaJ1/ctaJxQZBKT5ZPt0m9STJEadao0xAH0ahmbWn
OlFuhjuefXKnEgV4We0+UXgVCwOPjdAvBbI+e0ocS3MFEvzG6uBQE3xDk3SzynTn
jh8BCNAw1FtxNrQHusEwMFxIt4I7mKZ9YIqioymCzLq9gwQbooMDQaHWBfEbwrbw
qHyGO0aoSCqI3Haadr8faqU9GY/rOPNk3sgrDQoo//fb4hVC1CLQJ13hef4Y53CI
rU7m2Ys6xt0nUW7/vGT1M0NPAgMBAAGjQjBAMA4GA1UdDwEB/wQEAwIBBjAPBgNV
HRMBAf8EBTADAQH/MB0GA1UdDgQWBBR5tFnme7bl5AFzgAiIyBpY9umbbjANBgkq
hkiG9w0BAQsFAAOCAgEAVR9YqbyyqFDQDLHYGmkgJykIrGF1XIpu+ILlaS/V9lZL
ubhzEFnTIZd+50xx+7LSYK05qAvqFyFWhfFQDlnrzuBZ6brJFe+GnY+EgPbk6ZGQ
3BebYhtF8GaV0nxvwuo77x/Py9auJ/GpsMiu/X1+mvoiBOv/2X/qkSsisRcOj/KK
NFtY2PwByVS5uCbMiogziUwthDyC3+6WVwW6LLv3xLfHTjuCvjHIInNzktHCgKQ5
ORAzI4JMPJ+GslWYHb4phowim57iaztXOoJwTdwJx4nLCgdNbOhdjsnvzqvHu7Ur
TkXWStAmzOVyyghqpZXjFaH3pO3JLF+l+/+sKAIuvtd7u+Nxe5AW0wdeRlN8NwdC
jNPElpzVmbUq4JUagEiuTDkHzsxHpFKVK7q4+63SM1N95R1NbdWhscdCb+ZAJzVc
oyi3B43njTOQ5yOf+1CceWxG1bQVs5ZufpsMljq4Ui0/1lvh+wjChP4kqKOJ2qxq
4RgqsahDYVvTH9w7jXbyLeiNdd8XM2w9U/t7y0Ff/9yi0GE44Za4rF2LN9d11TPA
mRGunUHBcnWEvgJBQl9nJEiU0Zsnvgc/ubhPgXRR4Xq37Z0j4r7g1SgEEzwxA57d
emyPxgcYxn/eR44/KJ4EBs+lVDR3veyJm+kXQ99b21/+jh5Xos1AnX5iItreGCc=
-----END CERTIFICATE-----
"""

REASONS = (
    "Name not found.",
    "Certificate not trusted.",
    "Connection refused or blocked.",
    "Timed out.",
)


def client_context() -> ssl.SSLContext:
    """The default checks, plus the public ISRG Root X1 certificate."""
    context = ssl.create_default_context()
    context.load_verify_locations(cadata=ISRG_ROOT_X1)
    return context


def _chain(exc: BaseException) -> list[BaseException]:
    found: list[BaseException] = []
    pending: list[BaseException] = [exc]
    while pending:
        item = pending.pop()
        if item in found:
            continue
        found.append(item)
        reason = getattr(item, "reason", None)
        if isinstance(reason, BaseException):
            pending.append(reason)
        elif isinstance(reason, str) and reason:
            pending.append(OSError(reason))
        cause = item.__cause__
        if isinstance(cause, BaseException):
            pending.append(cause)
        nested = getattr(item, "exceptions", None)
        if isinstance(nested, tuple):
            pending.extend(part for part in nested if isinstance(part, BaseException))
    return found


def _timed_out(exc: BaseException) -> bool:
    if isinstance(exc, ssl.SSLCertVerificationError):
        return False
    if isinstance(exc, TimeoutError):
        return True
    text = str(exc).lower()
    return "timed out" in text


def _untrusted(exc: BaseException) -> bool:
    if isinstance(exc, ssl.SSLCertVerificationError):
        return True
    if isinstance(exc, ssl.SSLError):
        text = str(exc).lower()
        return "certificate" in text or "hostname" in text or "verify failed" in text
    return False


def _unknown_name(exc: BaseException) -> bool:
    if isinstance(exc, socket.gaierror):
        return True
    known = {
        getattr(socket, "EAI_NONAME", None),
        getattr(socket, "EAI_AGAIN", None),
        getattr(socket, "EAI_FAIL", None),
        getattr(socket, "EAI_NODATA", None),
    }
    known.discard(None)
    if getattr(exc, "errno", None) in known:
        return True
    text = str(exc).lower()
    return (
        "name or service not known" in text
        or "nodename nor servname" in text
        or "temporary failure in name resolution" in text
        or "no address associated" in text
        or "name resolution" in text
    )


def _marked_refused(exc: BaseException) -> bool:
    """An active refusal. A TimeoutError that only timed out is not one.

    Windows sometimes raises TimeoutError for WSAECONNREFUSED (10061) when the
    socket had a deadline. WinError 10060, and any timeout with no refusal
    errno, is a blackhole and stays a timeout.
    """
    if isinstance(exc, ConnectionRefusedError):
        return True
    winerror = getattr(exc, "winerror", None)
    if winerror in (10061, 1225):
        return True
    number = getattr(exc, "errno", None)
    refused = [getattr(errno, "ECONNREFUSED", None), getattr(errno, "WSAECONNREFUSED", None)]
    if number is not None and number in refused:
        return True
    text = str(exc).lower()
    return (
        "actively refused" in text
        or "connection refused" in text
        or "econnrefused" in text
        or "refused the network connection" in text
    )


def connection_refused(exc: BaseException) -> bool:
    """True when some cause is a real refusal, not a silent drop."""
    return any(_marked_refused(item) for item in _chain(exc))


def reach_reason(exc: BaseException) -> str:
    """One of the four plain reasons. The exception text is not returned."""
    items = _chain(exc)
    if connection_refused(exc):
        return REASONS[2]
    if any(_timed_out(item) for item in items):
        return REASONS[3]
    if any(_untrusted(item) for item in items):
        return REASONS[1]
    if any(_unknown_name(item) for item in items):
        return REASONS[0]
    return REASONS[2]


try:
    _GLOBAL_TIMEOUT = socket._GLOBAL_DEFAULT_TIMEOUT  # type: ignore[attr-defined]
except AttributeError:  # pragma: no cover - the stdlib has kept this sentinel
    _GLOBAL_TIMEOUT = object()

# _WSAIOW(IOC_VENDOR, 17). One SYN, then the reset, instead of two seconds of retries.
_SIO_TCP_INITIAL_RTO = 0x98000011
_NO_SYN_RETRANSMISSIONS = 254


def _loopback(address: object) -> bool:
    host = address[0] if isinstance(address, tuple) and address else ""
    text = str(host)
    return text == "::1" or text.startswith("127.")


def _no_syn_retransmit(sock: socket.socket) -> None:
    """Windows reports a closed loopback port only after it resends the SYN.

    That takes about two seconds, so a two-second deadline becomes a timeout
    before the reset arrives. Asking for no retransmissions makes the same
    reset a refusal. A host that never answers is still a timeout.
    """
    if os.name != "nt":
        return
    import ctypes
    from ctypes import wintypes

    class Params(ctypes.Structure):
        _fields_ = [("Rtt", ctypes.c_ushort), ("MaxSynRetransmissions", ctypes.c_ubyte)]

    params = Params(0, _NO_SYN_RETRANSMISSIONS)
    try:
        ws2 = ctypes.WinDLL("ws2_32", use_last_error=True)
        ws2.WSAIoctl.argtypes = [
            ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
            ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
            ctypes.c_void_p, ctypes.c_void_p,
        ]
        ws2.WSAIoctl.restype = ctypes.c_int
        returned = wintypes.DWORD()
        ws2.WSAIoctl(
            sock.fileno(), _SIO_TCP_INITIAL_RTO, ctypes.byref(params), ctypes.sizeof(params),
            None, 0, ctypes.byref(returned), None, None,
        )
    except (OSError, TypeError, ValueError, AttributeError):
        return


def create_connection(
    address: tuple[str, int] | tuple[str, int, int, int],
    timeout: float | None = _GLOBAL_TIMEOUT,
    source_address: tuple[str, int] | None = None,
) -> socket.socket:
    """socket.create_connection, and a prompt refusal on Windows loopback."""
    host, port = address[0], address[1]
    last: OSError | None = None
    for res in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM):
        af, socktype, proto, _canon, sa = res
        sock = socket.socket(af, socktype, proto)
        try:
            if timeout is not _GLOBAL_TIMEOUT and timeout is not None:
                sock.settimeout(timeout)
            if source_address:
                sock.bind(source_address)
            if _loopback(sa):
                _no_syn_retransmit(sock)
            sock.connect(sa)
            return sock
        except OSError as exc:
            last = exc
            try:
                sock.close()
            except OSError:
                pass
    if last is not None:
        raise last
    raise OSError("no address for that host")


class _PromptHTTPConnection(http.client.HTTPConnection):
    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]
        self._create_connection = create_connection


class _PromptHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]
        self._create_connection = create_connection


class _PromptHTTP(urllib.request.HTTPHandler):
    def http_open(self, req: urllib.request.Request) -> http.client.HTTPResponse:
        return self.do_open(_PromptHTTPConnection, req)


class _PromptHTTPS(urllib.request.HTTPSHandler):
    def https_open(self, req: urllib.request.Request) -> http.client.HTTPResponse:
        # The context from client_context() already requires a hostname match.
        # 3.15 has no separate handler flag, and passing one would turn the check off.
        return self.do_open(_PromptHTTPSConnection, req, context=self._context)


def url_opener(*handlers: urllib.request.BaseHandler) -> urllib.request.OpenerDirector:
    """HTTP and HTTPS that refuse a closed loopback port before the deadline."""
    return urllib.request.build_opener(*handlers, _PromptHTTP(), _PromptHTTPS(context=client_context()))


def reach_sentence(where: str, body: Mapping[str, object] | None = None, exc: BaseException | None = None) -> str:
    """The reason first, so a narrow sign-in screen still shows it."""
    reason = ""
    if isinstance(body, Mapping):
        raw = body.get("error")
        if isinstance(raw, str) and raw in REASONS:
            reason = raw
    if not reason and exc is not None:
        reason = reach_reason(exc)
    if reason:
        return f"{reason} Could not reach {where}."
    return f"Could not reach {where}. Check your connection."
