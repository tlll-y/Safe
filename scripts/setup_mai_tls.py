"""Prepare project-local TLS trust. Never changes system certificates or disables verification."""
import hashlib
import ssl
import subprocess
from pathlib import Path

import certifi

ROOT = Path(__file__).resolve().parents[1]
URL = 'https://gu-st.ru/content/lending/russian_trusted_root_ca_pem.crt'


def main():
    # curl uses the system's existing trust to authenticate the official download.
    result = subprocess.run(['curl', '--fail', '--silent', '--show-error', '--max-time', '20', URL], capture_output=True)
    if result.returncode:
        raise SystemExit('Не удалось безопасно получить официальный сертификат. Проверка TLS не отключалась.')
    try:
        pem = result.stdout.decode('ascii').strip()
        if pem.count('-----BEGIN CERTIFICATE-----') != 1:
            raise ValueError()
        der = ssl.PEM_cert_to_DER_cert(pem)
    except (ValueError, UnicodeError):
        raise SystemExit('Получен неподходящий сертификат.') from None
    target = ROOT / '.local' / 'mai-ca.pem'
    target.parent.mkdir(exist_ok=True)
    target.write_bytes(Path(certifi.where()).read_bytes() + b'\n' + pem.encode('ascii') + b'\n')
    ssl.create_default_context(cafile=str(target))
    print('Подготовлено локальное доверие для проекта; настройки компьютера не менялись.')
    print('Официальный источник:', URL)
    print('SHA256 корневого сертификата:', hashlib.sha256(der).hexdigest())
    print('В .env укажите MAI_CA_BUNDLE=.local/mai-ca.pem')


if __name__ == '__main__':
    main()
