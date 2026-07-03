import socks
import aiohttp
from aiohttp import TCPConnector
from aiohttp_socks import ProxyConnector

# Если у вас есть работающий прокси (даже бесплатный публичный)
# Например, публичный SOCKS5 прокси (временно для теста):
PROXY_URL = "socks5://51.158.29.99:16379"  # Это пример, лучше найти рабочий

# Или если вы используете Tor Browser (запустите его сначала)
# PROXY_URL = "socks5://127.0.0.1:9050"

def create_connector():
    try:
        connector = ProxyConnector.from_url(PROXY_URL)
        print(f"✅ Используется прокси: {PROXY_URL}")
        return connector
    except Exception as e:
        print(f"⚠️ Прокси не работает, используем прямое соединение: {e}")
        return TCPConnector()