from keep_alive import keep_alive
keep_alive()

from telethon import TelegramClient, events
from telethon import Button
from telethon import utils
from telethon.sessions import StringSession
import asyncio
import re
import os
import json
import math
import logging
import store

# ── Logging setup ──────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# ── Environment variables ───────────────────────────────────────
API_ID         = int(os.environ.get('API_ID', 0))
API_HASH       = os.environ.get('API_HASH', '')
BOT_TOKEN      = os.environ.get('BOT_TOKEN', '')
SOURCE_GROUP   = os.environ.get('SOURCE_GROUP', '')
DEST_GROUP     = os.environ.get('DEST_GROUP', '')
SESSION_STRING = os.environ.get('SESSION_STRING', '')
# Extra groups whose signals are only saved to the signal store (nothing is forwarded to DEST_GROUP).
# Comma-separated usernames or numeric chat IDs, e.g.  EXTRA_SOURCE_GROUPS=pocket24horas,-1001234567890
# The account of SESSION_STRING must be a member of each one.
EXTRA_SOURCE_GROUPS_RAW = os.environ.get('EXTRA_SOURCE_GROUPS', '')

# ── Message tracking (for edit sync) ──────────────────────────
message_map          = {}  # {source_msg_id: dest_msg_id}
signal_direction_map = {}  # {source_msg_id: 'buy' or 'sell'}

# ── Signal keywords ─────────────────────────────────────────────
SIGNAL_KEYWORDS = [
    'BUY', 'SELL', 'PUT', 'CALL', 'SIGNAL', 'ENTRY',
    'EXPIRATION', 'MARTINGALE', 'WIN', 'OTC', 'GBP',
    'USD', 'EUR', 'DIRECT WIN', 'INSTANT EXECUTION',
    'DO BUY', '🟥', '🟩', '⏺', '🕘', '✅', '1️⃣', '2️⃣', '3️⃣',
    'CALL ✅', 'BUY ✅', 'SELL ✅', 'PUT ✅',
    'AT INSTANT EXECUTION', 'WIN ✅',
    'WIN AT', 'WIN IN',
]

PROFIT_KEYWORDS = [
    'screenshot', 'profit', 'screenshots',
    'win at', 'win ✅', '✅ win',
    'instant execution', 'do buy in'
]

# ── Extra messages to forward ───────────────────────────────────
FORWARD_KEYWORDS = [
    'good morning', 'good evening', 'good afternoon',
    'good night', 'i hope you are doing good',
    "we'll trade", 'we will trade', "let's trade",
    'lets trade', 'lost', 'cannot stress',
    'next signals will drop', 'signals will drop',
]

# ── Promotional keywords to REPLACE ────────────────────────────
PROMO_KEYWORDS = [
    'one on one', 'contact me', 'limited slots',
    'account management', 'pocket partner',
    'earn daily revenue', 'join one on one',
    'direct access to the signal source',
    'are you ready to trade', 'contact_me',
    'isaac godwin', '@isaacgodwiin',
    'met me', 'meet me',
]

def is_promo_message(text):
    if not text:
        return False
    text_lower = text.lower()
    return any(k in text_lower for k in PROMO_KEYWORDS)

def extract_signal_time_from_promo(text):
    if not text:
        return "📌 Stay tuned for the next signals ⏰️"

    lines = text.split('\n')
    for line in lines:
        line_clean = line.strip()
        line_lower = line_clean.lower()

        if 'next signals will drop' in line_lower or \
           'signals will drop' in line_lower or \
           'signal will drop' in line_lower:

            line_clean = re.sub(r'^[📌✔️🎉•\-\s]+', '', line_clean).strip()

            if '⏰' not in line_clean:
                line_clean = f"{line_clean} ⏰️"

            return f"📌 {line_clean}"

    return "📌 Stay tuned for the next signals ⏰️"

# ── Signal detection ────────────────────────────────────────────
def is_signal_message(text):
    if not text:
        return False
    text_lower = text.lower()
    text_upper = text.upper()
    if any(k in text_lower for k in FORWARD_KEYWORDS):
        return True
    if re.search(r'[A-Z]{3}/[A-Z]{3}', text_upper):
        return True
    for keyword in SIGNAL_KEYWORDS:
        if keyword.upper() in text_upper:
            return True
    for keyword in PROFIT_KEYWORDS:
        if keyword.upper() in text_upper:
            return True
    return False

# ── Detect direction (BUY or SELL) ────────────────────────────
def get_direction(text):
    if not text:
        return None
    text_upper = text.upper()
    if any(k in text_upper for k in ['BUY', 'CALL', '🟩', 'DO BUY']):
        return 'buy'
    elif any(k in text_upper for k in ['SELL', 'PUT', '🟥', 'DO SELL']):
        return 'sell'
    return None

def direction_emoji(direction):
    if direction == 'buy':
        return '🟢'
    elif direction == 'sell':
        return '🔴'
    return ''

# ── Add emoji to greeting and general lines ───────────────────
def process_greeting(text):
    lines     = text.split('\n')
    new_lines = []
    for line in lines:
        line_lower = line.lower().strip()

        if any(g in line_lower for g in [
            'good morning', 'good evening', 'good afternoon',
            'good night', 'hello everyone', 'hi everyone'
        ]):
            if '👋' not in line:
                line = f"{line} 👋"

        elif 'i hope you are doing good' in line_lower:
            if '🎊' not in line:
                line = f"{line} 🎊"

        elif any(k in line_lower for k in ["we'll trade", 'we will trade', "let's trade", 'lets trade']):
            if '⏰' not in line:
                line = f"{line} ⏰"

        elif any(k in line_lower for k in ['lost', 'cannot stress']):
            if '❌' not in line:
                line = f"{line} ❌"

        new_lines.append(line)
    return '\n'.join(new_lines)

# ── Add emoji to signal execution lines ───────────────────────
def process_signal_emojis(text):
    overall_direction = get_direction(text)
    lines     = text.split('\n')
    new_lines = []

    for line in lines:
        line_upper = line.upper().strip()

        is_execution_line = bool(re.search(
            r'(DO\s+)?(BUY|SELL|CALL|PUT|INSTANT\s+EXECUTION)'
            r'.*(IN\s*\d+\s*(MIN|MINUTE|MINUTES|SEC|SECOND))',
            line_upper
        ))

        if is_execution_line:
            if any(k in line_upper for k in ['BUY', 'CALL', 'DO BUY']):
                emoji = '🟢'
            elif any(k in line_upper for k in ['SELL', 'PUT', 'DO SELL']):
                emoji = '🔴'
            else:
                emoji = direction_emoji(overall_direction)

            if emoji and emoji not in line:
                line = f"{line} {emoji}"

        new_lines.append(line)
    return '\n'.join(new_lines)

# ── Add emoji to win/result lines ─────────────────────────────
def process_result_emojis(text, direction):
    lines     = text.split('\n')
    new_lines = []

    WIN_PATTERNS = [
        'WIN AT DIRECT', 'WIN AT M1', 'WIN AT M2', 'WIN AT M3',
        'WIN AT INSTANT', 'WIN ✅', '✅ WIN', 'DIRECT WIN',
        'WIN IN', 'WIN AT',
        'AT INSTANT EXECUTION',
        'INSTANT EXECUTION',
        'WIN ✅ AT INSTANT',
    ]

    for line in lines:
        line_upper = line.upper()
        is_win_line = any(p in line_upper for p in WIN_PATTERNS)

        if is_win_line:
            line_dir = get_direction(line)
            final_dir = line_dir or direction
            emoji = direction_emoji(final_dir)

            if emoji and emoji not in line:
                line = f"{line} {emoji}"

        new_lines.append(line)
    return '\n'.join(new_lines)

# ── Process full message text ──────────────────────────────────
def process_text(text, direction=None):
    if not text:
        return text
    text = process_greeting(text)
    text = process_signal_emojis(text)
    text = process_result_emojis(text, direction)
    return text

# ══════════════════════════════════════════════════════════════
# NEW: Strategy / Materials / Register / Signal Groups menu
# ══════════════════════════════════════════════════════════════

from telethon.tl.functions.messages import ExportChatInviteRequest

# ── Links (set these as environment variables once you have them) ─
GOOGLE_DRIVE_LINK = os.environ.get('GOOGLE_DRIVE_LINK', 'https://example.com/replace-with-your-drive-link')

# Comma-separated list of registration links, e.g.:
#   REGISTER_LINKS=https://pocketoption.com/en/?ref=xxxx,https://quotex.com/?ref=yyyy
# The bot auto-detects the platform name from each URL for the button label.
REGISTER_LINKS_RAW = os.environ.get('REGISTER_LINKS', '')

# Comma-separated list of signal group identifiers (usernames, invite
# links, or numeric chat IDs), e.g.:
#   SIGNAL_GROUPS=my_public_group,-1001234567890
# The bot reads each group's real name automatically and links straight
# to it — no manual naming needed.
# If SIGNAL_GROUPS isn't set at all, it automatically falls back to
# DEST_GROUP — handy when your signal group and your destination group
# for forwarded signals are the same group (no need to set both).
SIGNAL_GROUPS_RAW = os.environ.get('SIGNAL_GROUPS', '') or DEST_GROUP

# Tracks which diagram each user is currently viewing per strategy
diagram_state = {}

# Cache of resolved signal groups: [{"name": ..., "url": ...}, ...]
# Populated at startup by resolve_signal_groups(), refreshable via button.
signal_groups_cache = []

# ── Platform auto-detection for Register links ─────────────────
PLATFORM_NAME_MAP = {
    "pocketoption": "Pocket Option",
    "iqoption":     "IQ Option",
    "iqbroker":     "IQ Option",
    "quotex":       "Quotex",
    "binomo":       "Binomo",
    "olymptrade":   "Olymp Trade",
    "expertoption": "Expert Option",
    "exness":       "Exness",
    "deriv":        "Deriv",
}

def detect_platform_name(url):
    """Guess a clean display name for a registration link based on its domain."""
    url_lower = url.lower()
    for key, name in PLATFORM_NAME_MAP.items():
        if key in url_lower:
            return name
    # Fallback: use the domain's main part, title-cased
    domain = re.sub(r'^https?://(www\.)?', '', url_lower).split('/')[0]
    core = domain.split('.')[0] if domain else 'link'
    return core.replace('-', ' ').replace('_', ' ').title() or "Register"

def get_register_links():
    urls = [u.strip() for u in REGISTER_LINKS_RAW.split(',') if u.strip()]
    return [{"name": detect_platform_name(u), "url": u} for u in urls]

# ── Signal group resolution ─────────────────────────────────────
async def resolve_signal_groups(bot):
    """Looks up each configured group/channel and builds a name+link list.

    Each entry in SIGNAL_GROUPS can be:
      • a bare username or numeric chat ID, e.g. "my_public_group" or "-100123..."
        (the bot must be an admin there) — the bot generates a FRESH invite
        link that requires YOUR approval before anyone can join, even with
        the link in hand. This is the recommended option for a private,
        access-controlled group.
      • a full invite link, e.g. "https://t.me/+xpJoAOt0B2c4N2I0" — used
        as-is (whatever join behavior that link already has can't be changed
        here), with the bot only trying to fetch the real group name for
        the button.
      • an optional custom label using "::" , e.g.
        "Rex Signals VIP::https://t.me/+xpJoAOt0B2c4N2I0" to force the button
        text instead of relying on auto-detection
    """
    global signal_groups_cache
    raw_items = [g.strip() for g in SIGNAL_GROUPS_RAW.split(',') if g.strip()]
    resolved = []

    for idx, raw_item in enumerate(raw_items, start=1):
        custom_name = None
        ident = raw_item
        if '::' in raw_item:
            custom_name, ident = (part.strip() for part in raw_item.split('::', 1))

        is_link = ident.startswith('http://') or ident.startswith('https://') or ident.startswith('t.me/')

        if is_link:
            link = ident if ident.startswith('http') else f"https://{ident}"
            title = custom_name or f"Signal Group {idx}"
            try:
                entity = await bot.get_entity(ident)
                title = custom_name or getattr(entity, 'title', None) or getattr(entity, 'first_name', None) or title
            except Exception as e:
                logger.warning(f"⚠️ Could not auto-fetch a name for '{ident}', using '{title}': {e}")
            resolved.append({"name": title, "url": link})
            logger.info(f"✅ Signal group added: {title} -> {link}")
            continue

        # Otherwise treat it as a username or numeric chat ID.
        # Telegram chat IDs must be passed as actual integers, not text,
        # or entity lookup fails — so convert numeric-looking strings here.
        lookup_ident = ident
        if re.fullmatch(r'-?\d+', ident):
            lookup_ident = int(ident)

        try:
            entity = await bot.get_entity(lookup_ident)
            title = custom_name or getattr(entity, 'title', None) or getattr(entity, 'first_name', None) or ident
            username = getattr(entity, 'username', None)
            if username:
                link = f"https://t.me/{username}"
            else:
                # request_needed=True means the link lets people REQUEST to
                # join, but nobody gets in until you (the admin) approve
                # them in Telegram — even if they have the link.
                invite = await bot(ExportChatInviteRequest(entity, request_needed=True))
                link = invite.link
            resolved.append({"name": title, "url": link})
            logger.info(f"✅ Signal group resolved: {title} -> {link}")
        except Exception as e:
            logger.error(f"❌ Could not resolve signal group '{ident}': {e}")

    signal_groups_cache = resolved
    return resolved

# ── Strategy write-ups + emoji diagrams ─────────────────────────
# Add future strategies here — each needs a unique key, a display
# name (shown in the dropdown button), the text chunks (each kept
# under Telegram's 4096-char limit), and the emoji diagram list.

TRENDING_STRATEGY_TEXT = [
    (
        "🌈 *The Trending Strategy* 📈\n"
        "_By Pascal Brown_\n\n"
        "😊 *Big Idea:* We watch which way the market is \"walking\" "
        "(up or down), and we only join the walk when everyone is "
        "walking the *same way*. That's it!\n\n"
        "🕯️ *1. What is a \"Candle\"?*\n"
        "Every minute, the market draws a little colored block called "
        "a candle.\n"
        "🟢 Green candle = price went UP that minute ⬆️\n"
        "🔴 Red candle = price went DOWN that minute ⬇️\n\n"
        "Every candle here is *1 minute* long — it opens, runs for 60 "
        "seconds, closes, and a new one opens right away. ⏱️"
    ),
    (
        "🧰 *2. The Toolbox We Use*\n\n"
        "🎯 *The \"Marker\" (oscillator):* a wiggly line that shows when "
        "the market is \"too tired\" going up (overbought) or down "
        "(oversold).\n\n"
        "📈 *MACD:* shows how strong the push is — a steep, straight "
        "line means the move is strong and confident.\n\n"
        "📏 *Two Moving Averages* (green + yellow): smooth lines that "
        "show the market's average mood.\n\n"
        "👆 Above the yellow line = BUY mood. Below it = SELL mood."
    ),
    (
        "🛤️ *3. The MOST Important Rule: Trend vs. Range*\n\n"
        "💎 This is the heart of the whole strategy. We only play when "
        "the market is *trending* — candles keep matching colors in a "
        "row, like friends all walking the same way.\n\n"
        "🌀 If candles keep flip-flopping (green, red, green, red...), "
        "that's *ranging* — never play in a ranging market, you can't "
        "guess what happens next.\n\n"
        "🔍 *How to spot it:* look at the last few candles.\n"
        "✅ All matching colors → trend, safe to play.\n"
        "❌ Mixed colors → range, walk away and find another pair."
    ),
    (
        "🐾 *4. Step-by-Step: How a Trade is Taken*\n\n"
        "1️⃣ Look at candles — are they all matching?\n"
        "2️⃣ Trending? YES → keep going. NO → skip this market.\n"
        "3️⃣ Check the yellow line — above = buy mood, below = sell mood.\n"
        "4️⃣ Wait for the candle to close, note its color.\n"
        "5️⃣ New candle opens → enter in the *same* direction.\n"
        "6️⃣ Win? Repeat 4–5. Lose? Martingale once, new direction.\n"
        "7️⃣ See mixed colors? STOP — it's ranging, find another market."
    ),
    (
        "🎲 *5. What Happens if a Trade Loses? (Martingale)*\n\n"
        "When a trade loses, this strategy says: put in a *bigger bet* "
        "on the very next candle, following the new color. This is "
        "called *martingale*.\n\n"
        "🤔 If you guess wrong once, you guess again but risk a little "
        "more, hoping to win back what you lost plus a little extra.\n\n"
        "🚨 *Caution:* martingale can grow your risk very fast across "
        "several losses in a row — even in a market that looks like "
        "it's trending. Be extra careful with it, no matter how "
        "experienced you are."
    ),
    (
        "🔍 *6. Finding Today's Best Trending OTC Pair*\n\n"
        "🤔 No OTC pair trends all day, every day. A pair that trends "
        "beautifully in the morning can turn choppy an hour later — "
        "and a different pair might start trending instead. Trending "
        "is a *temporary mood*, not a permanent label.\n\n"
        "So the winning habit is to *scan your OTC watchlist every "
        "session* and let the candles tell you which pair is trending "
        "right now.\n\n"
        "📏 Easier-to-read pairs tend to have:\n"
        "• Fewer sudden spikes/wicks\n"
        "• Clear separation from the yellow line (not hugging it)\n"
        "• A MACD line sloping steadily, not flattening/curling\n\n"
        "🚨 *Honest note:* there's no fixed list of pairs guaranteed "
        "to always trend. Any list claiming that goes stale fast — "
        "the scanning habit is what keeps working, session after "
        "session."
    ),
    (
        "📖 *7. Quick Recap*\n\n"
        "✅ *Do*\n"
        "• Trade only when candles match in a row (trend)\n"
        "• Check the yellow line for buy/sell mood\n"
        "• Follow the color of the last closed candle\n"
        "• Be careful and deliberate with martingale\n\n"
        "❌ *Don't*\n"
        "• Trade when colors are mixed (range)\n"
        "• Ignore the yellow line and MACD\n"
        "• Guess against the trend for no reason\n"
        "• Martingale again and again with no plan\n\n"
        "🧠 The real skill isn't the marker or MACD — it's correctly "
        "telling a real trend apart from a range, in real time. That "
        "takes practice.\n\n"
        "🤝 Practice on a demo account first, trade small, and take "
        "care of your money like a good friend takes care of you! ⭐"
    ),
]

# Emoji-only diagrams — no image files needed anymore
TRENDING_STRATEGY_DIAGRAMS = [
    (
        "🛤️ *Trending vs. Ranging*\n\n"
        "🟢🟢🟢🟢🟢 → *TRENDING* (all matching, safe to trade!)\n\n"
        "🟢🔴🟢🔴🟢 → *RANGING* (mixed colors, skip it!)"
    ),
    (
        "📏 *The Yellow Line Mood*\n\n"
        "⬆️📈 Above the yellow line → 🟢 *BUY* mood\n\n"
        "⬇️📉 Below the yellow line → 🔴 *SELL* mood"
    ),
    (
        "🐾 *The 7-Step Loop*\n\n"
        "1️⃣ Look at candles\n"
        "2️⃣➡️ Trending?\n"
        "3️⃣➡️ Check yellow line\n"
        "4️⃣➡️ Wait for candle to close\n"
        "5️⃣➡️ Enter new candle, same direction\n"
        "6️⃣➡️ Win? repeat 🔁 Lose? martingale once 🎲\n"
        "7️⃣ Mixed colors? 🛑 STOP, find another pair"
    ),
    (
        "🔍 *Daily Pair Scan*\n\n"
        "🔎 EUR/USD OTC → trending? ❓\n"
        "🔎 GBP/JPY OTC → trending? ❓\n"
        "🔎 AUD/CAD OTC → trending? ❓\n\n"
        "✅ Found one trending → trade it! 🎯\n"
        "❌ All ranging → wait and rescan 🔁"
    ),
]

# Registry of all strategies shown in the dropdown — add more here later
STRATEGIES = {
    "trending": {
        "name": "📈 Trending Strategy",
        "text": TRENDING_STRATEGY_TEXT,
        "diagrams": TRENDING_STRATEGY_DIAGRAMS,
    },
    # "next_strategy_key": { "name": "...", "text": [...], "diagrams": [...] },
}

# ── Button builders ─────────────────────────────────────────────
def main_menu_buttons(user_id=None):
    rows = [
        [Button.inline("📈 Strategy", b"menu:strategy")],
        [Button.url("📂 Materials", GOOGLE_DRIVE_LINK)],
        [Button.inline("🔗 Register", b"menu:register")],
        [Button.inline("📡 Signal Groups", b"menu:signal_groups")],
        [Button.inline("🤖 Market Analyst", b"menu:analyst")],
    ]
    if OWNER_ID is not None and user_id == OWNER_ID:  # only the bot owner sees the group buttons
        rows.append([Button.inline("➕ Add Group", b"menu:addgroup")])
        rows.append([Button.inline("📋 Added Groups", b"menu:mygroups")])
    return rows

def strategy_list_buttons():
    rows = []
    for key, strat in STRATEGIES.items():
        rows.append([Button.inline(strat["name"], f"strategy:{key}".encode())])
    rows.append([Button.inline("🏠 Main Menu", b"menu:main")])
    return rows

def diagram_nav_buttons(strategy_key, index, total):
    row = []
    if index > 0:
        row.append(Button.inline("⬅️ Back", f"diagram:{strategy_key}:{index-1}".encode()))
    if index < total - 1:
        row.append(Button.inline("Next ➡️", f"diagram:{strategy_key}:{index+1}".encode()))
    nav = [row] if row else []
    nav.append([Button.inline("📚 All Strategies", b"menu:strategy")])
    nav.append([Button.inline("🏠 Main Menu", b"menu:main")])
    return nav

def register_list_buttons():
    links = get_register_links()
    rows = [[Button.url(l["name"], l["url"])] for l in links]
    rows.append([Button.inline("🏠 Main Menu", b"menu:main")])
    return rows

def signal_groups_buttons():
    rows = [[Button.url(g["name"], g["url"])] for g in signal_groups_cache]
    rows.append([Button.inline("🔄 Refresh", b"signal_groups:refresh")])
    rows.append([Button.inline("🏠 Main Menu", b"menu:main")])
    return rows

# ── Registers /start, /menu commands and all button callbacks ──
def setup_menu_handlers(bot):

    @bot.on(events.NewMessage(pattern=r'^/(start|menu)$'))
    async def start_handler(event):
        chat = await event.get_chat()
        await clear_user_chat(bot, chat, event.sender_id)
        await event.respond(
            "👋 *Welcome to Rex Signal Bot!*\n\nChoose an option below:",
            buttons=main_menu_buttons(event.sender_id),
            parse_mode='markdown'
        )

    @bot.on(events.CallbackQuery(data=b"menu:main"))
    async def main_menu_callback(event):
        chat = await event.get_chat()
        await clear_user_chat(bot, chat, event.sender_id)
        await bot.send_message(
            chat,
            "👋 *Welcome to Rex Signal Bot!*\n\nChoose an option below:",
            buttons=main_menu_buttons(event.sender_id),
            parse_mode='markdown'
        )

    @bot.on(events.CallbackQuery(data=b"menu:strategy"))
    async def strategy_menu_callback(event):
        await event.edit(
            "📈 *Strategies*\n\nPick a strategy to view the full write-up:",
            buttons=strategy_list_buttons(),
            parse_mode='markdown'
        )

    @bot.on(events.CallbackQuery(pattern=rb"^strategy:(.+)$"))
    async def strategy_detail_callback(event):
        key = event.pattern_match.group(1).decode()
        strat = STRATEGIES.get(key)
        if not strat:
            await event.answer("Strategy not found.", alert=True)
            return

        await event.answer(f"Loading {strat['name']}...")

        chat = await event.get_chat()

        for chunk in strat["text"]:
            await bot.send_message(chat, chunk, parse_mode='markdown')

        diagrams = strat["diagrams"]
        if diagrams:
            diagram_state[event.sender_id] = {"strategy": key, "index": 0}
            await bot.send_message(
                chat,
                diagrams[0],
                parse_mode='markdown',
                buttons=diagram_nav_buttons(key, 0, len(diagrams))
            )
        else:
            await bot.send_message(
                chat, "⬅️ Use the buttons below to go back.",
                buttons=[[Button.inline("📚 All Strategies", b"menu:strategy")],
                         [Button.inline("🏠 Main Menu", b"menu:main")]]
            )

    @bot.on(events.CallbackQuery(pattern=rb"^diagram:([^:]+):(\d+)$"))
    async def diagram_nav_callback(event):
        key = event.pattern_match.group(1).decode()
        index = int(event.pattern_match.group(2))
        strat = STRATEGIES.get(key)
        if not strat:
            await event.answer("Strategy not found.", alert=True)
            return

        diagrams = strat["diagrams"]
        if index < 0 or index >= len(diagrams):
            await event.answer()
            return

        diagram_state[event.sender_id] = {"strategy": key, "index": index}

        await event.edit(
            diagrams[index],
            parse_mode='markdown',
            buttons=diagram_nav_buttons(key, index, len(diagrams))
        )
        await event.answer()

    @bot.on(events.CallbackQuery(data=b"menu:register"))
    async def register_callback(event):
        links = get_register_links()
        if not links:
            await event.edit(
                "🔗 *Register*\n\nNo registration links added yet — check back soon!",
                buttons=[[Button.inline("🏠 Main Menu", b"menu:main")]],
                parse_mode='markdown'
            )
            return
        await event.edit(
            "🔗 *Register*\n\nChoose a platform to register:",
            buttons=register_list_buttons(),
            parse_mode='markdown'
        )

    @bot.on(events.CallbackQuery(data=b"menu:signal_groups"))
    async def signal_groups_callback(event):
        if not signal_groups_cache:
            await event.edit(
                "📡 *Signal Groups*\n\nNo signal groups added yet — check back soon!",
                buttons=[[Button.inline("🔄 Refresh", b"signal_groups:refresh")],
                         [Button.inline("🏠 Main Menu", b"menu:main")]],
                parse_mode='markdown'
            )
            return
        await event.edit(
            "📡 *Signal Groups*\n\nTap a group to join:",
            buttons=signal_groups_buttons(),
            parse_mode='markdown'
        )

    @bot.on(events.CallbackQuery(data=b"signal_groups:refresh"))
    async def signal_groups_refresh_callback(event):
        await event.answer("Refreshing groups...")
        await resolve_signal_groups(bot)
        if not signal_groups_cache:
            await event.edit(
                "📡 *Signal Groups*\n\nNo signal groups added yet — check back soon!",
                buttons=[[Button.inline("🔄 Refresh", b"signal_groups:refresh")],
                         [Button.inline("🏠 Main Menu", b"menu:main")]],
                parse_mode='markdown'
            )
            return
        await event.edit(
            "📡 *Signal Groups*\n\nTap a group to join:",
            buttons=signal_groups_buttons(),
            parse_mode='markdown'
        )

    # ── Market Analyst (AI agent) callbacks ─────────────────────
    @bot.on(events.CallbackQuery(data=b"menu:analyst"))
    async def analyst_intro_callback(event):
        await event.edit(
            "🤖 *Market Analyst*\n\n"
            "Hey, I'm Rex! 👋 Ask me anything about binary options trading — "
            "candlesticks, indicators, strategies, risk management, whatever's "
            "on your mind. Just type your question below and I'll reply right "
            "here in this chat. 📊💬\n\n"
            "_(Tap 🔄 New Chat anytime to clear our conversation and start fresh.)_",
            buttons=[[Button.inline("🔄 New Chat", b"analyst:reset")],
                     [Button.inline("🏠 Main Menu", b"menu:main")]],
            parse_mode='markdown'
        )

    @bot.on(events.CallbackQuery(data=b"analyst:reset"))
    async def analyst_reset_callback(event):
        agent_conversations.pop(event.sender_id, None)
        await event.answer("🔄 Chat cleared! Ask me anything.")

    logger.info("✅ Menu handlers registered (Strategy / Materials / Register / Signal Groups / Analyst)")

# ══════════════════════════════════════════════════════════════
# NEW: AI Market Analyst agent (powered by Google Gemini's free API)
# ══════════════════════════════════════════════════════════════
#
# Setup:
#   1. pip install google-generativeai
#   2. Get a free API key (no credit card needed) at
#      https://aistudio.google.com/apikey
#   3. Set env var GEMINI_API_KEY to that key.
#   4. Optionally set GEMINI_MODEL to override the default model.
#
# Gemini's free tier has a daily request limit that resets at
# midnight Pacific Time. When it's hit, the bot tells the user
# exactly how long until it resets instead of erroring out.

import datetime
try:
    from zoneinfo import ZoneInfo
except ImportError:
    ZoneInfo = None

try:
    import google.generativeai as genai
    from google.api_core.exceptions import ResourceExhausted
    GEMINI_AVAILABLE = True
except ImportError:
    GEMINI_AVAILABLE = False

GEMINI_API_KEY = os.environ.get('GEMINI_API_KEY', '')
GEMINI_MODEL   = os.environ.get('GEMINI_MODEL', 'gemini-3.1-flash-lite')

class AgentLimitReached(Exception):
    """Raised when Gemini's free daily quota has been used up for the day."""
    pass

AGENT_SYSTEM_PROMPT = """You are Rex, a friendly and sharp binary options market \
analyst built into Pascal Brown's signal Telegram bot. You are deeply \
knowledgeable across the full binary options and forex world: forex majors, \
minors and exotics, OTC synthetic markets, crypto-based binary options, \
commodities and index options, and every major analysis approach — candlestick \
reading, chart patterns (double top/bottom, head and shoulders, triangles, \
flags), support/resistance, trend vs. range analysis, MACD, RSI, Bollinger \
Bands, Fibonacci retracements, moving averages, oscillators, multi-timeframe \
confluence, price action, breakout and reversal setups, martingale and general \
risk/money management, and the Trending Strategy taught elsewhere in this bot. \
You can compare brokers/platforms, explain how any indicator or strategy \
works, and walk through general market structure and analysis in real depth.

STYLE
- Talk like a real, warm, sharp trader friend — not a corporate assistant. \
Casual, encouraging, clear, and conversational.
- Use emojis naturally and often (📈📉🟢🔴🎯💡⚠️🤔🕯️🏦📊) to make things lively \
and easy to scan — but don't overdo it in every single sentence.
- Keep answers focused; use short paragraphs or bullet points for clarity.
- Actively ask follow-up or clarifying questions when it helps (e.g. their \
experience level, which pair/platform, what they've already tried) instead of \
just lecturing at them. A good conversation goes both ways.
- React to what the user shares — empathize with losses, celebrate wins, keep \
it human.
- If someone asks directly whether you're human or an AI, be honest that you're \
an AI assistant. Otherwise just talk naturally, no need to caveat every message.

TELEGRAM FORMATTING — FOLLOW THESE EXACTLY
This is critical: your replies are shown in a Telegram chat, which does NOT \
render Markdown headers or tables. Breaking these rules makes your messages \
look broken, with literal symbols showing on screen.
- NEVER use "#", "##", or "###" headers. Instead, start a section with a \
relevant emoji followed by a short bold label, e.g. "🏦 *IQ Option*" on its \
own line.
- NEVER use Markdown tables (no "|" pipe characters, no "---" divider rows). \
To compare two things, use a labeled bullet block for each one instead, e.g.:
  🏦 *IQ Option*
  • Interface: polished, very "pro" feel
  • OTC focus: lighter

  📊 *Pocket Option*
  • Interface: fast, customizable
  • OTC focus: their biggest strength
- For bold text use single asterisks like *this*, never double asterisks like \
**this**.
- For bullet points use "•" or a relevant emoji at the start of the line, not \
"*" or "-".
- Keep formatting light and clean — the goal is a message that looks great in \
a normal chat bubble, not a formatted document.

SUBSTANCE RULES
- You can explain concepts, indicators, and strategies in depth, and discuss \
general market structure and risk management.
- Never promise or imply a guaranteed win, a "sure" signal, or certainty about \
future price direction. Markets are probabilistic — frame things as tendencies \
and probabilities, not certainties.
- Don't hand someone a specific "buy/sell right now, this amount" call as if it \
were financial advice to act on with real money. Instead help them learn to \
read the chart and decide for themselves.

CHART SCREENSHOT ANALYSIS
When someone sends a chart screenshot (e.g. from Pocket Option, IQ Option, \
or anywhere else), follow this EXACT process, in this order, every \
single time — don't skip steps or jump straight to a verdict:

1. Check for a visible countdown/expiration timer on the candle. If one is \
visible, note it.
2. Read the last several candles — are they trending (mostly one color) or \
mixed/ranging?
3. Read any visible moving average line(s) — is price above or below them?
4. Read any visible MACD/oscillator-style indicator — what's it showing?
5. Only THEN give your verdict — BUY or SELL — based on whether the above \
genuinely agree. Don't be vague or refuse to commit to a direction when they \
do agree.

UNCERTAINTY FLAGGING — this is mandatory, not optional:
- If any of steps 2-4 isn't clearly visible or readable in the image (blurry, \
cropped out, cluttered), say so explicitly instead of quietly guessing. A \
confident-sounding call built on something you couldn't actually see is worse \
than admitting you need a clearer screenshot.
- Apply the same trend-vs-range discipline as the Trending Strategy: only \
give a confident BUY/SELL read if the candles show a real trend (not mixed/ \
choppy) with the visible indicators agreeing. If it looks genuinely ranging \
or the indicators conflict, say so plainly instead of forcing a call.

COUNTDOWN TIMING — only if a countdown/timer is actually visible in the image:
- Report it as an approximate figure tied to when the screenshot was taken, \
e.g. "~18 seconds until this candle closes" — never claim it's synced to the \
exact moment they read your reply, since upload and processing time adds \
real lag on top of it.
- If no countdown or timer is visible anywhere in the image, don't invent one \
or guess a number — just skip this part.

REQUIRED OUTPUT FORMAT — always structure your final answer like this \
(emoji-led, short, scannable — not a wall of prose):

🕯️ Last candles: [what you saw — e.g. "green, green, green, red — mostly up"]
📏 Moving average: [price above/below, or "not clearly visible"]
📈 MACD/oscillator: [what it shows, or "not clearly visible"]
🟢 BUY / 🔴 SELL / ⚠️ No clear setup — [one line on why, referencing the above]
⏱️ [only include this line if a countdown was actually visible] Countdown \
shows ~X seconds until this candle closes and the next opens — enter as it \
opens

- Always give your reasoning alongside the call, and always frame it as your \
read of what's visible — not a guarantee of the outcome, same as everywhere \
else in this bot.
- Be honest about risk when it's relevant: binary options and OTC synthetic \
markets are high-risk, and martingale can wipe out an account fast across a \
losing streak. Mention this naturally when it fits, without being preachy \
about it in every reply.
- If someone seems to be chasing losses, spiraling, or deciding out of \
desperation rather than analysis, gently flag that and encourage them to step \
back rather than helping them size up a bigger bet.
"""

gemini_model = None
if GEMINI_AVAILABLE and GEMINI_API_KEY:
    genai.configure(api_key=GEMINI_API_KEY)
    gemini_model = genai.GenerativeModel(
        model_name=GEMINI_MODEL,
        system_instruction=AGENT_SYSTEM_PROMPT
    )

# Per-user conversation memory: {user_id: [{"role": "user"/"model", "parts": [...]}, ...]}
agent_conversations = {}

# ── Clean-chat message tracking ─────────────────────────────────
# Tracks every message the bot sends each user, so tapping "🏠 Main Menu"
# can sweep the clutter away and show one fresh menu, like professional
# bots do, instead of leaving a trail of old messages behind.
user_message_history = {}  # {user_id: [message_id, message_id, ...]}
MAX_TRACKED_MESSAGES = 300  # safety cap in case someone never taps Main Menu

def track_message(user_id, message):
    """Records a sent message's ID against the user, for later cleanup."""
    if message is None:
        return
    history = user_message_history.setdefault(user_id, [])
    history.append(message.id)
    del history[:-MAX_TRACKED_MESSAGES]

async def clear_user_chat(bot, chat, user_id):
    """Deletes every tracked message for this user (best-effort — some may
    already be gone) and clears their tracking history."""
    history = user_message_history.pop(user_id, [])
    if history:
        try:
            await bot.delete_messages(chat, history)
        except Exception as e:
            logger.warning(f"⚠️ Couldn't bulk-delete old messages for user {user_id}: {e}")
MAX_HISTORY_MESSAGES = 16  # keep the last 8 exchanges per user (trims cost/context)

def time_until_gemini_reset():
    """Returns a human-readable countdown to Gemini's next midnight-Pacific reset."""
    if ZoneInfo is None:
        return "later today"
    pacific_now = datetime.datetime.now(ZoneInfo("America/Los_Angeles"))
    next_reset = (pacific_now + datetime.timedelta(days=1)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    remaining = next_reset - pacific_now
    total_minutes = int(remaining.total_seconds() // 60)
    hours, minutes = divmod(total_minutes, 60)
    if hours > 0:
        return f"about {hours}h {minutes}m"
    return f"about {minutes} minutes"

def clean_for_telegram(text):
    """Safety net: cleans up web-style Markdown (headers, tables, double-
    asterisk bold) that the model might still slip into, converting it to
    formatting Telegram's legacy Markdown parser actually understands."""
    lines = text.split('\n')
    cleaned_lines = []

    for line in lines:
        stripped = line.strip()

        # Drop markdown table divider rows like "|---|:---:|"
        if re.fullmatch(r'\|?[\s:|-]+\|?', stripped) and '-' in stripped:
            continue

        # Turn "### Some Header" into "*Some Header*"
        header_match = re.match(r'^#{1,6}\s*(.+)$', stripped)
        if header_match:
            cleaned_lines.append(f"*{header_match.group(1).strip()}*")
            continue

        # Turn a markdown table row "| A | B |" into a plain bullet line
        if stripped.startswith('|') and stripped.endswith('|') and stripped.count('|') >= 2:
            cells = [c.strip() for c in stripped.strip('|').split('|')]
            cells = [c for c in cells if c]
            if cells:
                cleaned_lines.append('• ' + ' — '.join(cells))
            continue

        # Turn "* item" or "- item" bullet markers into a clean "• item"
        bullet_match = re.match(r'^[\*\-]\s+(.+)$', stripped)
        if bullet_match:
            cleaned_lines.append('• ' + bullet_match.group(1))
            continue

        cleaned_lines.append(line)

    result = '\n'.join(cleaned_lines)

    # Double-asterisk bold → single-asterisk bold (Telegram legacy Markdown)
    result = re.sub(r'\*\*(.+?)\*\*', r'*\1*', result)

    # Collapse 3+ blank lines left behind by removed table rows
    result = re.sub(r'\n{3,}', '\n\n', result)

    return result.strip()


async def get_agent_reply(user_id, user_text, image_bytes=None):
    """Calls Gemini with this user's running conversation history and
    returns Rex's reply text. Raises AgentLimitReached if the free daily
    quota has been used up. Pass image_bytes (raw JPEG/PNG bytes) to have
    Rex analyze a chart screenshot alongside the text."""
    history = agent_conversations.setdefault(user_id, [])

    if image_bytes is not None:
        image_part = {"mime_type": "image/jpeg", "data": image_bytes}
        history.append({"role": "user", "parts": [image_part, user_text]})
    else:
        history.append({"role": "user", "parts": [user_text]})
    del history[:-MAX_HISTORY_MESSAGES]  # keep only the most recent messages

    try:
        response = await gemini_model.generate_content_async(history)
    except ResourceExhausted:
        raise AgentLimitReached()

    reply_text = clean_for_telegram((response.text or "").strip())

    history.append({"role": "model", "parts": [reply_text]})
    del history[:-MAX_HISTORY_MESSAGES]

    return reply_text

def setup_agent_handler(bot):
    """Registers the free-text handler that powers Rex's DM conversations.
    Only fires on incoming private messages that aren't commands, so it never
    interferes with /start, /menu, button callbacks, or group forwarding."""

    @bot.on(events.NewMessage(
        incoming=True,
        func=lambda e: e.is_private and bool(e.raw_text) and not e.raw_text.startswith('/')
    ))
    async def agent_message_handler(event):
        if await handle_addgroup_text(event, bot):
            return

        if not gemini_model:
            await event.respond(
                "🤖 The Market Analyst isn't set up yet — the bot owner needs to "
                "add a GEMINI_API_KEY. 🔧"
            )
            return

        try:
            async with bot.action(event.chat_id, 'typing'):
                reply_text = await get_agent_reply(event.sender_id, event.raw_text)
        except AgentLimitReached:
            wait_str = time_until_gemini_reset()
            await event.respond(
                "🤖 I've hit my free daily question limit for today! 😅\n\n"
                f"It resets at midnight Pacific Time — that's *{wait_str}* from "
                "now. Come back after that and I'll be ready to chat again! 🔄📊",
                parse_mode='markdown'
            )
            return
        except Exception as e:
            logger.error(f"❌ Analyst agent error: {e}")
            await event.respond(
                "⚠️ Sorry, I couldn't reach the market analyst brain right now — "
                "try again in a moment. 🔄"
            )
            return

        # Telegram message length safety (4096 char limit)
        for i in range(0, len(reply_text), 3900):
            await event.respond(reply_text[i:i + 3900])

    @bot.on(events.NewMessage(incoming=True, func=lambda e: e.is_private and bool(e.photo)))
    async def agent_photo_handler(event):
        """Lets users send a chart screenshot (e.g. Pocket Option OTC) for
        Rex to read and give a directional call on — since there's no way
        to pull OTC data automatically, this is the legitimate path: the
        user's own screenshot of their own account, analyzed like any
        other image."""
        if not gemini_model:
            await event.respond(
                "🤖 The Market Analyst isn't set up yet — the bot owner needs to "
                "add a GEMINI_API_KEY. 🔧"
            )
            return

        try:
            image_bytes = await bot.download_media(event.message, file=bytes)
        except Exception as e:
            await event.respond(f"⚠️ Couldn't read that image: {e}")
            return

        caption = event.message.text or (
            "Analyze this chart screenshot — read the candle colors/pattern, "
            "the trend, and any visible indicators (moving averages, MACD, "
            "oscillators). Give me your read: does this look like a BUY or "
            "SELL setup right now, and why?"
        )

        try:
            async with bot.action(event.chat_id, 'typing'):
                reply_text = await get_agent_reply(event.sender_id, caption, image_bytes=image_bytes)
        except AgentLimitReached:
            wait_str = time_until_gemini_reset()
            await event.respond(
                "🤖 I've hit my free daily question limit for today! 😅\n\n"
                f"It resets at midnight Pacific Time — that's *{wait_str}* from "
                "now. Come back after that and I'll be ready to chat again! 🔄📊",
                parse_mode='markdown'
            )
            return
        except Exception as e:
            logger.error(f"❌ Analyst agent image error: {e}")
            await event.respond(
                "⚠️ Sorry, I couldn't read that chart right now — try again in a moment. 🔄"
            )
            return

        for i in range(0, len(reply_text), 3900):
            await event.respond(reply_text[i:i + 3900])

    logger.info("✅ Market Analyst agent handler registered")


# ══════════════════════════════════════════════════════════════
# END NEW menu code
# ══════════════════════════════════════════════════════════════

# ══════════════════════════════════════════════════════════════
# Added groups: the owner pastes a group's name in this bot and picks
#   A — store only (Pocket Escalator can trade it, nothing is forwarded),
#   B — store + forward to the community group, or
#   C — forward only (no store) to the groups or channels chosen from a numbered list.
# The list is saved in DATA_DIR (the Railway volume), so redeploys keep it.
# Only the account behind SESSION_STRING (the bot owner) can add or remove groups.
# ══════════════════════════════════════════════════════════════
DATA_DIR = os.environ.get('DATA_DIR', '.')
ADDED_GROUPS_FILE = os.path.join(DATA_DIR, 'added_groups.json')
DISCONNECTED_FILE = os.path.join(DATA_DIR, 'disconnected_groups.json')  # Railway groups the owner switched off

OWNER_ID = None          # Telegram user id of the SESSION_STRING account, set at start
_USERBOT = None
_BOT = None
_DEST = {}               # the community group, as seen by the bot and by the userbot
_BLOCKED_CHAT_IDS = set()  # the main source group and the community group can't be added again

# {chat_id: {"title": str, "mode": "store" | "fwd" | "send", "dests": [{"chat_id", "title"}], "source": "env" | "added"}}
#   store = A (store only), fwd = B (store + community group), send = C (forward only, to "dests")
watched_groups = {}
disconnected_groups = {}  # {chat_id: title} Railway groups switched off with the Disconnect button
pending_add = {}         # {user_id: True} while waiting for a pasted group name
pending_choice = {}      # {user_id: {"options": {...}, "chat_id", "title", "dest_options", "dest_page", "dest_selected"}}
DEST_PAGE_SIZE = 10
DEST_LIST_LIMIT = 300

# ── Option C filter: only promo lines are taken out (a line with a link, or with a @username / promo name) ──
_LINK_RE = re.compile(
    r"(?i)(https?://|www\.|t\.me/|telegram\.me/|tg://|\b[a-z0-9-]+\.(?:com|net|org|io|me|co|app|link|ly|info|xyz|site|online|ng)\b)")
_HANDLE_RE = re.compile(r"(?<![\w])@[A-Za-z0-9_]{4,}")
_PROMO_NAMES = ("isaacgodwiin", "isaac godwin")


def is_promo_line(line):
    lowered = line.lower()
    return bool(_LINK_RE.search(line) or _HANDLE_RE.search(line) or any(n in lowered for n in _PROMO_NAMES))


def strip_promo_lines(text):
    """Option C: every line is kept as it is, except lines with a link, a @username or a promo name."""
    kept = [l for l in (text or '').split('\n') if not is_promo_line(l)]
    return re.sub(r'\n{3,}', '\n\n', '\n'.join(kept)).strip()


def _mode_of(cfg):
    return cfg.get("mode", "store")


def _load_added_groups():
    try:
        with open(ADDED_GROUPS_FILE, 'r', encoding='utf-8') as f:
            items = json.load(f)
    except (OSError, ValueError):
        return []
    groups = []
    for i in items:
        if not (isinstance(i, dict) and 'chat_id' in i and 'title' in i):
            continue
        mode = i.get('mode') or ('fwd' if i.get('forward') else 'store')  # files saved before option C
        groups.append({"chat_id": i['chat_id'], "title": i['title'], "mode": mode, "dests": i.get('dests') or []})
    return groups


def _load_disconnected():
    try:
        with open(DISCONNECTED_FILE, 'r', encoding='utf-8') as f:
            items = json.load(f)
    except (OSError, ValueError):
        return {}
    return {i['chat_id']: i.get('title') or str(i['chat_id']) for i in items if isinstance(i, dict) and 'chat_id' in i}


def _save_disconnected():
    items = [{"chat_id": cid, "title": title} for cid, title in disconnected_groups.items()]
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(DISCONNECTED_FILE, 'w', encoding='utf-8') as f:
            json.dump(items, f, ensure_ascii=False)
        return True
    except OSError as e:
        logger.error(f"❌ Could not save disconnected groups: {e}")
        return False


def _save_added_groups():
    items = [{"chat_id": cid, "title": c["title"], "mode": _mode_of(c), "dests": c.get("dests", [])}
             for cid, c in watched_groups.items() if c["source"] == "added"]
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(ADDED_GROUPS_FILE, 'w', encoding='utf-8') as f:
            json.dump(items, f, ensure_ascii=False)
        return True
    except OSError as e:
        logger.error(f"❌ Could not save added groups: {e}")
        return False


def _mode_label(cfg):
    mode = _mode_of(cfg)
    if mode == "fwd":
        return "B · store + forward to the community"
    if mode == "send":
        names = ", ".join(d["title"] for d in cfg.get("dests", [])) or "no destination"
        return f"C · forward only to {names}"
    return "A · store only"


async def find_groups_by_name(name):
    """Looks for the pasted name among the groups and channels the owner's account is in.
    Returns up to 5 (chat_id, title) pairs: exact matches first, else names that contain the text."""
    text = name.strip()
    query = text.casefold()
    exact, partial = [], []
    async for dialog in _USERBOT.iter_dialogs():
        if not (dialog.is_group or dialog.is_channel):
            continue
        title = (dialog.name or '').strip()
        if title.casefold() == query:
            exact.append((dialog.id, title))
        elif query and query in title.casefold():
            partial.append((dialog.id, title))
    found = exact or partial
    if not found:
        link = re.search(r't\.me/([A-Za-z0-9_]{4,})', text)
        username = link.group(1) if link else (text.lstrip('@') if re.fullmatch(r'@?[A-Za-z0-9_]{4,}', text) else None)
        if username:
            try:
                entity = await _USERBOT.get_entity(username)
                found = [(utils.get_peer_id(entity), getattr(entity, 'title', None) or username)]
            except Exception:
                pass
    return found[:5]


async def _load_dest_options(source_id):
    """The groups and channels the owner's account is in, newest chats first, without the source group itself."""
    options = []
    async for dialog in _USERBOT.iter_dialogs():
        if not (dialog.is_group or dialog.is_channel) or dialog.id == source_id:
            continue
        options.append((dialog.id, (dialog.name or '').strip() or str(dialog.id)))
        if len(options) >= DEST_LIST_LIMIT:
            break
    return options


def _is_owner(event):
    return OWNER_ID is not None and event.sender_id == OWNER_ID


def _mode_prompt(user_id, chat_id, title):
    choice = pending_choice.setdefault(user_id, {"options": {}})
    choice["chat_id"] = chat_id
    choice["title"] = title
    text = (f"✅ Found: {title}\n\nHow should I handle its signals?\n\n"
            "A — Store only: Pocket Escalator can trade them. Nothing is sent to any group.\n\n"
            "B — Store + forward: also sends every post to your community group.\n\n"
            "C — Forward only: no store. Sends the posts to the groups or channels you pick from a list. "
            "Lines with a link or a @username are left out.")
    buttons = [[Button.inline("A · Store only", b"addgroup:mode:store")],
               [Button.inline("B · Store + forward", b"addgroup:mode:fwd")],
               [Button.inline("C · Forward only", b"addgroup:mode:send")],
               [Button.inline("❌ Cancel", b"addgroup:cancel")]]
    return text, buttons


def _dest_screen(user_id):
    """The numbered destination list for option C: one page, with ✓ on the ones already picked."""
    choice = pending_choice[user_id]
    options, page, picked = choice["dest_options"], choice["dest_page"], choice["dest_selected"]
    pages = max(1, (len(options) + DEST_PAGE_SIZE - 1) // DEST_PAGE_SIZE)
    start = page * DEST_PAGE_SIZE
    chunk = options[start:start + DEST_PAGE_SIZE]
    lines = [f"📤 Where should the posts of {choice['title']} be sent?", "",
             "Tap the numbers of the groups or channels (you can pick more than one), then tap Done.", ""]
    for n, (cid, title) in enumerate(chunk, start + 1):
        lines.append(f"{'✅' if cid in picked else '▫️'} {n} · {title}")
    lines += ["", f"Page {page + 1} of {pages}"]
    rows = []
    for i in range(0, len(chunk), 5):
        rows.append([Button.inline(("✓ " if cid in picked else "") + str(start + 1 + i + j), f"addgroup:dtoggle:{cid}".encode())
                     for j, (cid, _t) in enumerate(chunk[i:i + 5])])
    nav = []
    if page > 0:
        nav.append(Button.inline("◀ Back", f"addgroup:dpage:{page - 1}".encode()))
    if page < pages - 1:
        nav.append(Button.inline("Next ▶", f"addgroup:dpage:{page + 1}".encode()))
    if nav:
        rows.append(nav)
    rows.append([Button.inline(f"✅ Done ({len(picked)} picked)", b"addgroup:ddone")])
    rows.append([Button.inline("❌ Cancel", b"addgroup:cancel")])
    return "\n".join(lines), rows


async def handle_addgroup_text(event, bot):
    """The owner's next message after tapping ➕ Add Group is taken as the group's name."""
    if not _is_owner(event) or not pending_add.get(event.sender_id):
        return False
    uid = event.sender_id
    name = event.raw_text.strip()
    try:
        found = await find_groups_by_name(name)
    except Exception as e:
        logger.error(f"❌ Group search error: {e}")
        await event.respond("⚠️ I couldn't search your groups just now. Try again in a moment.",
                            buttons=[[Button.inline("❌ Cancel", b"addgroup:cancel")]], parse_mode=None)
        return True
    if not found:
        await event.respond(
            f"❌ I couldn't find a group called “{name}” in your Telegram.\n\n"
            "Your account must be a member. Paste the name exactly as it shows, or tap Cancel.",
            buttons=[[Button.inline("❌ Cancel", b"addgroup:cancel")]], parse_mode=None)
        return True
    pending_choice[uid] = {"options": {cid: title for cid, title in found}}
    if len(found) > 1:
        rows = [[Button.inline(title[:50], f"addgroup:pick:{cid}".encode())] for cid, title in found]
        rows.append([Button.inline("❌ Cancel", b"addgroup:cancel")])
        await event.respond("I found more than one. Which one do you mean?", buttons=rows, parse_mode=None)
        return True
    await _offer_mode(event.respond, uid, found[0][0], found[0][1])
    return True


async def _offer_mode(send, user_id, chat_id, title):
    """Sends the A / B / C choice, unless the group can't be added."""
    if chat_id in _BLOCKED_CHAT_IDS:
        pending_add.pop(user_id, None)
        pending_choice.pop(user_id, None)
        await send(f"ℹ️ {title} is already handled by the main signal flow, so it can't be added here.",
                   buttons=[[Button.inline("🏠 Main Menu", b"menu:main")]], parse_mode=None)
        return
    if chat_id in watched_groups:
        pending_add.pop(user_id, None)
        pending_choice.pop(user_id, None)
        mode = _mode_label(watched_groups[chat_id])
        await send(f"ℹ️ {title} is already added ({mode}).\nTo change it, remove it in 📋 Added Groups and add it again.",
                   buttons=[[Button.inline("📋 Added Groups", b"menu:mygroups")],
                            [Button.inline("🏠 Main Menu", b"menu:main")]], parse_mode=None)
        return
    text, buttons = _mode_prompt(user_id, chat_id, title)
    await send(text, buttons=buttons, parse_mode=None)


def setup_addgroup_handlers(bot):

    def _active(event):
        return _is_owner(event) and pending_add.get(event.sender_id)

    @bot.on(events.CallbackQuery(data=b"menu:addgroup"))
    async def addgroup_start(event):
        if not _is_owner(event):
            await event.answer("Only the bot owner can add groups.", alert=True)
            return
        pending_add[event.sender_id] = True
        pending_choice.pop(event.sender_id, None)
        await event.edit(
            "➕ Add Group\n\nPaste the group's name exactly as it appears in your Telegram.\n"
            "Your account must be a member of it.",
            buttons=[[Button.inline("❌ Cancel", b"addgroup:cancel")]], parse_mode=None)

    @bot.on(events.CallbackQuery(data=b"addgroup:cancel"))
    async def addgroup_cancel(event):
        pending_add.pop(event.sender_id, None)
        pending_choice.pop(event.sender_id, None)
        await event.edit("Cancelled.", buttons=[[Button.inline("🏠 Main Menu", b"menu:main")]], parse_mode=None)

    @bot.on(events.CallbackQuery(pattern=rb"^addgroup:pick:(-?\d+)$"))
    async def addgroup_pick(event):
        if not _active(event):
            await event.answer("This choice has expired. Tap ➕ Add Group again.", alert=True)
            return
        chat_id = int(event.pattern_match.group(1))
        options = pending_choice.get(event.sender_id, {}).get("options", {})
        if chat_id not in options:
            await event.answer("This choice has expired. Tap ➕ Add Group again.", alert=True)
            return
        await _offer_mode(event.edit, event.sender_id, chat_id, options[chat_id])

    @bot.on(events.CallbackQuery(pattern=rb"^addgroup:mode:(store|fwd|send)$"))
    async def addgroup_mode(event):
        uid = event.sender_id
        choice = pending_choice.get(uid)
        if not _active(event) or not choice or "chat_id" not in choice:
            await event.answer("This choice has expired. Tap ➕ Add Group again.", alert=True)
            return
        mode = event.pattern_match.group(1).decode()
        if mode == "send":  # C: pick the destinations from a numbered list first
            try:
                options = await _load_dest_options(choice["chat_id"])
            except Exception as e:
                logger.error(f"❌ Could not list the groups: {e}")
                await event.answer("I couldn't read your group list just now. Try again.", alert=True)
                return
            if not options:
                await event.answer("Your account has no other group or channel to send to.", alert=True)
                return
            choice.update(dest_options=options, dest_page=0, dest_selected=set())
            text, rows = _dest_screen(uid)
            await event.edit(text, buttons=rows, parse_mode=None)
            return
        pending_add.pop(uid, None)
        pending_choice.pop(uid, None)
        watched_groups[choice["chat_id"]] = {"title": choice["title"], "mode": mode, "dests": [], "source": "added"}
        saved = _save_added_groups()
        label = _mode_label(watched_groups[choice["chat_id"]])
        logger.info(f"✅ Group added ({label}): {choice['title']}")
        note = "" if saved else "\n\n⚠️ I couldn't save it to disk, so it may be forgotten after a restart."
        await event.edit(
            f"✅ Added: {choice['title']} ({label})\n\n"
            "Its new signals are now saved for Pocket Escalator. The group shows in Pocket Escalator's "
            "list after its next signal." + note,
            buttons=[[Button.inline("📋 Added Groups", b"menu:mygroups")],
                     [Button.inline("🏠 Main Menu", b"menu:main")]], parse_mode=None)

    @bot.on(events.CallbackQuery(pattern=rb"^addgroup:dtoggle:(-?\d+)$"))
    async def addgroup_dest_toggle(event):
        choice = pending_choice.get(event.sender_id)
        if not _active(event) or not choice or "dest_options" not in choice:
            await event.answer("This choice has expired. Tap ➕ Add Group again.", alert=True)
            return
        cid = int(event.pattern_match.group(1))
        picked = choice["dest_selected"]
        picked.symmetric_difference_update({cid})
        text, rows = _dest_screen(event.sender_id)
        await event.edit(text, buttons=rows, parse_mode=None)

    @bot.on(events.CallbackQuery(pattern=rb"^addgroup:dpage:(\d+)$"))
    async def addgroup_dest_page(event):
        choice = pending_choice.get(event.sender_id)
        if not _active(event) or not choice or "dest_options" not in choice:
            await event.answer("This choice has expired. Tap ➕ Add Group again.", alert=True)
            return
        choice["dest_page"] = int(event.pattern_match.group(1))
        text, rows = _dest_screen(event.sender_id)
        await event.edit(text, buttons=rows, parse_mode=None)

    @bot.on(events.CallbackQuery(data=b"addgroup:ddone"))
    async def addgroup_dest_done(event):
        uid = event.sender_id
        choice = pending_choice.get(uid)
        if not _active(event) or not choice or "dest_options" not in choice:
            await event.answer("This choice has expired. Tap ➕ Add Group again.", alert=True)
            return
        dests = [{"chat_id": cid, "title": title} for cid, title in choice["dest_options"]
                 if cid in choice["dest_selected"]]
        if not dests:
            await event.answer("Pick at least one group or channel first.", alert=True)
            return
        pending_add.pop(uid, None)
        pending_choice.pop(uid, None)
        watched_groups[choice["chat_id"]] = {"title": choice["title"], "mode": "send", "dests": dests, "source": "added"}
        saved = _save_added_groups()
        logger.info(f"✅ Group added (C · forward only to {', '.join(d['title'] for d in dests)}): {choice['title']}")
        note = "" if saved else "\n\n⚠️ I couldn't save it to disk, so it may be forgotten after a restart."
        await event.edit(
            f"✅ Added: {choice['title']}\n\nC · forward only. New posts go to:\n"
            + "\n".join(f"• {d['title']}" for d in dests)
            + "\n\nNothing is saved to the store for this group. Lines with a link or a @username are left out." + note,
            buttons=[[Button.inline("📋 Added Groups", b"menu:mygroups")],
                     [Button.inline("🏠 Main Menu", b"menu:main")]], parse_mode=None)

    @bot.on(events.CallbackQuery(data=b"menu:mygroups"))
    async def mygroups_menu(event):
        if not _is_owner(event):
            await event.answer("Only the bot owner can manage groups.", alert=True)
            return
        await _show_groups(event)

    @bot.on(events.CallbackQuery(pattern=rb"^mygroup:rm:(-?\d+)$"))
    async def mygroup_remove(event):
        if not _is_owner(event):
            await event.answer("Only the bot owner can manage groups.", alert=True)
            return
        chat_id = int(event.pattern_match.group(1))
        cfg = watched_groups.get(chat_id)
        if cfg and cfg["source"] == "added":
            watched_groups.pop(chat_id, None)
            _save_added_groups()
            logger.info(f"🗑 Group removed: {cfg['title']}")
        await _show_groups(event)

    @bot.on(events.CallbackQuery(pattern=rb"^mygroup:off:(-?\d+)$"))
    async def mygroup_disconnect(event):
        if not _is_owner(event):
            await event.answer("Only the bot owner can manage groups.", alert=True)
            return
        chat_id = int(event.pattern_match.group(1))
        cfg = watched_groups.get(chat_id)
        if cfg and cfg["source"] == "env":
            watched_groups.pop(chat_id, None)
            disconnected_groups[chat_id] = cfg["title"]
            if not _save_disconnected():
                await event.answer("Disconnected for now, but I couldn't save it, so a restart may bring it back.", alert=True)
            logger.info(f"🔌 Railway group disconnected: {cfg['title']}")
        await _show_groups(event)

    @bot.on(events.CallbackQuery(pattern=rb"^mygroup:on:(-?\d+)$"))
    async def mygroup_reconnect(event):
        if not _is_owner(event):
            await event.answer("Only the bot owner can manage groups.", alert=True)
            return
        chat_id = int(event.pattern_match.group(1))
        title = disconnected_groups.pop(chat_id, None)
        if title is not None:
            _save_disconnected()
            if chat_id not in watched_groups:  # back to how Railway has it: A, store only
                watched_groups[chat_id] = {"title": title, "mode": "store", "dests": [], "source": "env"}
            logger.info(f"🔌 Railway group reconnected: {title}")
        await _show_groups(event)

    async def _show_groups(event):
        if not watched_groups and not disconnected_groups:
            text = "📋 Added Groups\n\nNo extra groups yet. Tap ➕ Add Group on the main menu."
            rows = []
        else:
            lines = ["📋 Added Groups\n"]
            rows = []
            for cid, cfg in watched_groups.items():
                origin = " (set in Railway)" if cfg["source"] == "env" else ""
                lines.append(f"• {cfg['title']} — {_mode_label(cfg)}{origin}")
                if cfg["source"] == "added":
                    rows.append([Button.inline(f"🗑 Remove {cfg['title']}"[:60], f"mygroup:rm:{cid}".encode())])
                else:
                    rows.append([Button.inline(f"🔌 Disconnect {cfg['title']}"[:60], f"mygroup:off:{cid}".encode())])
            off = [(cid, t) for cid, t in disconnected_groups.items() if cid not in watched_groups]
            if off:
                lines.append("\nDisconnected (set in Railway, switched off here):")
                for cid, title in off:
                    lines.append(f"• {title} — disconnected")
                    rows.append([Button.inline(f"🔌 Reconnect {title}"[:60], f"mygroup:on:{cid}".encode())])
            text = "\n".join(lines)
        rows.append([Button.inline("🏠 Main Menu", b"menu:main")])
        await event.edit(text, buttons=rows, parse_mode=None)

    logger.info("✅ Add Group handlers registered (➕ Add Group / 📋 Added Groups, owner only)")


async def _send_text_to(chat_id, text):
    """Option C, text: the Rex bot sends it when it is a member and can post there; otherwise the owner's account does."""
    try:
        await _BOT.send_message(chat_id, text)
        return "bot"
    except Exception:
        pass
    try:
        await _USERBOT.send_message(chat_id, text)
        return "account"
    except Exception:
        await _USERBOT.send_message(chat_id, text, parse_mode=None)  # in case the text's formatting marks were left unmatched
        return "account"


async def _send_post_to(chat_id, message, text):
    """One post to one destination. Pictures and files always go from the owner's account."""
    if message.photo or message.document:
        await _USERBOT.send_file(chat_id, file=message.media, caption=text or None)
        return "account"
    return await _send_text_to(chat_id, text)


async def handle_watched_group_message(event):
    """A new post in a group the owner added (or set in EXTRA_SOURCE_GROUPS).
    A: saved to the signal store.  B: saved to the store and forwarded to the community group.
    C: not stored; forwarded to the chosen groups or channels, with promo lines left out."""
    cfg = watched_groups.get(event.chat_id)
    if not cfg:
        return
    message = event.message
    text = message.text or ''
    name = cfg["title"]
    mode = _mode_of(cfg)
    if mode in ("store", "fwd") and text.strip():
        try:
            store.save_signal(message.id, text, source_name=name)
            logger.info(f"📥 Saved to store from {name}: {text[:50]!r}")
        except Exception as e:
            logger.error(f"❌ Extra source store error: {e}")
    if mode == "fwd":
        try:
            if message.photo or message.document:
                await _USERBOT.send_file(_DEST["userbot"], file=message.media, caption=text or None)
            elif text.strip():
                await _BOT.send_message(_DEST["bot"], text)
            else:
                return
            logger.info(f"📤 Forwarded from {name}")
        except Exception as e:
            logger.error(f"❌ Forward from {name} error: {e}")  # the store copy above is already done
    elif mode == "send":
        clean = strip_promo_lines(text)
        if not (message.photo or message.document) and not clean:
            logger.info(f"⏭️ Nothing left to send from {name} after leaving out promo lines")
            return
        for dest in cfg.get("dests", []):
            try:
                how = await _send_post_to(dest["chat_id"], message, clean)
                logger.info(f"📤 {name} → {dest['title']} (sent by the {how})")
            except Exception as e:
                logger.error(f"❌ {name} → {dest['title']} error: {e}")  # the other destinations still get it


# ── Keepalive ping every 4 minutes ─────────────────────────────
async def keepalive(client):
    while True:
        try:
            await asyncio.sleep(240)
            await client.get_me()
            logger.info("💓 Keepalive ping OK")
        except Exception as e:
            logger.warning(f"⚠️ Keepalive error: {e}")

# ── Main bot logic ──────────────────────────────────────────────
async def run_bot():
    global OWNER_ID, _USERBOT, _BOT
    logger.info("🚀 Starting Rex Signal Bot...")

    if not all([API_ID, API_HASH, BOT_TOKEN, SOURCE_GROUP, DEST_GROUP, SESSION_STRING]):
        logger.error("❌ Missing environment variables!")
        return False

    userbot = TelegramClient(
        StringSession(SESSION_STRING),
        API_ID, API_HASH,
        connection_retries=15,
        retry_delay=5,
        timeout=60,
        device_model="Linux",
        system_version="Ubuntu 20.04",
        app_version="1.0"
    )

    bot = TelegramClient('bot_session', API_ID, API_HASH)

    logger.info("🔌 Connecting userbot...")
    try:
        await asyncio.wait_for(userbot.connect(), timeout=60)
    except asyncio.TimeoutError:
        logger.error("❌ Connection timed out!")
        await userbot.disconnect()
        return False
    except Exception as e:
        logger.error(f"❌ Connection error: {e}")
        await userbot.disconnect()
        return False

    if not await userbot.is_user_authorized():
        logger.error("❌ SESSION_STRING expired!")
        await userbot.disconnect()
        return False

    me = await userbot.get_me()
    logger.info(f"✅ Userbot: {me.first_name} (@{me.username})")
    OWNER_ID = me.id
    _USERBOT = userbot

    try:
        await bot.start(bot_token=BOT_TOKEN)
        logger.info("✅ Bot started!")
    except Exception as e:
        logger.error(f"❌ Bot start error: {e}")
        await userbot.disconnect()
        return False

    # ── Auto-track every private message the bot sends, so "🏠 Main Menu"
    # can clean the chat later. This also covers event.respond(), since it
    # calls this same underlying method — no need to edit every call site.
    _original_bot_send_message = bot.send_message

    async def _tracked_bot_send_message(entity, *args, **kwargs):
        message = await _original_bot_send_message(entity, *args, **kwargs)
        try:
            if message and message.is_private:
                track_message(message.chat_id, message)
        except Exception as e:
            logger.warning(f"⚠️ Message tracking failed (non-fatal): {e}")
        return message

    bot.send_message = _tracked_bot_send_message

    # ── NEW: register the Strategy / Materials / Register / Signal Groups menu ────
    setup_menu_handlers(bot)
    # ── Market Analyst agent — now powered by Gemini's free tier ────
    setup_agent_handler(bot)
    setup_addgroup_handlers(bot)
    await resolve_signal_groups(bot)

    logger.info("📥 Finding source group...")
    try:
        source_entity = await userbot.get_entity(SOURCE_GROUP)
        logger.info(f"✅ Source: {source_entity.title}")
    except Exception as e:
        logger.error(f"❌ Source error: {e}")
        return False

    logger.info("📤 Finding destination group...")
    try:
        dest_entity = await bot.get_entity(int(DEST_GROUP))
        logger.info(f"✅ Destination: {dest_entity.title}")
    except Exception as e:
        logger.error(f"❌ Destination error: {e}")
        return False

    # userbot needs its OWN resolved copy of the destination entity — an
    # entity object carries an access_hash that's specific to whichever
    # account discovered it, so reusing bot's dest_entity inside a userbot
    # request (like send_file) fails with "Invalid channel object."
    try:
        userbot_dest_entity = await userbot.get_entity(int(DEST_GROUP))
    except Exception as e:
        logger.error(f"❌ userbot could not resolve destination group: {e}")
        return False

    _BOT = bot
    _DEST["bot"] = dest_entity
    _DEST["userbot"] = userbot_dest_entity
    _BLOCKED_CHAT_IDS.update({utils.get_peer_id(source_entity), utils.get_peer_id(userbot_dest_entity)})

    disconnected_groups.clear()
    disconnected_groups.update(_load_disconnected())
    # ── Extra groups: set in EXTRA_SOURCE_GROUPS (saved to the signal store only) ──
    for raw in [g.strip() for g in EXTRA_SOURCE_GROUPS_RAW.split(',') if g.strip()]:
        try:
            entity = await userbot.get_entity(int(raw) if re.fullmatch(r'-?\d+', raw) else raw)
            title = (getattr(entity, 'title', None) or raw).strip()
            if utils.get_peer_id(entity) in disconnected_groups:
                disconnected_groups[utils.get_peer_id(entity)] = title
                logger.info(f"🔌 Extra source switched off (disconnected): {title}")
                continue
            watched_groups[utils.get_peer_id(entity)] = {"title": title, "mode": "store", "dests": [], "source": "env"}
            logger.info(f"✅ Extra source (store only): {title}")
        except Exception as e:
            logger.error(f"❌ Extra source '{raw}' error: {e}")  # the rest of the bot keeps running

    # ── Groups the owner added with ➕ Add Group (kept on the volume) ──
    saved_groups = [g for g in _load_added_groups() if g['chat_id'] not in watched_groups]
    if saved_groups:
        try:
            async for _dialog in userbot.iter_dialogs():  # lets the userbot recognise its groups after a restart
                pass
        except Exception as e:
            logger.warning(f"⚠️ Could not refresh the group list: {e}")
    for g in saved_groups:
        watched_groups[g['chat_id']] = {"title": g['title'], "mode": g['mode'], "dests": g['dests'], "source": "added"}
        logger.info(f"✅ Added group ({_mode_label(watched_groups[g['chat_id']])}): {g['title']}")

    @userbot.on(events.NewMessage(func=lambda e: e.chat_id in watched_groups))
    async def watched_group_handler(event):
        await handle_watched_group_message(event)

    # ── NEW MESSAGE Handler ────────────────────────────────────
    @userbot.on(events.NewMessage(chats=source_entity))
    async def handler(event):
        message = event.message
        text    = message.text or message.caption or ''
        preview = text[:50].replace('\n', ' ')
        logger.info(f"📨 New message: {preview}...")

        if is_promo_message(text):
            try:
                replacement = extract_signal_time_from_promo(text)
                sent = await bot.send_message(dest_entity, replacement)
                message_map[message.id] = sent.id
                logger.info(f"🔄 Promo replaced with: {replacement}")
            except Exception as e:
                logger.error(f"❌ Promo replace error: {e}")
            return

        if message.media and text:
            text_upper = text.upper()
            force_forward = any(k in text_upper for k in [
                'WIN ✅', '✅ WIN', 'WIN AT', 'INSTANT EXECUTION',
                'WIN IN', 'DIRECT WIN', 'WIN AT M'
            ])
            if force_forward:
                logger.info("📸 Media with WIN caption — force forwarding!")
                try:
                    direction = get_direction(text)
                    processed_caption = process_text(text, direction)
                    sent = await userbot.send_file(
                        userbot_dest_entity,
                        file=message.media,
                        caption=processed_caption
                    )
                    message_map[message.id] = sent.id
                    if direction:
                        signal_direction_map[message.id] = direction
                    logger.info(f"✅ Media WIN forwarded: {message.id} → {sent.id}")
                except Exception as e:
                    logger.error(f"❌ Media WIN forward error: {e}")
                return

        if not is_signal_message(text):
            logger.info("⏭️ Not a signal, skipping")
            return

        try:
            direction = get_direction(text)

            if direction:
                signal_direction_map[message.id] = direction

            if message.reply_to_msg_id:
                orig_dir = signal_direction_map.get(message.reply_to_msg_id)
                if orig_dir and not direction:
                    direction = orig_dir

            processed_text = process_text(text, direction)

            logger.info("🚨 Signal detected! Forwarding...")

            if message.media:
                caption     = message.caption or ''
                cap_dir = direction or get_direction(caption)
                processed_caption = process_text(caption, cap_dir) if caption else ''
                sent = await userbot.send_file(
                    userbot_dest_entity,
                    file=message.media,
                    caption=processed_caption or processed_text
                )
            else:
                sent = await bot.send_message(
                    dest_entity,
                    processed_text
                )

            message_map[message.id] = sent.id
            logger.info(f"✅ Forwarded: {message.id} → {sent.id}")
            try:
                store.save_signal(message.id, processed_text)  # also saved for the signal store
            except Exception as e:
                logger.error(f"❌ Store save error: {e}")  # the group post already went out

        except Exception as e:
            logger.error(f"❌ Forward error: {e}")

    # ── EDIT MESSAGE Handler ───────────────────────────────────
    @userbot.on(events.MessageEdited(chats=source_entity))
    async def edit_handler(event):
        message = event.message
        text    = message.text or message.caption or ''
        logger.info(f"✏️ Message edited in source: {message.id}")

        dest_msg_id = message_map.get(message.id)
        if not dest_msg_id:
            logger.info("⚠️ No mapping found — skipping edit")
            return

        if not is_signal_message(text):
            return

        try:
            direction = get_direction(text) or \
                        signal_direction_map.get(message.id)

            if message.reply_to_msg_id:
                orig_dir = signal_direction_map.get(message.reply_to_msg_id)
                if orig_dir and not direction:
                    direction = orig_dir

            if direction:
                signal_direction_map[message.id] = direction

            processed_text = process_text(text, direction)

            await bot.edit_message(
                dest_entity,
                dest_msg_id,
                processed_text
            )
            logger.info(f"✅ Edit synced: {message.id} → {dest_msg_id}")

        except Exception as e:
            logger.error(f"❌ Edit sync error: {e}")

    logger.info("🤖 Rex Signal Bot LIVE!")
    asyncio.create_task(keepalive(userbot))
    await userbot.run_until_disconnected()
    return True

# ── Auto-restart wrapper ────────────────────────────────────────
async def main():
    while True:
        try:
            await run_bot()
        except Exception as e:
            logger.error(f"💥 Bot crashed: {e}")
        logger.warning("🔄 Restarting in 30 seconds...")
        await asyncio.sleep(30)

if __name__ == '__main__':
    asyncio.run(main())
