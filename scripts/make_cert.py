"""휴대폰 카메라·위치용 자체 서명 HTTPS 인증서 만들기.

  python scripts/make_cert.py               # localhost, 127.0.0.1, 지금 노트북 IPv4 주소 전부
  python scripts/make_cert.py 192.168.0.5   # 주소 추가
  python scripts/make_cert.py --show        # 지금 인증서에 든 IP만 출력(한 줄에 하나)
  python scripts/make_cert.py --dir 폴더 …  # certs 대신 다른 폴더(시험용)

결과: certs/siso.crt, certs/siso.key (커밋하지 않음). 와이파이가 바뀌어 IP가 달라지면 다시 실행한다.
"""
from __future__ import annotations

import datetime as dt
import ipaddress
import socket
import sys
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

ROOT = Path(__file__).resolve().parent.parent
CERTS = ROOT / "certs"


def local_ipv4() -> list[str]:
    ips = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    try:  # 기본 경로 인터페이스(패킷은 보내지 않음)
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ips.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    return sorted(ip for ip in ips if not ip.startswith(("127.", "169.254.")))


def cert_ips(path: Path) -> list[str]:
    cert = x509.load_pem_x509_certificate(path.read_bytes())
    try:
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    except x509.ExtensionNotFound:
        return []
    return [str(ip) for ip in san.get_values_for_type(x509.IPAddress)]


def main() -> None:
    global CERTS
    args = sys.argv[1:]
    if "--dir" in args:
        i = args.index("--dir")
        CERTS = Path(args[i + 1]).resolve()
        del args[i:i + 2]
    if "--show" in args:
        crt = CERTS / "siso.crt"
        if crt.exists():
            print("\n".join(cert_ips(crt)))
        return
    for ip in args:
        ipaddress.ip_address(ip)  # 잘못된 주소면 여기서 멈춤
    ips = ["127.0.0.1"] + local_ipv4() + args
    ips = list(dict.fromkeys(ips))
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "SISO MVP (local)"),
                      x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Syncore")])
    now = dt.datetime.now(dt.timezone.utc)
    san = [x509.DNSName("localhost")] + [x509.IPAddress(ipaddress.ip_address(ip)) for ip in ips]
    cert = (x509.CertificateBuilder()
            .subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=365))
            .add_extension(x509.SubjectAlternativeName(san), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .sign(key, hashes.SHA256()))
    CERTS.mkdir(exist_ok=True)
    (CERTS / "siso.key").write_bytes(key.private_bytes(serialization.Encoding.PEM,
                                                       serialization.PrivateFormat.TraditionalOpenSSL,
                                                       serialization.NoEncryption()))
    (CERTS / "siso.crt").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    print("인증서를 만들었어요: certs/siso.crt, certs/siso.key")
    print("포함한 주소: localhost, " + ", ".join(ips))
    for ip in ips[1:]:
        print(f"휴대폰 접속 주소: https://{ip}:8443")


if __name__ == "__main__":
    main()
