import asyncio
import gzip
import json
import logging
import ssl
import sys
import os
from aiohttp import web
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import dns_fix

import aiohttp
import websockets
from aiogram import Bot, Dispatcher
from aiogram.filters import CommandStart
from aiogram.types import Message, ReplyKeyboardMarkup, KeyboardButton
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession

from config import (
    BOT_TOKEN, ADMIN_ID, BINGX_WS_URL, BINGX_REST_URL,
    WS_RECONNECT_DELAY, WS_CHUNK_SIZE
)
from detector import AnomalyDetector, format_alert

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

ssl_ctx = ssl.create_default_context()
ssl_ctx.check_hostname = False
ssl_ctx.verify_mode = ssl.CERT_NONE

monitoring_active = False
symbols_list = []

FORBIDDEN_SYMBOLS = [
    "NASDAQ", "SPX", "DJ", "DAX", "FTSE", "NIKKEI", "HSI",
    "XAU", "XAG", "OIL", "NG", "GOLD", "SILVER",
    "EUR", "GBP", "JPY", "AUD", "CAD", "CHF", "CNH",
    "FOREX", "INDEX", "DXY", "NCSINASDAQ",
]


def save_user(user_id: int):
    try:
        with open("users.txt", "r") as f:
            users = [line.strip() for line in f]
        if str(user_id) not in users:
            with open("users.txt", "a") as f:
                f.write(f"{user_id}\n")
            logger.info(f"Новый пользователь: {user_id}")
    except FileNotFoundError:
        with open("users.txt", "w") as f:
            f.write(f"{user_id}\n")
        logger.info(f"Создан users.txt, добавлен: {user_id}")


def get_all_users() -> list:
    try:
        with open("users.txt", "r") as f:
            return [line.strip() for line in f if line.strip()]
    except FileNotFoundError:
        return []


async def send_to_all(bot: Bot, text: str):
    """Отправляет сообщение всем пользователям и принудительно админу"""
    
    # ===== ПРИНУДИТЕЛЬНАЯ ОТПРАВКА АДМИНУ =====
    try:
        await bot.send_message(ADMIN_ID, text)
        logger.info(f"✅ Отправлено админу {ADMIN_ID}: {text}")
    except Exception as e:
        logger.error(f"❌ Не удалось отправить админу: {e}")
    
    # ===== ОТПРАВКА ВСЕМ ПОЛЬЗОВАТЕЛЯМ =====
    users = get_all_users()
    if not users:
        logger.warning("Нет пользователей для рассылки")
        return
    
    success_count = 0
    for user_id in users:
        try:
            await bot.send_message(int(user_id), text)
            success_count += 1
            await asyncio.sleep(0.05)
        except Exception as e:
            logger.error(f"Не удалось отправить {user_id}: {e}")
    
    logger.info(f"Отправлено {success_count}/{len(users)} пользователям")


def kb_start() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="▶️ Старт")]],
        resize_keyboard=True
    )


def kb_stop() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="⏹ Стоп")]],
        resize_keyboard=True
    )


def kb_main() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="▶️ Старт"), KeyboardButton(text="⏹ Стоп")]
        ],
        resize_keyboard=True
    )


def is_crypto_symbol(symbol: str) -> bool:
    symbol_upper = symbol.upper()
    for bad in FORBIDDEN_SYMBOLS:
        if bad in symbol_upper:
            return False
    return True


async def get_all_symbols() -> list[str]:
    try:
        connector = aiohttp.TCPConnector(ssl=False)
        async with aiohttp.ClientSession(connector=connector) as session:
            async with session.get(
                f"{BINGX_REST_URL}/openApi/swap/v2/quote/contracts",
                timeout=aiohttp.ClientTimeout(total=15)
            ) as resp:
                if resp.status != 200:
                    return []
                data = await resp.json()
                if data.get("code") != 0:
                    return []
                
                all_symbols = [
                    item["symbol"]
                    for item in data.get("data", [])
                    if item.get("symbol", "").endswith("-USDT")
                ]
                
                crypto_symbols = [s for s in all_symbols if is_crypto_symbol(s)]
                
                logger.info(f"Получено {len(all_symbols)} USDT-пар, отфильтровано {len(all_symbols) - len(crypto_symbols)} (форекс/индексы), осталось {len(crypto_symbols)} криптопар")
                return crypto_symbols
    except Exception as e:
        logger.error(f"Ошибка получения пар: {e}")
        return []


async def ws_chunk_listener(
    bot: Bot,
    detector: AnomalyDetector,
    chunk_symbols: list[str],
    chunk_id: int
):
    global monitoring_active
    
    while True:
        try:
            async with websockets.connect(
                BINGX_WS_URL,
                ssl=ssl_ctx,
                ping_interval=20,
                ping_timeout=10,
                close_timeout=5,
            ) as ws:
                for sym in chunk_symbols:
                    await ws.send(json.dumps({
                        "id": f"t{chunk_id}_{sym}",
                        "reqType": "sub",
                        "dataType": f"{sym}@trade"
                    }))
                    await asyncio.sleep(0.03)
                
                logger.info(f"[WS-{chunk_id}] ✅ Подписка на {len(chunk_symbols)} пар")
                
                async for raw in ws:
                    try:
                        if isinstance(raw, bytes):
                            try:
                                raw = gzip.decompress(raw).decode("utf-8")
                            except Exception:
                                raw = raw.decode("utf-8", errors="ignore")
                        
                        msg = json.loads(raw)
                        
                        if msg.get("ping"):
                            await ws.send(json.dumps({"pong": msg["ping"]}))
                            continue
                        
                        data_type = msg.get("dataType", "")
                        if "@trade" not in data_type:
                            continue
                        
                        raw_data = msg.get("data")
                        if not raw_data:
                            continue
                        
                        symbol = data_type.replace("@trade", "")
                        
                        if not is_crypto_symbol(symbol):
                            continue
                        
                        trades_list = raw_data if isinstance(raw_data, list) else [raw_data]
                        
                        for trade_item in trades_list:
                            if not isinstance(trade_item, dict):
                                continue
                            price = float(trade_item.get("p", 0) or trade_item.get("price", 0))
                            qty = float(trade_item.get("q", 0) or trade_item.get("quantity", 0))
                            
                            if price <= 0 or qty <= 0:
                                continue
                            
                            side = trade_item.get("side", "") or trade_item.get("S", "")
                            
                            anomaly = detector.on_trade(symbol, price, qty, side)
                            if anomaly and monitoring_active:
                                text = format_alert(anomaly)
                                logger.info(f"🚀 Аномалия найдена! {text}")
                                
                                # ===== ОТПРАВКА В ТЕЛЕГРАМ =====
                                await send_to_all(bot, text)
                    
                    except (json.JSONDecodeError, KeyError, ValueError):
                        pass
                    except Exception as e:
                        logger.error(f"[WS-{chunk_id}] Ошибка: {e}")
        
        except websockets.ConnectionClosed:
            logger.warning(f"[WS-{chunk_id}] Закрыто. Реконнект через {WS_RECONNECT_DELAY}с...")
        except Exception as e:
            logger.error(f"[WS-{chunk_id}] Ошибка: {e}. Реконнект...")
        
        await asyncio.sleep(WS_RECONNECT_DELAY)


# ========== ФАЛЬШИВЫЙ ВЕБ-СЕРВЕР ДЛЯ RENDER ==========

async def health_check(request):
    return web.Response(text="OK", status=200)


async def run_http_server():
    app = web.Application()
    app.router.add_get('/health', health_check)
    app.router.add_get('/', health_check)
    
    port = int(os.environ.get('PORT', 10000))
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, '0.0.0.0', port)
    await site.start()
    logger.info(f"✅ HTTP-сервер запущен на порту {port} (для Render)")
    
    while True:
        await asyncio.sleep(3600)


async def main():
    global monitoring_active, symbols_list
    
    if not BOT_TOKEN:
        logger.error("BOT_TOKEN не установлен в .env!")
        return
    
    if not ADMIN_ID:
        logger.error("ADMIN_ID не установлен в .env!")
        return
    
    session = AiohttpSession()
    bot = Bot(token=BOT_TOKEN, session=session, default=DefaultBotProperties(parse_mode="Markdown"))
    dp = Dispatcher(storage=MemoryStorage())
    
    logger.info("Получение всех пар BingX...")
    symbols_list = await get_all_symbols()
    if not symbols_list:
        logger.error("Не удалось получить список пар.")
        return
    
    detector = AnomalyDetector()
    chunks = [symbols_list[i:i + WS_CHUNK_SIZE] for i in range(0, len(symbols_list), WS_CHUNK_SIZE)]
    logger.info(f"Криптопар: {len(symbols_list)} → {len(chunks)} WS-соединений по {WS_CHUNK_SIZE}")
    
    @dp.message(CommandStart())
    async def cmd_start(message: Message):
        user_id = message.from_user.id
        save_user(user_id)
        status = "🟢 активен" if monitoring_active else "🔴 остановлен"
        await message.answer(
            f"🐋 *WhaleX Sell Bot*\n\n"
            f"🔍 Отслеживаю аномальные продажи на BingX.\n"
            f"📊 Пар в мониторинге: *{len(symbols_list)}*\n"
            f"📡 Статус: {status}\n\n"
            f"▶️ *Старт* — запустить мониторинг\n"
            f"⏹ *Стоп* — остановить мониторинг",
            parse_mode="Markdown",
            reply_markup=kb_main()
        )
    
    @dp.message(lambda m: m.text == "▶️ Старт")
    async def cmd_monitor_start(message: Message):
        global monitoring_active
        monitoring_active = True
        logger.info("✅ Мониторинг продаж включён")
        await message.answer(
            f"✅ Мониторинг продаж запущен\nСлежу за *{len(symbols_list)} парами*.",
            parse_mode="Markdown",
            reply_markup=kb_stop()
        )
    
    @dp.message(lambda m: m.text == "⏹ Стоп")
    async def cmd_monitor_stop(message: Message):
        global monitoring_active
        monitoring_active = False
        logger.info("⏹ Мониторинг продаж выключен")
        await message.answer(
            "⏹ Мониторинг продаж остановлен.\nНажми ▶️ Старт, чтобы возобновить.",
            reply_markup=kb_start()
        )
    
    @dp.message()
    async def any_message(message: Message):
        status = "🟢 активен" if monitoring_active else "🔴 остановлен"
        await message.answer(
            f"🐋 *WhaleX Sell Bot*\n\n"
            f"Статус: {status}\n\n"
            f"▶️ *Старт* — запустить бота\n"
            f"⏹ *Стоп* — остановить",
            parse_mode="Markdown",
            reply_markup=kb_main()
        )
    
    await bot.delete_webhook(drop_pending_updates=True)
    
    # ===== ЗАПУСКАЕМ HTTP-СЕРВЕР ДЛЯ RENDER =====
    asyncio.create_task(run_http_server())
    
    ws_tasks = [
        asyncio.create_task(ws_chunk_listener(bot, detector, chunk, idx))
        for idx, chunk in enumerate(chunks)
    ]
    
    try:
        logger.info(f"🐋 WhaleX Sell Bot запущен | {len(symbols_list)} криптопар | {len(chunks)} WS")
        await dp.start_polling(bot, skip_updates=True)
    finally:
        for task in ws_tasks:
            task.cancel()
        await bot.session.close()
        logger.info("WhaleX Sell Bot остановлен")


if __name__ == "__main__":
    asyncio.run(main())