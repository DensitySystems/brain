"""Trust for Account Centre and the hub.

Certificate checking stays on. The public root list is loaded, and on
Windows the self-signed roots already in the Windows root store are added
beside it. The intermediate store is not loaded: OpenSSL would treat some
of those certificates as trust anchors and can refuse a chain Windows
itself accepts. The standard library cannot ask Windows to fetch a missing
root during a checked handshake, so the public list covers that case.
Nothing here turns verification or hostname checks off.
"""

from __future__ import annotations

import errno
import http.client
import os
import socket
import ssl
import sys
import urllib.request
from collections.abc import Mapping

from brain_cli.roots import PUBLIC_ROOTS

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


_SERVER_AUTH = "1.3.6.1.5.5.7.3.1"
_NAME_OIDS = {
    bytes.fromhex("550403"): "CN",
    bytes.fromhex("55040a"): "O",
    bytes.fromhex("55040b"): "OU",
}


def _der_read(data: bytes, index: int) -> tuple[int, bytes, int]:
    if index >= len(data):
        raise ValueError("short certificate")
    tag = data[index]
    index += 1
    if index >= len(data):
        raise ValueError("short certificate")
    size = data[index]
    index += 1
    if size & 0x80:
        count = size & 0x7F
        if count == 0 or index + count > len(data):
            raise ValueError("short certificate")
        length = int.from_bytes(data[index:index + count], "big")
        index += count
    else:
        length = size
    if length < 0 or index + length > len(data):
        raise ValueError("short certificate")
    return tag, data[index:index + length], index + length


def _issuer_subject(der: bytes) -> tuple[bytes, bytes]:
    """The issuer and subject name encodings, tags included."""
    _tag, certificate, _end = _der_read(der, 0)
    _tag, body, _end = _der_read(certificate, 0)
    index = 0
    tag, _value, nxt = _der_read(body, index)
    if tag == 0xA0:
        index = nxt
    _tag, _value, index = _der_read(body, index)
    _tag, _value, index = _der_read(body, index)
    start = index
    _tag, _value, index = _der_read(body, index)
    issuer = body[start:index]
    _tag, _value, index = _der_read(body, index)
    start = index
    _tag, _value, index = _der_read(body, index)
    return issuer, body[start:index]


def _self_signed(der: bytes) -> bool:
    issuer, subject = _issuer_subject(der)
    return issuer == subject


def _name_parts(name: bytes) -> list[tuple[str, str]]:
    _tag, body, _end = _der_read(name, 0)
    index = 0
    parts: list[tuple[str, str]] = []
    while index < len(body):
        _tag, rdn, index = _der_read(body, index)
        at = 0
        while at < len(rdn):
            _tag, pair, at = _der_read(rdn, at)
            cursor = 0
            _tag, oid, cursor = _der_read(pair, cursor)
            vtag, value, _cursor = _der_read(pair, cursor)
            label = _NAME_OIDS.get(oid)
            if label is None:
                continue
            if vtag == 0x1E:
                text = value.decode("utf-16-be", "replace")
            else:
                text = value.decode("utf-8", "replace")
            text = " ".join(text.split())
            if text:
                parts.append((label, text))
    return parts


def _clean_issuer(text: str) -> str:
    cleaned = "".join(ch if ch.isprintable() else " " for ch in text)
    shown = " ".join(cleaned.split())
    if not shown or "BEGIN " in shown or len(shown) > 120:
        return ""
    return shown


def issuer_name(der: bytes) -> str:
    """Organization and common name of the certificate that signed this one."""
    try:
        issuer, _subject = _issuer_subject(der)
        parts = _name_parts(issuer)
    except (ValueError, IndexError, UnicodeError):
        return ""
    org = next((value for key, value in parts if key == "O"), "")
    common = next((value for key, value in parts if key == "CN"), "")
    if org and common and org != common:
        text = f"{org}, {common}"
    else:
        text = common or org or (parts[0][1] if parts else "")
    return _clean_issuer(text)


def _der_list(chain: object) -> list[bytes]:
    if not isinstance(chain, (list, tuple)):
        return []
    found: list[bytes] = []
    for item in chain:
        if isinstance(item, (bytes, bytearray)):
            found.append(bytes(item))
            continue
        public = getattr(item, "public_bytes", None)
        if not callable(public):
            continue
        try:
            import _ssl

            found.append(public(_ssl.ENCODING_DER))
        except (OSError, TypeError, ValueError, AttributeError):
            continue
    return found


def _unverified_ders(sock: object) -> list[bytes]:
    """The certificates the peer sent. Empty when this Python cannot show them."""
    for owner in (sock, getattr(sock, "_sslobj", None)):
        getter = getattr(owner, "get_unverified_chain", None)
        if not callable(getter):
            continue
        try:
            return _der_list(getter())
        except (OSError, TypeError, ValueError, AttributeError):
            continue
    return []


def peer_issuer(exc: BaseException | None) -> str:
    """The issuer recorded when a checked handshake was refused. Empty if none."""
    if exc is None:
        return ""
    for item in _chain(exc):
        raw = getattr(item, "issuer", None)
        if isinstance(raw, str):
            cleaned = _clean_issuer(raw)
            if cleaned:
                return cleaned
    return ""


def _remember_issuer(exc: ssl.SSLError, sock: ssl.SSLSocket) -> None:
    ders = _unverified_ders(sock)
    if not ders:
        return
    name = issuer_name(ders[0])
    if name:
        exc.issuer = name  # type: ignore[attr-defined]


def checked_wrap(sock: socket.socket, context: ssl.SSLContext, hostname: str) -> ssl.SSLSocket:
    """Handshake with certificate and hostname checks left on.

    A refusal keeps the issuer the peer showed, so the screen can name it.
    """
    wrapped = context.wrap_socket(sock, server_hostname=hostname, do_handshake_on_connect=False)
    try:
        wrapped.do_handshake()
    except ssl.SSLError as exc:
        _remember_issuer(exc, wrapped)
        try:
            wrapped.close()
        except OSError:
            pass
        raise
    return wrapped


def _windows_root_anchors(context: ssl.SSLContext) -> None:
    """Self-signed roots Windows already trusts. Not the intermediate store."""
    if os.name != "nt":
        return
    enum = getattr(ssl, "enum_certificates", None)
    if not callable(enum):
        return
    try:
        found = enum("ROOT")
    except OSError:
        return
    for cert, encoding, trust in found:
        if encoding != "x509_asn" or not isinstance(cert, (bytes, bytearray)):
            continue
        allowed = trust is True or (
            isinstance(trust, (set, frozenset, tuple, list)) and _SERVER_AUTH in trust
        )
        if not allowed:
            continue
        blob = bytes(cert)
        try:
            if not _self_signed(blob):
                continue
        except ValueError:
            continue
        try:
            context.load_verify_locations(cadata=blob)
        except ssl.SSLError:
            continue


def client_context() -> ssl.SSLContext:
    """Checked TLS. Public roots, plus Windows root-store anchors on Windows.

    ``SSL_CERT_FILE`` is still loaded. The Windows intermediate store is not.
    """
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.verify_mode = ssl.CERT_REQUIRED
    context.check_hostname = True
    for name in ("VERIFY_X509_PARTIAL_CHAIN", "VERIFY_X509_STRICT"):
        flag = getattr(ssl, name, None)
        if flag:
            context.verify_flags |= flag
    context.set_default_verify_paths()
    context.load_verify_locations(cadata=PUBLIC_ROOTS)
    context.load_verify_locations(cadata=ISRG_ROOT_X1)
    _windows_root_anchors(context)
    if hasattr(context, "keylog_filename"):
        keylog = os.environ.get("SSLKEYLOGFILE")
        if keylog and not sys.flags.ignore_environment:
            context.keylog_filename = keylog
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

    def connect(self) -> None:
        # The TCP connect, including a proxy tunnel. The handshake stays checked.
        http.client.HTTPConnection.connect(self)
        hostname = self._tunnel_host or self.host
        context = self._context if self._context is not None else client_context()
        raw = self.sock
        self.sock = None
        if raw is None:
            raise OSError("no connection")
        self.sock = checked_wrap(raw, context, str(hostname))


CheckingHTTPSConnection = _PromptHTTPSConnection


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
    issuer = ""
    if isinstance(body, Mapping):
        raw = body.get("error")
        if isinstance(raw, str) and raw in REASONS:
            reason = raw
        shown = body.get("issuer")
        if isinstance(shown, str):
            issuer = _clean_issuer(shown)
    if not reason and exc is not None:
        reason = reach_reason(exc)
    if not issuer and exc is not None:
        issuer = peer_issuer(exc)
    if reason == REASONS[1] and issuer:
        return f"{reason} Issued by {issuer}. Could not reach {where}."
    if reason:
        return f"{reason} Could not reach {where}."
    return f"Could not reach {where}. Check your connection."


def failure_body(exc: BaseException) -> dict[str, str]:
    """The plain reason, and the issuer when the certificate was refused."""
    body: dict[str, str] = {"error": reach_reason(exc)}
    if body["error"] == REASONS[1]:
        issuer = peer_issuer(exc)
        if issuer:
            body["issuer"] = issuer
    return body
