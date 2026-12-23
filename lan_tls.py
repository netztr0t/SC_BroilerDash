"""HTTPS for the tablet access: an own certificate authority on this PC and a certificate for its LAN address.

Android only installs the dashboard as an app and only keeps the display awake on https pages. No public
authority signs certificates for a home network address, so the bridge makes its own: the CA certificate is
installed on the tablet once, the server certificate is renewed here whenever the address changes.

The CA is limited (name constraints) to private network addresses, so it is of no use for real web sites.
Its key stays in this folder on this PC (%LOCALAPPDATA%, which is not synced) and is never served.
"""

from __future__ import annotations

import datetime
import ipaddress
import os
import ssl
from pathlib import Path

DIR = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local/share") / "SC-Telemetrie" / "tls"
CA_NAME = "SC Telemetrie (eigener PC)"
NETS = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "100.64.0.0/10", "127.0.0.0/8")


def _write(path: Path, data: bytes) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


def server_context(ip: str, folder: Path | None = None) -> tuple[ssl.SSLContext, bytes, str]:
    """The TLS context for this address, the CA certificate (DER) for the tablet, and its SHA-256 fingerprint."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    folder = folder or DIR
    folder.mkdir(parents=True, exist_ok=True)
    ca_crt, ca_key, srv = folder / "ca.crt", folder / "ca.key", folder / "server.pem"
    now = datetime.datetime.now(datetime.timezone.utc)
    day = datetime.timedelta(days=1)

    def pem(key) -> bytes:
        return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())

    def name(text: str):
        return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, text)])

    try:
        ca = x509.load_pem_x509_certificate(ca_crt.read_bytes())
        key = serialization.load_pem_private_key(ca_key.read_bytes(), None)
        fresh = ca.not_valid_after_utc - now < 30 * day or ca.public_key() != key.public_key()
    except (OSError, ValueError):
        fresh = True
    if fresh:
        key = ec.generate_private_key(ec.SECP256R1())
        permitted = [x509.IPAddress(ipaddress.ip_network(n)) for n in NETS] + [x509.DNSName("sc-telemetrie.invalid")]
        ca = (x509.CertificateBuilder().subject_name(name(CA_NAME)).issuer_name(name(CA_NAME)).public_key(key.public_key())
              .serial_number(x509.random_serial_number()).not_valid_before(now - day).not_valid_after(now + 3650 * day)
              .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
              .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), critical=True)
              .add_extension(x509.NameConstraints(permitted, None), critical=True)
              .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
              .sign(key, hashes.SHA256()))
        _write(ca_key, pem(key))
        _write(ca_crt, ca.public_bytes(serialization.Encoding.PEM))

    addr = ipaddress.ip_address(ip)
    try:
        cert = x509.load_pem_x509_certificate(srv.read_bytes())
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value.get_values_for_type(x509.IPAddress)
        cert.verify_directly_issued_by(ca)
        renew = fresh or addr not in san or cert.not_valid_after_utc - now < 60 * day
    except Exception:  # missing, damaged or signed by an older CA
        renew = True
    if renew:
        k = ec.generate_private_key(ec.SECP256R1())
        cert = (x509.CertificateBuilder().subject_name(name("SC Telemetrie")).issuer_name(ca.subject).public_key(k.public_key())
                .serial_number(x509.random_serial_number()).not_valid_before(now - day).not_valid_after(now + 397 * day)
                .add_extension(x509.SubjectAlternativeName([x509.IPAddress(addr)]), critical=False)
                .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
                .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(key.public_key()), critical=False)
                .sign(key, hashes.SHA256()))
        _write(srv, pem(k) + cert.public_bytes(serialization.Encoding.PEM))

    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(srv)
    return ctx, ca.public_bytes(serialization.Encoding.DER), ca.fingerprint(hashes.SHA256()).hex(":").upper()
