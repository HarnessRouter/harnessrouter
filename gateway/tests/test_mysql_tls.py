"""A MySQL connection uses TLS when its connection string asks for it.

ssl-mode (or ssl_mode, sslmode, ssl, sslaccept) builds aiomysql's TLS context: REQUIRED encrypts and checks nothing,
VERIFY_CA checks the server's certificate against this system's authorities or the operator's MYSQL_SSL_CA, and
VERIFY_IDENTITY checks its name too, the host name the string gives. A server that does not offer TLS to a string
that requires it is refused before the sign-in; PREFERRED signs in without TLS there, as before. Run against the real
driver, with a stub server on loopback that records whether the sign-in arrived inside TLS.
"""
import asyncio
import datetime
import pathlib
import socket
import ssl
import struct
import sys
import threading

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
pytest.importorskip("aiomysql")
import sql_plane  # noqa: E402

KEY = "hf_kp7vq2planted91c4e3b0"
SSL_FLAG = 0x800


# ── each mode's context ─────────────────────────────────────────────────────────────────────

def _ctx(query: str):
    return sql_plane._parse_mysql_dsn(f"mysql://alice:{KEY}@db.example.com:3306/shop{query}")["ssl"]


@pytest.mark.parametrize("query", ["", "?ssl-mode=DISABLED", "?sslmode=disable", "?ssl=false", "?charset=utf8mb4"])
def test_no_tls_is_asked_for_and_none_is_used(query):
    assert _ctx(query) is None


@pytest.mark.parametrize("query", ["?ssl-mode=REQUIRED", "?ssl_mode=required", "?sslmode=require", "?ssl=true",
                                   "?sslaccept=accept_invalid_certs", '?ssl={"rejectUnauthorized":false}',
                                   "?ssl-mode=DISABLED&ssl=true"])
def test_required_encrypts_and_checks_nothing(query):
    ctx = _ctx(query)
    assert isinstance(ctx, ssl.SSLContext)
    assert ctx.verify_mode == ssl.CERT_NONE and ctx.check_hostname is False and ctx.tls_required is True


def test_preferred_encrypts_where_it_can_and_is_not_required():
    ctx = _ctx("?ssl-mode=PREFERRED")
    assert ctx.verify_mode == ssl.CERT_NONE and ctx.check_hostname is False and ctx.tls_required is False


@pytest.mark.parametrize("query", ["?ssl-mode=VERIFY_CA", "?sslmode=verify-ca"])
def test_verify_ca_checks_the_certificate_and_not_the_name(query, monkeypatch):
    monkeypatch.delenv("MYSQL_SSL_CA", raising=False)
    ctx = _ctx(query)
    assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname is False and ctx.tls_required is True


@pytest.mark.parametrize("query", ["?ssl-mode=VERIFY_IDENTITY", "?sslmode=verify-full", "?sslaccept=strict",
                                   '?ssl={"rejectUnauthorized":true}', "?ssl={}"])
def test_verify_identity_checks_the_certificate_and_the_name(query, monkeypatch):
    monkeypatch.delenv("MYSQL_SSL_CA", raising=False)
    ctx = _ctx(query)
    assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname is True and ctx.tls_required is True


@pytest.mark.parametrize("option", ["ssl-mode=SOMETIMES", "ssl=maybe", 'ssl={"ca":"/etc/mysql/ca.pem"}',
                                    "sslaccept=whatever"])
def test_a_tls_value_this_does_not_read_is_refused_not_ignored(option):
    said = sql_plane.option_refused("mysql", f"mysql://alice:{KEY}@db.example.com/shop?{option}")
    assert said.startswith(f"This connection option's value isn't supported: {option.split('=')[0]}.")
    assert KEY not in said and "/etc/mysql" not in said
    with pytest.raises(sql_plane.SqlConnectionRefused):
        _ctx(f"?{option}")


def test_an_unreadable_operator_authority_is_a_sentence(monkeypatch, tmp_path):
    monkeypatch.setenv("MYSQL_SSL_CA", str(tmp_path / "missing.pem"))
    with pytest.raises(sql_plane.SqlError) as e:
        _ctx("?ssl-mode=VERIFY_CA")
    assert "MYSQL_SSL_CA" in str(e.value) and "missing.pem" not in str(e.value)


# ── against a server ────────────────────────────────────────────────────────────────────────

def _certs(tmp: pathlib.Path) -> tuple[str, str, str]:
    """(authority file, server certificate file, server key file): an authority and a certificate it signed for
    the name localhost only."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    now = datetime.datetime.now(datetime.timezone.utc)
    ca_key, key = ec.generate_private_key(ec.SECP256R1()), ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test authority")])
    ca = (x509.CertificateBuilder().subject_name(ca_name).issuer_name(ca_name).public_key(ca_key.public_key())
          .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(minutes=5))
          .not_valid_after(now + datetime.timedelta(days=1))
          .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
          .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True,
                                       content_commitment=False, key_encipherment=False, data_encipherment=False,
                                       key_agreement=False, encipher_only=False, decipher_only=False), critical=True)
          .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
          .sign(ca_key, hashes.SHA256()))
    leaf = (x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")]))
            .issuer_name(ca_name).public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(minutes=5)).not_valid_after(now + datetime.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .sign(ca_key, hashes.SHA256()))
    files = (tmp / "ca.pem", tmp / "server.pem", tmp / "server.key")
    files[0].write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    files[1].write_bytes(leaf.public_bytes(serialization.Encoding.PEM))
    files[2].write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    return tuple(str(f) for f in files)


def _packet(seq: int, payload: bytes) -> bytes:
    return struct.pack("<I", len(payload))[:3] + bytes([seq]) + payload


class _Server:
    """Enough of a MySQL server to greet, offer TLS or not, and record how the sign-in arrived; then it hangs up."""

    def __init__(self, tls: ssl.SSLContext | None):
        self.tls = tls
        self.tls_sign_ins = self.plain_sign_ins = self.tls_failed = 0
        self.plain_flags: list[int] = []
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    @staticmethod
    def _read(c):
        head = b""
        while len(head) < 4:
            d = c.recv(4 - len(head))
            if not d:
                return None
            head += d
        n, body = int.from_bytes(head[:3], "little"), b""
        while len(body) < n:
            d = c.recv(n - len(body))
            if not d:
                return None
            body += d
        return body

    def _serve(self):
        while True:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._one, args=(c,), daemon=True).start()

    def _one(self, c):
        try:
            caps = (0xF7FF | (SSL_FLAG if self.tls else 0)) | (0x8008 << 16)
            hello = (b"\x0a8.0.0\x00" + struct.pack("<I", 7) + b"abcdefgh\x00" + struct.pack("<H", caps & 0xFFFF)
                     + b"\x21\x02\x00" + struct.pack("<H", caps >> 16) + b"\x15" + b"\x00" * 10
                     + b"ijklmnopqrst\x00" + b"mysql_native_password\x00")
            c.sendall(_packet(0, hello))
            body = self._read(c)
            if body is None:
                return
            flags = int.from_bytes(body[:4], "little")
            if len(body) == 32 and flags & SSL_FLAG and self.tls:      # the request to start TLS
                try:
                    c = self.tls.wrap_socket(c, server_side=True)
                except (ssl.SSLError, OSError):
                    self.tls_failed += 1
                    return
                if self._read(c) is not None:
                    self.tls_sign_ins += 1
                return
            self.plain_sign_ins += 1
            self.plain_flags.append(flags)
        except OSError:
            pass
        finally:
            c.close()

    def close(self):
        self.sock.close()


@pytest.fixture
def certs(tmp_path):
    pytest.importorskip("cryptography")
    return _certs(tmp_path)


@pytest.fixture
def server(certs, monkeypatch):
    monkeypatch.setenv("HR_DATABASE_LOCAL", "allow")      # the stub listens on this machine
    made = []

    def make(tls: bool) -> _Server:
        ctx = None
        if tls:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(certs[1], certs[2])
        made.append(_Server(ctx))
        return made[-1]
    yield make
    for s in made:
        s.close()


def _connect(host: str, port: int, query: str) -> str:
    try:
        asyncio.run(sql_plane.run_query("mysql", f"mysql://alice:{KEY}@{host}:{port}/shop{query}", "SELECT 1",
                                        timeout=5.0))
    except sql_plane.SqlError as e:
        return str(e)
    return ""


def _settle(s: _Server) -> None:
    for _ in range(50):
        if s.tls_sign_ins + s.plain_sign_ins + s.tls_failed:
            return
        threading.Event().wait(0.02)


def test_required_signs_in_inside_tls(server):
    s = server(tls=True)
    _connect("127.0.0.1", s.port, "?ssl-mode=REQUIRED")
    _settle(s)
    assert (s.tls_sign_ins, s.plain_sign_ins) == (1, 0)


def test_required_refuses_a_server_without_tls_before_the_sign_in(server):
    s = server(tls=False)
    said = _connect("127.0.0.1", s.port, "?ssl-mode=REQUIRED")
    assert "does not offer an encrypted connection" in said and KEY not in said
    assert (s.tls_sign_ins, s.plain_sign_ins) == (0, 0)


def test_preferred_uses_tls_where_the_server_offers_it(server):
    s = server(tls=True)
    _connect("127.0.0.1", s.port, "?ssl-mode=PREFERRED")
    _settle(s)
    assert (s.tls_sign_ins, s.plain_sign_ins) == (1, 0)


def test_preferred_signs_in_as_before_where_the_server_does_not(server):
    s = server(tls=False)
    _connect("127.0.0.1", s.port, "?ssl-mode=PREFERRED")
    _settle(s)
    assert (s.tls_sign_ins, s.plain_sign_ins) == (0, 1) and not s.plain_flags[0] & SSL_FLAG


def test_a_string_that_asks_for_nothing_signs_in_as_before(server):
    s = server(tls=True)
    _connect("127.0.0.1", s.port, "")
    _settle(s)
    assert (s.tls_sign_ins, s.plain_sign_ins) == (0, 1)


def test_verify_identity_checks_the_name_the_string_gives(server, certs, monkeypatch):
    """The certificate is for localhost. Named as localhost it is accepted; named by its address, which the
    certificate does not list, it is not, though the socket reaches the same server either way."""
    monkeypatch.setenv("MYSQL_SSL_CA", certs[0])
    s = server(tls=True)
    _connect("localhost", s.port, "?ssl-mode=VERIFY_IDENTITY")
    _settle(s)
    assert (s.tls_sign_ins, s.plain_sign_ins) == (1, 0)
    t = server(tls=True)
    said = _connect("127.0.0.1", t.port, "?ssl-mode=VERIFY_IDENTITY")
    _settle(t)
    assert (t.tls_sign_ins, t.plain_sign_ins) == (0, 0)
    assert said.startswith("This database's certificate could not be checked:") and "mismatch" in said


def test_verify_ca_checks_the_authority_and_not_the_name(server, certs, monkeypatch):
    monkeypatch.setenv("MYSQL_SSL_CA", certs[0])
    s = server(tls=True)
    _connect("127.0.0.1", s.port, "?ssl-mode=VERIFY_CA")
    _settle(s)
    assert (s.tls_sign_ins, s.plain_sign_ins) == (1, 0)


def test_verify_ca_without_the_operators_authority_refuses_a_certificate_the_system_does_not_trust(server,
                                                                                                    monkeypatch):
    monkeypatch.delenv("MYSQL_SSL_CA", raising=False)
    s = server(tls=True)
    said = _connect("127.0.0.1", s.port, "?ssl-mode=VERIFY_CA")
    _settle(s)
    assert (s.tls_sign_ins, s.plain_sign_ins) == (0, 0)
    assert said.startswith("This database's certificate could not be checked:")
