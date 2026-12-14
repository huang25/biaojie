import http.client
import ipaddress
import queue
import re
import socket
import threading
import time
from urllib.parse import quote, urlsplit


MAX_URL_LENGTH = 4096
FETCH_TIMEOUT = 10
_METADATA = frozenset(map(ipaddress.ip_address, ("168.63.129.16", "100.100.100.200", "fd00:ec2::254")))
_DOMAIN_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_DNS_SLOT = threading.BoundedSemaphore(1)


def _domain(host):
    value = host.removesuffix(".").encode("idna").decode("ascii").lower()
    if len(value) > 253 or not all(_DOMAIN_LABEL.fullmatch(label) for label in value.split(".")):
        raise ValueError("Invalid domain")
    return value


def normalize_policy(domains, cidrs):
    normalized_domains = [_domain(domain.strip()) for domain in domains]
    normalized_cidrs = [str(ipaddress.ip_network(cidr.strip(), strict=False)) for cidr in cidrs]
    return list(dict.fromkeys(normalized_domains)), list(dict.fromkeys(normalized_cidrs))


def validate_url(url):
    if not isinstance(url, str) or not 0 < len(url) <= MAX_URL_LENGTH or any(
        char.isspace() or ord(char) < 32 or ord(char) == 127 or char in "\\#" for char in url
    ):
        raise ValueError("Invalid image URL")
    parsed = urlsplit(url)
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname or
            parsed.username is not None or parsed.netloc.endswith(":") or parsed.port == 0):
        raise ValueError("Invalid image URL")
    try:
        host = ipaddress.ip_address(parsed.hostname)
    except ValueError:
        _domain(parsed.hostname)
    else:
        if getattr(host, "scope_id", None) is not None or ("[" in parsed.netloc) != (host.version == 6):
            raise ValueError("Invalid image URL")
    return parsed


def _allowed_address(address, domain_allowed, networks):
    address = getattr(address, "ipv4_mapped", None) or address
    if (address in _METADATA or address.is_loopback or address.is_link_local or address.is_unspecified
            or address.is_multicast or address.is_reserved or getattr(address, "scope_id", None)
            or getattr(address, "sixtofour", None) or getattr(address, "teredo", None)
            or getattr(address, "is_site_local", False)):
        return False
    return (address.is_global and domain_allowed) or any(address in network for network in networks)


def _resolve(host, port):
    return socket.getaddrinfo(host, port, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP)


def _resolve_with_timeout(host, port, timeout):
    # System DNS cannot be cancelled. Bound outstanding lookups even if the resolver stalls.
    if not _DNS_SLOT.acquire(blocking=False):
        raise TimeoutError
    result = queue.Queue(maxsize=1)

    def resolve():
        try:
            result.put(_resolve(host, port))
        except OSError as exc:
            result.put(exc)
        finally:
            _DNS_SLOT.release()

    threading.Thread(target=resolve, daemon=True).start()
    try:
        answers = result.get(timeout=timeout)
    except queue.Empty as exc:
        raise TimeoutError from exc
    if isinstance(answers, OSError):
        raise answers
    return answers


def _destination(host, port, domains, cidrs, timeout=None):
    networks = [ipaddress.ip_network(cidr) for cidr in cidrs]
    domain_allowed = host in domains
    if not domain_allowed and not networks:
        raise ValueError("Image URL destination is not allowed")
    answers = _resolve_with_timeout(host, port, timeout) if timeout is not None else _resolve(host, port)
    if not answers or not all(
        family in (socket.AF_INET, socket.AF_INET6)
        and _allowed_address(ipaddress.ip_address(address[0]), domain_allowed, networks)
        and (family != socket.AF_INET6 or not address[3])
        for family, _, _, _, address in answers
    ):
        raise ValueError("Image URL destination is not allowed")
    return answers[0]


def fetch_image(url, domains, cidrs, limit):
    parsed = validate_url(url)
    try:
        host = str(ipaddress.ip_address(parsed.hostname))
    except ValueError:
        host = _domain(parsed.hostname)
    secure = parsed.scheme == "https"
    port = parsed.port or (443 if secure else 80)
    deadline = time.monotonic() + FETCH_TIMEOUT

    def remaining():
        timeout = deadline - time.monotonic()
        if timeout <= 0:
            raise TimeoutError
        return timeout

    conn = guard = timer = None
    try:
        family, kind, protocol, _, address = _destination(host, port, domains, cidrs, remaining())

        def abort():
            try:
                guard.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

        # Keep the HTTP Host and TLS verification name, but never resolve the host a second time.
        def connect_pinned(_address, _timeout, _source_address):
            nonlocal guard, timer
            sock = socket.socket(family, kind, protocol)
            try:
                sock.settimeout(remaining())
                sock.connect(address)
                # Interrupt blocked TLS, header or body reads at the same absolute deadline.
                guard = sock.dup()
                timer = threading.Timer(remaining(), abort)
                timer.daemon = True
                timer.start()
                return sock
            except BaseException:
                sock.close()
                raise

        connection = http.client.HTTPSConnection if secure else http.client.HTTPConnection
        conn = connection(host, port, timeout=remaining())
        conn._create_connection = connect_pinned
        target = quote(parsed.path or "/", safe="/%:@!$&'()*+,;=")
        if parsed.query:
            target += "?" + quote(parsed.query, safe="/%?:@!$&'()*+,;=[]")
        conn.request("GET", target, headers={"Accept": "image/*", "Accept-Encoding": "identity"})
        sock = conn.sock
        sock.settimeout(remaining())
        with conn.getresponse() as response:
            remaining()
            if response.status != 200:
                raise ValueError("Image URL must return HTTP 200 without redirecting")
            if response.headers.get_content_type().partition("/")[0] != "image":
                raise ValueError("Image URL must return an image")
            if response.getheader("Content-Encoding", "identity").lower() != "identity":
                raise ValueError("Image URL returned unsupported encoding")
            if response.length is not None and response.length > limit:
                raise ValueError("Image exceeds size limit")
            data = bytearray()
            while len(data) <= limit:
                # HTTPConnection may close its socket after reading connection-close headers,
                # while the response still owns the file descriptor.
                remaining()
                chunk = response.read1(min(65536, limit + 1 - len(data)))
                remaining()
                if not chunk:
                    if data and not response.length:
                        return bytes(data)
                    raise ValueError("Image URL returned an empty or incomplete image")
                data.extend(chunk)
            raise ValueError("Image exceeds size limit")
    except (OSError, http.client.HTTPException) as exc:
        raise ValueError("Unable to download image") from exc
    finally:
        if timer is not None:
            timer.cancel()
        if guard is not None:
            guard.close()
        if conn is not None:
            conn.close()
