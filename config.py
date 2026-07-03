import os
from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))

BINGX_WS_URL = "wss://open-api-swap.bingx.com/swap-market"
BINGX_REST_URL = "https://open-api.bingx.com"

# Макс. подписок на одно WS-соединение (лимит BingX)
WS_CHUNK_SIZE = 50

# Аномалии по объёму
VOLUME_WINDOW_SEC = 60        # Окно сбора истории (сек)
VOLUME_SPIKE_RATIO = 10.0     # Текущий объём / средний — тревога при x10
VOLUME_MIN_USDT = 50_000      # Минимальный объём за 5 сек для триггера ($)

# Cooldown между алертами по одной паре (сек)
ALERT_COOLDOWN_SEC = 120

# Reconnect delay (сек)
WS_RECONNECT_DELAY = 5
