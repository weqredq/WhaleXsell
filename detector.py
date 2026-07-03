import time
import logging
from collections import deque
from dataclasses import dataclass, field
from typing import Optional

from config import (
    VOLUME_WINDOW_SEC, VOLUME_SPIKE_RATIO, VOLUME_MIN_USDT,
    ALERT_COOLDOWN_SEC
)

logger = logging.getLogger(__name__)


@dataclass
class Trade:
    price: float
    qty: float
    usdt_vol: float
    ts: float
    side: str = "unknown"


@dataclass
class SymbolState:
    symbol: str
    trades: deque = field(default_factory=deque)
    last_alert_ts: float = 0.0


class AnomalyDetector:
    def __init__(self):
        self.states: dict[str, SymbolState] = {}

    def get_state(self, symbol: str) -> SymbolState:
        if symbol not in self.states:
            self.states[symbol] = SymbolState(symbol=symbol)
        return self.states[symbol]

    def on_trade(self, symbol: str, price: float, qty: float, side: str = "") -> Optional[dict]:
        now = time.time()
        state = self.get_state(symbol)
        usdt_vol = price * qty

        # ===== ПАРСИНГ SIDE ДЛЯ ПРОДАЖ =====
        trade_side = "unknown"
        side_str = str(side).upper().strip()
        
        sell_keywords = ["SELL", "S", "2", "FALSE", "NO", "SHORT", "CLOSE", "SELL", "ASK"]
        
        if side_str in sell_keywords:
            trade_side = "sell"
        else:
            for word in sell_keywords:
                if word in side_str:
                    trade_side = "sell"
                    break

        state.trades.append(Trade(
            price=price,
            qty=qty,
            usdt_vol=usdt_vol,
            ts=now,
            side=trade_side
        ))

        cutoff = now - VOLUME_WINDOW_SEC
        while state.trades and state.trades[0].ts < cutoff:
            state.trades.popleft()

        if now - state.last_alert_ts < ALERT_COOLDOWN_SEC:
            return None

        return self._check_volume(symbol, state, now)

    def _check_volume(self, symbol: str, state: SymbolState, now: float) -> Optional[dict]:
        trades = list(state.trades)
        if len(trades) < 5:
            return None

        recent = [t for t in trades if t.ts >= now - 5]
        older = [t for t in trades if t.ts < now - 5]

        if not recent or not older:
            return None

        older_span = max(1.0, (now - 5) - trades[0].ts)
        avg_5s = (sum(t.usdt_vol for t in older) / older_span) * 5

        if avg_5s <= 0:
            return None

        # ===== АНАЛИЗ ТОЛЬКО ПРОДАЖ =====
        recent_sell = [t for t in recent if t.side == "sell"]
        recent_sell_vol = sum(t.usdt_vol for t in recent_sell)
        
        older_sell = [t for t in older if t.side == "sell"]
        if older_sell:
            older_sell_span = max(1.0, (now - 5) - trades[0].ts)
            avg_sell_5s = (sum(t.usdt_vol for t in older_sell) / older_sell_span) * 5
        else:
            avg_sell_5s = avg_5s * 0.5

        sell_ratio = recent_sell_vol / avg_sell_5s if avg_sell_5s > 0 else 0

        clean = symbol.replace("-", "")
        
        # ===== ПРОВЕРКА ПРОДАЖ =====
        if recent_sell_vol >= VOLUME_MIN_USDT and sell_ratio >= VOLUME_SPIKE_RATIO:
            state.last_alert_ts = now
            return {
                "symbol": clean,
                "usdt_vol": recent_sell_vol,
                "ratio": sell_ratio
            }

        return None


def format_alert(anomaly: dict) -> str:
    vol = anomaly["usdt_vol"]
    sym = anomaly["symbol"]
    ratio = anomaly.get("ratio", 0)

    if vol >= 1_000_000:
        vol_str = f"${vol / 1_000_000:.2f}M"
    elif vol >= 1_000:
        vol_str = f"${vol / 1_000:.1f}K"
    else:
        vol_str = f"${vol:.0f}"

    return f'🔴 Аномальная продажа "{sym}" : {vol_str} x{ratio:.0f}'