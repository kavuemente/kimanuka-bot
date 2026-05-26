"""
KIMANUKA COIN SCANNER BOT - Phase 1
Built kwa Pixel 6 Pro + Termux
"""

import asyncio
import time
import json
import logging
from datetime import datetime
import requests
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ParseMode
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

# ============================================================
# CONFIG - BADILISHA HIZI MBILI TU!
# ============================================================
BOT_TOKEN = "8904734389:AAEhbbIoimBhPGYz6r8KOOaPbuO4R3CWvic"
ADMIN_CHAT_ID = 8509380312  # Hii ni yako, usibadilishe
# ============================================================

# Settings za scanner
DEX_API = "https://api.dexscreener.com"
MIN_SCORE_ALERT = 80  # Score ya chini kwa auto-alert
SCAN_INTERVAL = 600  # Sekunde 600 = dakika 10
ALERTED_TOKENS = set()  # Coins zilizotumwa alert (kuepuka kurudia)
WATCHLIST = {}  # User watchlists: {user_id: {address: last_price}}

# Logging
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)


# ============================================================
# HELPER FUNCTIONS
# ============================================================
def fmt_money(n):
    if not n or n == 0:
        return "$0"
    if n >= 1e9:
        return f"${n/1e9:.2f}B"
    if n >= 1e6:
        return f"${n/1e6:.2f}M"
    if n >= 1e3:
        return f"${n/1e3:.1f}K"
    return f"${n:.2f}"


def fmt_pct(n):
    if n is None:
        return "--"
    sign = "+" if n >= 0 else ""
    return f"{sign}{n:.1f}%"


def fmt_age(ms):
    if not ms:
        return "--"
    diff = (time.time() * 1000) - ms
    mins = int(diff / 60000)
    if mins < 60:
        return f"{mins}m"
    hrs = int(mins / 60)
    if hrs < 24:
        return f"{hrs}h"
    return f"{int(hrs/24)}d"


def score_coin(pair):
    """Kimanuka scoring algorithm - honest, not hype"""
    score = 50
    flags = []

    liq = (pair.get("liquidity") or {}).get("usd", 0) or 0
    vol24 = (pair.get("volume") or {}).get("h24", 0) or 0
    txns_h24 = (pair.get("txns") or {}).get("h24") or {}
    buys24 = txns_h24.get("buys", 0) or 0
    sells24 = txns_h24.get("sells", 0) or 0
    pc = pair.get("priceChange") or {}
    change1h = pc.get("h1", 0) or 0
    change5m = pc.get("m5", 0) or 0
    age_ms = pair.get("pairCreatedAt", 0) or 0
    age_hours = ((time.time() * 1000) - age_ms) / 3600000 if age_ms else 0

    # Liquidity
    if 50000 <= liq <= 500000:
        score += 12
        flags.append("✅ Good Liq")
    elif 20000 <= liq < 50000:
        score += 6
        flags.append("⚠️ Low Liq")
    elif liq < 20000:
        score -= 15
        flags.append("🚨 Thin Liq")
    elif 500000 < liq <= 2000000:
        score += 8
    elif liq > 2000000:
        score += 3
        flags.append("⏰ Late")

    # Volume/Liquidity ratio
    if liq > 0:
        ratio = vol24 / liq
        if ratio > 5:
            score += 15
            flags.append("🔥 Hot Volume")
        elif ratio > 2:
            score += 10
        elif ratio > 0.5:
            score += 3
        else:
            score -= 8
            flags.append("💤 Stale")

    # Buy/Sell ratio
    total_txns = buys24 + sells24
    if total_txns > 0:
        buy_ratio = buys24 / total_txns
        if buy_ratio > 0.6:
            score += 10
            flags.append("📈 Buy Pressure")
        elif buy_ratio > 0.5:
            score += 4
        elif buy_ratio < 0.4:
            score -= 8
            flags.append("📉 Selling")

    # Momentum
    if change1h > 30:
        score += 12
        flags.append("🚀 Momentum")
    elif change1h > 10:
        score += 6
    elif change1h < -20:
        score -= 10
        flags.append("⬇️ Dumping")

    if change5m > 5 and buys24 > sells24:
        score += 5

    # Age
    if age_hours < 1:
        score -= 8
        flags.append("🆕 Too New")
    elif 1 <= age_hours < 6:
        score += 8
        flags.append("🌱 Fresh")
    elif 6 <= age_hours < 48:
        score += 5
    elif age_hours > 720:
        score -= 5

    # Activity
    if total_txns > 1000:
        score += 5
    elif total_txns < 50:
        score -= 10
        flags.append("😴 No Activity")

    # Red flags
    if liq < 5000:
        flags.append("⛔ RUG RISK")
        score -= 20
    if vol24 > 0 and liq > 0 and vol24 / liq > 50:
        flags.append("🤔 Wash?")
        score -= 5

    score = max(0, min(99, round(score)))

    if score >= 75:
        tier = "🟢"
    elif score >= 55:
        tier = "🟡"
    else:
        tier = "🔴"

    return score, tier, flags


def format_coin_message(pair, rank=None):
    """Format coin info for Telegram message"""
    score, tier, flags = score_coin(pair)
    base = pair.get("baseToken") or {}
    sym = base.get("symbol", "?")
    name = base.get("name", "Unknown")
    addr = base.get("address", "")
    liq = (pair.get("liquidity") or {}).get("usd", 0) or 0
    vol = (pair.get("volume") or {}).get("h24", 0) or 0
    mcap = pair.get("marketCap") or pair.get("fdv") or 0
    pc = pair.get("priceChange") or {}
    age = fmt_age(pair.get("pairCreatedAt"))

    rank_str = f"#{rank} " if rank else ""
    msg = f"{tier} *{rank_str}${sym}* | Score: *{score}/99*\n"
    msg += f"_{name}_\n\n"
    msg += f"💧 Liq: `{fmt_money(liq)}`\n"
    msg += f"📊 Vol 24h: `{fmt_money(vol)}`\n"
    msg += f"💰 MCap: `{fmt_money(mcap)}`\n"
    msg += f"⏰ Age: `{age}`\n\n"
    msg += f"📈 5m: {fmt_pct(pc.get('m5'))} | "
    msg += f"1h: {fmt_pct(pc.get('h1'))} | "
    msg += f"24h: {fmt_pct(pc.get('h24'))}\n"

    if flags:
        msg += f"\n{' '.join(flags[:5])}\n"

    msg += f"\n`{addr}`\n"
    return msg, addr


def get_coin_buttons(addr, pair_addr=None):
    """Inline keyboard buttons"""
    ds_url = f"https://dexscreener.com/solana/{pair_addr or addr}"
    rc_url = f"https://rugcheck.xyz/tokens/{addr}"
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("📊 Chart", url=ds_url),
            InlineKeyboardButton("🔍 RugCheck", url=rc_url),
        ],
        [InlineKeyboardButton("👁 Watch Coin", callback_data=f"watch:{addr}")],
    ])


# ============================================================
# DEX API CALLS
# ============================================================
def fetch_boosted():
    try:
        r = requests.get(f"{DEX_API}/token-boosts/top/v1", timeout=10)
        data = r.json()
        solana = [t for t in data if t.get("chainId") == "solana"][:25]
        addresses = [t["tokenAddress"] for t in solana]
        return fetch_tokens(addresses)
    except Exception as e:
        logger.error(f"fetch_boosted error: {e}")
        return []


def fetch_new():
    try:
        r = requests.get(f"{DEX_API}/token-profiles/latest/v1", timeout=10)
        data = r.json()
        solana = [t for t in data if t.get("chainId") == "solana"][:25]
        addresses = [t["tokenAddress"] for t in solana]
        return fetch_tokens(addresses)
    except Exception as e:
        logger.error(f"fetch_new error: {e}")
        return []


def fetch_tokens(addresses):
    if not addresses:
        return []
    pairs = []
    for i in range(0, len(addresses), 30):
        chunk = addresses[i:i+30]
        try:
            r = requests.get(
                f"{DEX_API}/tokens/v1/solana/{','.join(chunk)}",
                timeout=10,
            )
            data = r.json()
            if isinstance(data, list):
                pairs.extend(data)
        except Exception as e:
            logger.error(f"fetch_tokens error: {e}")
    # Best pair per token
    by_token = {}
    for p in pairs:
        addr = (p.get("baseToken") or {}).get("address")
        if not addr:
            continue
        current = by_token.get(addr)
        if not current or (p.get("liquidity") or {}).get("usd", 0) > (current.get("liquidity") or {}).get("usd", 0):
            by_token[addr] = p
    return list(by_token.values())


def search_token(query):
    try:
        r = requests.get(f"{DEX_API}/latest/dex/search?q={query}", timeout=10)
        data = r.json()
        pairs = [p for p in (data.get("pairs") or []) if p.get("chainId") == "solana"]
        return pairs[:10]
    except Exception as e:
        logger.error(f"search error: {e}")
        return []


def fetch_one_token(address):
    pairs = fetch_tokens([address])
    return pairs[0] if pairs else None


# ============================================================
# BOT COMMANDS
# ============================================================
async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    welcome = (
        "🔥 *KIMANUKA COIN SCANNER*\n\n"
        "Karibu bro! Hii ni bot ya kuscan memecoins za Solana kwa data ya kweli kutoka DexScreener.\n\n"
        "*Commands:*\n"
        "/scan - Top coins zilizoboost\n"
        "/new - Coins mpya kabisa\n"
        "/check `<address>` - Verify coin yoyote\n"
        "/watch `<address>` - Weka alert kwa coin\n"
        "/alerts - Angalia watchlist yako\n"
        "/help - Msaada zaidi\n\n"
        "⚠️ *Onyo:* Memecoins ni hatari. Wekeza pesa unayoweza kupoteza tu. DYOR!"
    )
    await update.message.reply_text(welcome, parse_mode=ParseMode.MARKDOWN)


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE):
    help_text = (
        "*JINSI YA KUTUMIA BOT:*\n\n"
        "📊 */scan* - Hot coins (boosted) sasa hivi\n"
        "⚡ */new* - Token profiles mpya\n"
        "🔍 */check <address>* - Verify coin specific\n"
        "_Mfano:_ `/check So11111111111111111111111111111111111111112`\n\n"
        "👁 */watch <address>* - Alert ukipanda 20%+\n"
        "📋 */alerts* - Watchlist yako yote\n"
        "❌ */stop <address>* - Sitisha alert\n\n"
        "*Kimanuka Score:*\n"
        "🟢 75-99 = Strong setup\n"
        "🟡 55-74 = Fair risk\n"
        "🔴 <55 = Avoid\n\n"
        "Auto-alerts zinatumwa kila coin yenye score 80+ inapatikana."
    )
    await update.message.reply_text(help_text, parse_mode=ParseMode.MARKDOWN)


async def cmd_scan(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = await update.message.reply_text("🔍 Inascan DexScreener...")
    pairs = fetch_boosted()
    if not pairs:
        await msg.edit_text("❌ Hakuna data. Jaribu tena baadaye.")
        return
    scored = [(p, score_coin(p)) for p in pairs]
    scored.sort(key=lambda x: x[1][0], reverse=True)
    top5 = scored[:5]
    await msg.edit_text(
        f"🔥 *TOP 5 HOT COINS*\n_{datetime.now().strftime('%H:%M:%S')}_",
        parse_mode=ParseMode.MARKDOWN,
    )
    for i, (pair, _) in enumerate(top5, 1):
        text, addr = format_coin_message(pair, rank=i)
        await update.message.reply_text(
            text,
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=get_coin_buttons(addr, pair.get("pairAddress")),
        )


async def cmd_new(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = await update.message.reply_text("⚡ Inatafuta coins mpya...")
    pairs = fetch_new()
    if not pairs:
        await msg.edit_text("❌ Hakuna data. Jaribu tena.")
        return
    scored = [(p, score_coin(p)) for p in pairs]
    scored.sort(key=lambda x: x[1][0], reverse=True)
    top5 = scored[:5]
    await msg.edit_text(
        f"⚡ *NEW COINS - TOP 5*\n_{datetime.now().strftime('%H:%M:%S')}_",
        parse_mode=ParseMode.MARKDOWN,
    )
    for i, (pair, _) in enumerate(top5, 1):
        text, addr = format_coin_message(pair, rank=i)
        await update.message.reply_text(
            text,
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=get_coin_buttons(addr, pair.get("pairAddress")),
        )


async def cmd_check(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text(
            "Tumia: `/check <contract_address>`\n_Mfano:_ `/check So11111...`",
            parse_mode=ParseMode.MARKDOWN,
        )
        return
    address = context.args[0].strip()
    msg = await update.message.reply_text("🔍 Inacheck...")
    pair = fetch_one_token(address)
    if not pair:
        await msg.edit_text("❌ Coin haijapatikana au sio Solana token.")
        return
    text, addr = format_coin_message(pair)
    await msg.delete()
    await update.message.reply_text(
        text,
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=get_coin_buttons(addr, pair.get("pairAddress")),
    )


async def cmd_watch(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text(
            "Tumia: `/watch <contract_address>`",
            parse_mode=ParseMode.MARKDOWN,
        )
        return
    address = context.args[0].strip()
    user_id = update.effective_user.id
    pair = fetch_one_token(address)
    if not pair:
        await update.message.reply_text("❌ Coin haijapatikana.")
        return
    price = float(pair.get("priceUsd") or 0)
    sym = (pair.get("baseToken") or {}).get("symbol", "?")
    if user_id not in WATCHLIST:
        WATCHLIST[user_id] = {}
    WATCHLIST[user_id][address] = {
        "price": price,
        "symbol": sym,
        "added": time.time(),
    }
    await update.message.reply_text(
        f"👁 *${sym}* iko kwenye watchlist!\n"
        f"Bei ya sasa: `${price:.8f}`\n\n"
        f"Utapata alert ikipanda 20%+ au kushuka 30%+.",
        parse_mode=ParseMode.MARKDOWN,
    )


async def cmd_alerts(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if user_id not in WATCHLIST or not WATCHLIST[user_id]:
        await update.message.reply_text("📋 Watchlist yako iko tupu. Tumia /watch kuongeza coin.")
        return
    text = "📋 *WATCHLIST YAKO*\n\n"
    for addr, data in WATCHLIST[user_id].items():
        text += f"• *${data['symbol']}* - entry `${data['price']:.8f}`\n"
        text += f"  `{addr}`\n\n"
    await update.message.reply_text(text, parse_mode=ParseMode.MARKDOWN)


async def cmd_stop(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Tumia: `/stop <address>`", parse_mode=ParseMode.MARKDOWN)
        return
    address = context.args[0].strip()
    user_id = update.effective_user.id
    if user_id in WATCHLIST and address in WATCHLIST[user_id]:
        sym = WATCHLIST[user_id][address]["symbol"]
        del WATCHLIST[user_id][address]
        await update.message.reply_text(f"❌ ${sym} imeondolewa kwenye watchlist.")
    else:
        await update.message.reply_text("Coin haipo kwenye watchlist yako.")


async def button_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    if query.data.startswith("watch:"):
        address = query.data.split(":", 1)[1]
        context.args = [address]
        # Simulate watch command
        pair = fetch_one_token(address)
        if not pair:
            await query.message.reply_text("❌ Coin haijapatikana.")
            return
        price = float(pair.get("priceUsd") or 0)
        sym = (pair.get("baseToken") or {}).get("symbol", "?")
        user_id = query.from_user.id
        if user_id not in WATCHLIST:
            WATCHLIST[user_id] = {}
        WATCHLIST[user_id][address] = {
            "price": price,
            "symbol": sym,
            "added": time.time(),
        }
        await query.message.reply_text(
            f"👁 *${sym}* imewekwa kwenye watchlist!",
            parse_mode=ParseMode.MARKDOWN,
        )


# ============================================================
# BACKGROUND SCANNER (Auto-alerts)
# ============================================================
async def background_scanner(app):
    """Hii inafanya kazi 24/7 ku-scan na ku-alert"""
    logger.info("🔥 Background scanner started")
    while True:
        try:
            # Auto-scan kwa admin
            pairs = fetch_boosted()
            for pair in pairs:
                addr = (pair.get("baseToken") or {}).get("address")
                if not addr or addr in ALERTED_TOKENS:
                    continue
                score, tier, flags = score_coin(pair)
                if score >= MIN_SCORE_ALERT:
                    ALERTED_TOKENS.add(addr)
                    text, _ = format_coin_message(pair)
                    alert_msg = f"🚨 *NEW GEM DETECTED!*\n\n{text}"
                    try:
                        await app.bot.send_message(
                            chat_id=ADMIN_CHAT_ID,
                            text=alert_msg,
                            parse_mode=ParseMode.MARKDOWN,
                            reply_markup=get_coin_buttons(addr, pair.get("pairAddress")),
                        )
                    except Exception as e:
                        logger.error(f"alert send error: {e}")

            # Check watchlists
            for user_id, coins in list(WATCHLIST.items()):
                for addr, data in list(coins.items()):
                    pair = fetch_one_token(addr)
                    if not pair:
                        continue
                    current = float(pair.get("priceUsd") or 0)
                    entry = data["price"]
                    if entry == 0:
                        continue
                    change = ((current - entry) / entry) * 100
                    if change >= 20:
                        try:
                            await app.bot.send_message(
                                chat_id=user_id,
                                text=f"🚀 *${data['symbol']} +{change:.1f}%!*\n"
                                     f"Entry: `${entry:.8f}`\n"
                                     f"Now: `${current:.8f}`",
                                parse_mode=ParseMode.MARKDOWN,
                            )
                            WATCHLIST[user_id][addr]["price"] = current  # reset
                        except Exception as e:
                            logger.error(f"watch alert error: {e}")
                    elif change <= -30:
                        try:
                            await app.bot.send_message(
                                chat_id=user_id,
                                text=f"⬇️ *${data['symbol']} {change:.1f}%*\n"
                                     f"Dumping! Consider exit.",
                                parse_mode=ParseMode.MARKDOWN,
                            )
                            del WATCHLIST[user_id][addr]
                        except Exception as e:
                            logger.error(f"watch alert error: {e}")

            # Limit alerted set size
            if len(ALERTED_TOKENS) > 500:
                ALERTED_TOKENS.clear()

        except Exception as e:
            logger.error(f"Background scanner error: {e}")

        await asyncio.sleep(SCAN_INTERVAL)


# ============================================================
# MAIN
# ============================================================
async def post_init(app):
    asyncio.create_task(background_scanner(app))
    logger.info("✅ Bot iko hewani")


def main():
    if BOT_TOKEN == "WEKA_TOKEN_YAKO_MPYA_HAPA":
        print("❌ ERROR: Weka token yako kwenye BOT_TOKEN!")
        return

    app = Application.builder().token(BOT_TOKEN).post_init(post_init).build()

    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help", cmd_help))
    app.add_handler(CommandHandler("scan", cmd_scan))
    app.add_handler(CommandHandler("new", cmd_new))
    app.add_handler(CommandHandler("check", cmd_check))
    app.add_handler(CommandHandler("watch", cmd_watch))
    app.add_handler(CommandHandler("alerts", cmd_alerts))
    app.add_handler(CommandHandler("stop", cmd_stop))

    from telegram.ext import CallbackQueryHandler
    app.add_handler(CallbackQueryHandler(button_callback))

    print("🔥 Kimanuka Bot inaanza...")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
