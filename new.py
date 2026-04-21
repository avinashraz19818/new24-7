"""
WinGo AI Prediction Bot — Clean single-user edition.

Features:
  • Single admin owner (set via ADMIN_ID env var)
  • English only — no multi-language system
  • No subscription / payment system
  • Beautiful high-resolution prediction history table (no AMOUNT column)
  • BIG / SMALL predictions for WinGo 1M

Environment variables:
  BOT_TOKEN   Telegram bot token (required)
  ADMIN_ID    Telegram user id of the bot owner (required)
"""

import asyncio
import json
import logging
import os
import random
import time
from datetime import datetime
from io import BytesIO

import aiohttp
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

logging.basicConfig(
    format="%(asctime)s — %(levelname)s — %(message)s",
    level=logging.INFO,
)
log = logging.getLogger("wingo-bot")

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
ADMIN_ID = int(os.environ.get("ADMIN_ID", "0") or 0)

API_URL = "https://draw.ar-lottery01.com/WinGo/WinGo_1M/GetHistoryIssuePage.json"
CONFIG_FILE = "bot_config.json"
BANNER_DIR = "banner"
BANNER_FILE = os.path.join(BANNER_DIR, "banner.jpg")

os.makedirs(BANNER_DIR, exist_ok=True)

# ---------------------------------------------------------------------------
# Color palette  (modern, high-contrast, easy on eyes)
# ---------------------------------------------------------------------------
PALETTE = {
    "bg":          (255, 255, 255),
    "header_bg":   (15,  23,  42),    # slate-900
    "header_text": (255, 255, 255),
    "row_alt":     (244, 247, 252),   # very light blue-grey
    "row_main":    (255, 255, 255),
    "border":      (226, 232, 240),   # slate-200
    "period":      (30,  41,  59),    # slate-800
    "big":         (234, 88,  12),    # vivid orange
    "small":       (124, 58,  237),   # vivid violet
    "win_bg":      (22,  163, 74),    # emerald-600
    "lose_bg":     (220, 38,  38),    # red-600
    "pending_bg":  (148, 163, 184),   # slate-400
    "pill_text":   (255, 255, 255),
    "title":       (15,  23,  42),
    "subtitle":    (100, 116, 139),
    "accent":      (37,  99,  235),   # blue-600
}

# ---------------------------------------------------------------------------
# Templates  (English)
# ---------------------------------------------------------------------------
PREDICTION_TEMPLATE = (
    "🎯 <b>AI PREDICTION SYSTEM</b> ━ 24/7\n\n"
    "<blockquote>📅 <b>Period:</b> <code>{period}</code>\n"
    "🎲 <b>Investment:</b> <b>{choice}</b>\n"
    "🚀 <b>Multiplier:</b> <b>{multiplier}x</b></blockquote>\n\n"
    "<a href=\"{register_link}\"><b>🎯 REGISTER NOW &amp; GET BONUS 🎯</b></a>"
)

WIN_TEMPLATE = (
    "🎉 <b>VICTORY ACHIEVED!</b> 🏆\n\n"
    "<blockquote>✅ <b>Prediction Successful</b>\n\n"
    "📅 <b>Period:</b> <code>{period}</code>\n"
    "🎯 <b>Result:</b> <b>{result}</b></blockquote>\n\n"
    "💰 <b>Excellent! Keep your winning streak going!</b>"
)

LOSE_TEMPLATE = (
    "💫 <b>NEXT TIME WINNER!</b>\n\n"
    "<blockquote>📅 <b>Period:</b> <code>{period}</code>\n"
    "🎯 <b>Result:</b> <b>{result}</b></blockquote>\n\n"
    "⚡ <b>Stay focused — the next opportunity is already coming!</b>"
)

# ---------------------------------------------------------------------------
# Font loading helpers — load once with high DPI sizes
# ---------------------------------------------------------------------------
FONT_CANDIDATES_BOLD = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "arialbd.ttf",
    "Arial Bold.ttf",
]
FONT_CANDIDATES_REGULAR = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "arial.ttf",
]


def load_font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont:
    candidates = FONT_CANDIDATES_BOLD if bold else FONT_CANDIDATES_REGULAR
    for path in candidates:
        try:
            return ImageFont.truetype(path, size)
        except Exception:
            continue
    return ImageFont.load_default()


# ---------------------------------------------------------------------------
# Persistent config (single-user, simple JSON)
# ---------------------------------------------------------------------------
class Config:
    def __init__(self):
        self.channels: list[str] = []
        self.register_link: str = "https://your-registration-link.com"
        self.is_active: bool = False
        self.multipliers: dict[str, int] = {}
        self.predictions: dict[str, dict] = {}        # channel -> period -> info
        self.history: dict[str, list[dict]] = {}      # channel -> rows
        self.max_rows: int = 10
        self.last_period: str | None = None
        self.load()

    def load(self):
        if not os.path.exists(CONFIG_FILE):
            return
        try:
            with open(CONFIG_FILE, "r") as f:
                data = json.load(f)
            self.channels = data.get("channels", [])
            self.register_link = data.get("register_link", self.register_link)
            self.is_active = data.get("is_active", False)
            self.multipliers = data.get("multipliers", {})
            self.history = data.get("history", {})
            self.max_rows = data.get("max_rows", 10)
        except Exception as e:
            log.error("Config load failed: %s", e)

    def save(self):
        try:
            with open(CONFIG_FILE, "w") as f:
                json.dump(
                    {
                        "channels": self.channels,
                        "register_link": self.register_link,
                        "is_active": self.is_active,
                        "multipliers": self.multipliers,
                        "history": self.history,
                        "max_rows": self.max_rows,
                    },
                    f,
                    indent=2,
                )
        except Exception as e:
            log.error("Config save failed: %s", e)


# ---------------------------------------------------------------------------
# Image generation — clean, sharp, no amount column
# ---------------------------------------------------------------------------
def _draw_pill(draw: ImageDraw.ImageDraw, xy, fill, text, font, text_color):
    x1, y1, x2, y2 = xy
    radius = (y2 - y1) // 2
    draw.rounded_rectangle(xy, radius=radius, fill=fill)
    bbox = draw.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    tx = x1 + (x2 - x1 - tw) // 2
    ty = y1 + (y2 - y1 - th) // 2 - bbox[1]
    draw.text((tx, ty), text, fill=text_color, font=font)


def _create_default_banner(path: str, width: int, height: int):
    img = Image.new("RGB", (width, height), PALETTE["header_bg"])
    draw = ImageDraw.Draw(img)
    # diagonal gradient (slate-900 -> blue-600)
    for y in range(height):
        ratio = y / height
        r = int(15  + (37  - 15)  * ratio)
        g = int(23  + (99  - 23)  * ratio)
        b = int(42  + (235 - 42)  * ratio)
        draw.line([(0, y), (width, y)], fill=(r, g, b))
    # subtle decorative circles
    for _ in range(6):
        cx = random.randint(0, width)
        cy = random.randint(0, height)
        rad = random.randint(40, 120)
        overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        od = ImageDraw.Draw(overlay)
        od.ellipse((cx - rad, cy - rad, cx + rad, cy + rad),
                   fill=(255, 255, 255, 18))
        img = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")
    draw = ImageDraw.Draw(img)
    title_font = load_font(46, bold=True)
    sub_font = load_font(22, bold=False)
    draw.text((width // 2, height // 2 - 18), "AI PREDICTION SYSTEM",
              fill="white", font=title_font, anchor="mm")
    draw.text((width // 2, height // 2 + 28), "24/7  •  WIN GO 1M  •  LIVE",
              fill=(186, 220, 255), font=sub_font, anchor="mm")
    img.save(path, "JPEG", quality=92)


def generate_table_image(history: list[dict]) -> BytesIO | None:
    if not history:
        return None

    # Render at 2x resolution then downscale → crisp anti-aliased output.
    SCALE = 2
    WIDTH = 720 * SCALE
    BANNER_H = 280 * SCALE
    HEADER_H = 56 * SCALE
    ROW_H = 64 * SCALE
    PAD = 24 * SCALE

    rows = history[-10:]
    table_h = HEADER_H + len(rows) * ROW_H
    total_h = BANNER_H + table_h + PAD

    img = Image.new("RGB", (WIDTH, total_h), PALETTE["bg"])
    draw = ImageDraw.Draw(img)

    # ---------- banner ----------
    if not os.path.exists(BANNER_FILE):
        _create_default_banner(BANNER_FILE, WIDTH, BANNER_H)
    try:
        banner = Image.open(BANNER_FILE).convert("RGB")
        banner = banner.resize((WIDTH, BANNER_H), Image.Resampling.LANCZOS)
        img.paste(banner, (0, 0))
    except Exception as e:
        log.error("Banner load failed: %s", e)
        draw.rectangle([(0, 0), (WIDTH, BANNER_H)], fill=PALETTE["header_bg"])

    table_y = BANNER_H + PAD

    # ---------- table card with rounded corners + soft shadow ----------
    card_x1, card_x2 = 16 * SCALE, WIDTH - 16 * SCALE
    card_y1, card_y2 = table_y, table_y + table_h
    radius = 18 * SCALE

    shadow = Image.new("RGBA", img.size, (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    sd.rounded_rectangle(
        (card_x1 + 4, card_y1 + 8, card_x2 + 4, card_y2 + 8),
        radius=radius, fill=(15, 23, 42, 55),
    )
    shadow = shadow.filter(ImageFilter.GaussianBlur(8))
    img = Image.alpha_composite(img.convert("RGBA"), shadow).convert("RGB")
    draw = ImageDraw.Draw(img)

    draw.rounded_rectangle(
        (card_x1, card_y1, card_x2, card_y2),
        radius=radius, fill=PALETTE["row_main"],
        outline=PALETTE["border"], width=2,
    )

    # ---------- column geometry — 3 columns now ----------
    inner_x1 = card_x1
    inner_x2 = card_x2
    col_period = inner_x1 + (inner_x2 - inner_x1) * 0.25
    col_invest = inner_x1 + (inner_x2 - inner_x1) * 0.58
    col_result = inner_x1 + (inner_x2 - inner_x1) * 0.86
    sep1 = inner_x1 + (inner_x2 - inner_x1) * 0.42
    sep2 = inner_x1 + (inner_x2 - inner_x1) * 0.74

    # ---------- header ----------
    header_font = load_font(22 * SCALE, bold=True)
    cell_font = load_font(22 * SCALE, bold=True)
    pill_font = load_font(18 * SCALE, bold=True)

    # rounded-top header strip
    draw.rounded_rectangle(
        (card_x1, card_y1, card_x2, card_y1 + HEADER_H),
        radius=radius, fill=PALETTE["header_bg"],
    )
    # straight bottom edge under the header
    draw.rectangle(
        (card_x1, card_y1 + HEADER_H - radius,
         card_x2, card_y1 + HEADER_H),
        fill=PALETTE["header_bg"],
    )
    headers = [("PERIOD", col_period), ("INVESTMENT", col_invest), ("RESULT", col_result)]
    for label, x in headers:
        bbox = draw.textbbox((0, 0), label, font=header_font)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        draw.text(
            (x - tw / 2, card_y1 + HEADER_H / 2 - th / 2 - bbox[1]),
            label, fill=PALETTE["header_text"], font=header_font,
        )

    # ---------- rows ----------
    for idx, row in enumerate(rows):
        y1 = card_y1 + HEADER_H + idx * ROW_H
        y2 = y1 + ROW_H
        # alternating row backgrounds, but skip the rounded outer edges
        if idx % 2 == 0:
            draw.rectangle(
                (card_x1 + 2, y1, card_x2 - 2, y2),
                fill=PALETTE["row_alt"],
            )
        # row separator
        if idx > 0:
            draw.line(
                [(card_x1 + 16, y1), (card_x2 - 16, y1)],
                fill=PALETTE["border"], width=1,
            )
        # column separators
        for sx in (sep1, sep2):
            draw.line(
                [(sx, y1 + 8), (sx, y2 - 8)],
                fill=PALETTE["border"], width=1,
            )

        cy = (y1 + y2) // 2

        # Period
        period_text = str(row["period"])
        bbox = draw.textbbox((0, 0), period_text, font=cell_font)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        draw.text(
            (col_period - tw / 2, cy - th / 2 - bbox[1]),
            period_text, fill=PALETTE["period"], font=cell_font,
        )

        # Investment as a colored pill (BIG / SMALL)
        inv = str(row["investment"]).upper()
        pill_color = PALETTE["big"] if inv == "BIG" else PALETTE["small"]
        pill_w = 110 * SCALE
        pill_h = 38 * SCALE
        _draw_pill(
            draw,
            (col_invest - pill_w / 2, cy - pill_h / 2,
             col_invest + pill_w / 2, cy + pill_h / 2),
            fill=pill_color, text=inv, font=pill_font,
            text_color=PALETTE["pill_text"],
        )

        # Result as a colored pill
        result = str(row["result"]).upper()
        if result == "WIN":
            res_color = PALETTE["win_bg"]
            res_text = "WIN"
        elif result == "LOSE":
            res_color = PALETTE["lose_bg"]
            res_text = "LOSE"
        else:
            res_color = PALETTE["pending_bg"]
            res_text = "•••"

        pill_w = 90 * SCALE
        _draw_pill(
            draw,
            (col_result - pill_w / 2, cy - pill_h / 2,
             col_result + pill_w / 2, cy + pill_h / 2),
            fill=res_color, text=res_text, font=pill_font,
            text_color=PALETTE["pill_text"],
        )

    # ---------- finalise — downscale for sharp anti-aliased output ----------
    final_w = WIDTH // SCALE
    final_h = total_h // SCALE
    img = img.resize((final_w, final_h), Image.Resampling.LANCZOS)

    out = BytesIO()
    img.save(out, format="PNG", optimize=True)
    out.seek(0)
    return out


# ---------------------------------------------------------------------------
# WinGo bot
# ---------------------------------------------------------------------------
class WinGoBot:
    def __init__(self, token: str):
        self.token = token
        self.cfg = Config()
        self._cache: list[dict] | None = None
        self._cache_time: datetime | None = None
        self._loop_task: asyncio.Task | None = None

    # ----- helpers ---------------------------------------------------------
    @staticmethod
    def big_small(num: int) -> str:
        return "SMALL" if num <= 4 else "BIG"

    @staticmethod
    def next_period(p: str) -> str:
        try:
            return str(int(p) + 1)
        except Exception:
            return p

    def is_admin(self, uid: int) -> bool:
        return uid == ADMIN_ID

    def add_history(self, channel: str, period: str, choice: str, result: str):
        rows = self.cfg.history.setdefault(channel, [])
        rows.append({"period": period, "investment": choice, "result": result})
        if len(rows) > self.cfg.max_rows:
            self.cfg.history[channel] = rows[-self.cfg.max_rows:]

    def update_history(self, channel: str, period: str, result: str):
        for row in self.cfg.history.get(channel, []):
            if row["period"] == period and row["result"] == "PENDING":
                row["result"] = result
                return

    # ----- API -------------------------------------------------------------
    async def fetch_data(self) -> list[dict] | None:
        now = datetime.now()
        if self._cache and self._cache_time and (now - self._cache_time).total_seconds() < 1:
            return self._cache
        headers = {
            "User-Agent": "Mozilla/5.0",
            "Accept": "*/*",
            "Origin": "https://draw.ar-lottery01.com",
            "Referer": "https://draw.ar-lottery01.com/",
        }
        try:
            timeout = aiohttp.ClientTimeout(total=5)
            async with aiohttp.ClientSession(timeout=timeout) as s:
                async with s.get(API_URL, headers=headers) as r:
                    if r.status != 200:
                        return None
                    data = await r.json(content_type=None)
        except Exception as e:
            log.warning("API fetch failed: %s", e)
            return None
        items = (data or {}).get("data", {}).get("list") or []
        result = []
        for item in items:
            try:
                num_str = "".join(c for c in str(item.get("number", "0")) if c.isdigit())
                num = int(num_str[0]) if num_str else 0
                result.append({
                    "issueNumber": item.get("issueNumber"),
                    "number": num,
                })
            except Exception:
                continue
        self._cache = result
        self._cache_time = now
        return result

    # ----- prediction loop ------------------------------------------------
    async def prediction_loop(self, app: Application):
        log.info("🚀 Prediction loop started")
        while self.cfg.is_active:
            try:
                data = await self.fetch_data()
                if not data:
                    await asyncio.sleep(0.6)
                    continue

                latest = data[0]
                latest_period = latest.get("issueNumber")
                if not latest_period:
                    await asyncio.sleep(0.5)
                    continue

                # process pending results
                for channel in list(self.cfg.predictions.keys()):
                    pred = self.cfg.predictions.get(channel, {}).pop(latest_period, None)
                    if not pred:
                        continue
                    actual = self.big_small(latest["number"])
                    is_win = pred["choice"] == actual
                    self.update_history(channel, latest_period, "WIN" if is_win else "LOSE")
                    await self.send_result(app, channel, is_win, latest_period, actual)
                    # martingale style multiplier
                    cur = self.cfg.multipliers.get(channel, 1)
                    if is_win or cur >= 8:
                        self.cfg.multipliers[channel] = 1
                    else:
                        self.cfg.multipliers[channel] = cur * 2
                    self.cfg.save()

                # fire new prediction for next period
                if latest_period != self.cfg.last_period:
                    nxt = self.next_period(latest_period)
                    for channel in list(self.cfg.channels):
                        if self.cfg.predictions.get(channel, {}).get(nxt):
                            continue
                        choice = "BIG" if random.Random(
                            int(time.time() * 1000) + hash(channel)
                        ).random() > 0.5 else "SMALL"
                        self.add_history(channel, nxt, choice, "PENDING")
                        self.cfg.predictions.setdefault(channel, {})[nxt] = {
                            "choice": choice,
                            "sent": datetime.now().isoformat(),
                        }
                        await self.send_prediction(app, channel, nxt, choice)
                    self.cfg.last_period = latest_period
                    self.cfg.save()
            except Exception as e:
                log.exception("Loop error: %s", e)
                await asyncio.sleep(1)
            await asyncio.sleep(0.5)
        log.info("⏹️  Prediction loop stopped")

    # ----- senders --------------------------------------------------------
    async def send_prediction(self, app: Application, channel: str, period: str, choice: str):
        mult = self.cfg.multipliers.get(channel, 1)
        caption = PREDICTION_TEMPLATE.format(
            period=period,
            choice=choice,
            multiplier=mult,
            register_link=self.cfg.register_link,
        )
        image = generate_table_image(self.cfg.history.get(channel, []))
        try:
            if image:
                await app.bot.send_photo(
                    chat_id=channel, photo=image,
                    caption=caption, parse_mode=ParseMode.HTML,
                )
            else:
                await app.bot.send_message(
                    chat_id=channel, text=caption,
                    parse_mode=ParseMode.HTML,
                    disable_web_page_preview=True,
                )
        except Exception as e:
            log.error("send_prediction failed for %s: %s", channel, e)

    async def send_result(self, app: Application, channel: str, is_win: bool,
                          period: str, result: str):
        text = (WIN_TEMPLATE if is_win else LOSE_TEMPLATE).format(
            period=period, result=result,
        )
        try:
            await app.bot.send_message(
                chat_id=channel, text=text,
                parse_mode=ParseMode.HTML,
                disable_web_page_preview=True,
            )
        except Exception as e:
            log.error("send_result failed for %s: %s", channel, e)

    # ----- handlers -------------------------------------------------------
    async def cmd_start(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not self.is_admin(update.effective_user.id):
            await update.message.reply_text("⛔ Access denied. Owner only.")
            return
        text = (
            "👋 <b>Welcome to AI Prediction Bot</b>\n\n"
            "<b>Commands:</b>\n"
            "/addchannel &lt;@channel or -100id&gt;\n"
            "/removechannel &lt;@channel&gt;\n"
            "/channels — list channels\n"
            "/setlink &lt;url&gt; — set register link\n"
            "/setbanner — reply to a photo to set banner\n"
            "/run — start predictions\n"
            "/stop — stop predictions\n"
            "/preview — preview the current table image\n"
            "/status — current status"
        )
        await update.message.reply_text(text, parse_mode=ParseMode.HTML)

    async def cmd_addchannel(self, update, context):
        if not self.is_admin(update.effective_user.id):
            return
        if not context.args:
            await update.message.reply_text("Usage: /addchannel @channel")
            return
        ch = context.args[0]
        if ch in self.cfg.channels:
            await update.message.reply_text("Already added.")
            return
        self.cfg.channels.append(ch)
        self.cfg.multipliers[ch] = 1
        self.cfg.save()
        await update.message.reply_text(f"✅ Added {ch}")

    async def cmd_removechannel(self, update, context):
        if not self.is_admin(update.effective_user.id):
            return
        if not context.args:
            await update.message.reply_text("Usage: /removechannel @channel")
            return
        ch = context.args[0]
        if ch in self.cfg.channels:
            self.cfg.channels.remove(ch)
            self.cfg.multipliers.pop(ch, None)
            self.cfg.history.pop(ch, None)
            self.cfg.predictions.pop(ch, None)
            self.cfg.save()
            await update.message.reply_text(f"🗑️ Removed {ch}")
        else:
            await update.message.reply_text("Channel not found.")

    async def cmd_channels(self, update, context):
        if not self.is_admin(update.effective_user.id):
            return
        if not self.cfg.channels:
            await update.message.reply_text("No channels added.")
            return
        await update.message.reply_text(
            "📡 Channels:\n" + "\n".join(f"• {c}" for c in self.cfg.channels)
        )

    async def cmd_setlink(self, update, context):
        if not self.is_admin(update.effective_user.id):
            return
        if not context.args:
            await update.message.reply_text("Usage: /setlink <url>")
            return
        self.cfg.register_link = context.args[0]
        self.cfg.save()
        await update.message.reply_text(f"🔗 Register link set: {self.cfg.register_link}")

    async def cmd_setbanner(self, update, context):
        if not self.is_admin(update.effective_user.id):
            return
        msg = update.message
        photo = None
        if msg.reply_to_message and msg.reply_to_message.photo:
            photo = msg.reply_to_message.photo[-1]
        elif msg.photo:
            photo = msg.photo[-1]
        if not photo:
            await msg.reply_text("Reply to a photo with /setbanner, or send a photo with caption /setbanner.")
            return
        f = await context.bot.get_file(photo.file_id)
        await f.download_to_drive(BANNER_FILE)
        await msg.reply_text("🖼️ Banner updated.")

    async def cmd_run(self, update, context):
        if not self.is_admin(update.effective_user.id):
            return
        if not self.cfg.channels:
            await update.message.reply_text("Add at least one channel first.")
            return
        if self.cfg.is_active:
            await update.message.reply_text("Already running.")
            return
        self.cfg.is_active = True
        self.cfg.save()
        self._loop_task = asyncio.create_task(self.prediction_loop(context.application))
        await update.message.reply_text("▶️ Predictions started.")

    async def cmd_stop(self, update, context):
        if not self.is_admin(update.effective_user.id):
            return
        self.cfg.is_active = False
        self.cfg.save()
        await update.message.reply_text("⏹️ Predictions stopped.")

    async def cmd_status(self, update, context):
        if not self.is_admin(update.effective_user.id):
            return
        await update.message.reply_text(
            "<b>Status</b>\n"
            f"Running: <b>{'Yes' if self.cfg.is_active else 'No'}</b>\n"
            f"Channels: <b>{len(self.cfg.channels)}</b>\n"
            f"Register link: {self.cfg.register_link}",
            parse_mode=ParseMode.HTML,
        )

    async def cmd_preview(self, update, context):
        if not self.is_admin(update.effective_user.id):
            return
        # use a sample if no real history
        sample = []
        if self.cfg.channels:
            sample = self.cfg.history.get(self.cfg.channels[0], [])
        if not sample:
            sample = [
                {"period": "20260421001", "investment": "BIG",   "result": "WIN"},
                {"period": "20260421002", "investment": "SMALL", "result": "LOSE"},
                {"period": "20260421003", "investment": "BIG",   "result": "WIN"},
                {"period": "20260421004", "investment": "BIG",   "result": "WIN"},
                {"period": "20260421005", "investment": "SMALL", "result": "WIN"},
                {"period": "20260421006", "investment": "BIG",   "result": "PENDING"},
            ]
        img = generate_table_image(sample)
        if img:
            await update.message.reply_photo(photo=img, caption="🖼️ Preview")
        else:
            await update.message.reply_text("Preview unavailable.")

    # ----- run ------------------------------------------------------------
    def run(self):
        async def post_init(app: Application):
            if self.cfg.is_active:
                self._loop_task = asyncio.create_task(self.prediction_loop(app))

        app = Application.builder().token(self.token).post_init(post_init).build()
        app.add_handler(CommandHandler(["start", "menu", "help"], self.cmd_start))
        app.add_handler(CommandHandler("addchannel", self.cmd_addchannel))
        app.add_handler(CommandHandler("removechannel", self.cmd_removechannel))
        app.add_handler(CommandHandler("channels", self.cmd_channels))
        app.add_handler(CommandHandler("setlink", self.cmd_setlink))
        app.add_handler(CommandHandler("setbanner", self.cmd_setbanner))
        app.add_handler(CommandHandler("run", self.cmd_run))
        app.add_handler(CommandHandler("stop", self.cmd_stop))
        app.add_handler(CommandHandler("status", self.cmd_status))
        app.add_handler(CommandHandler("preview", self.cmd_preview))
        app.add_handler(MessageHandler(filters.PHOTO & filters.CaptionRegex(r"^/setbanner"), self.cmd_setbanner))
        log.info("🤖 Bot starting…")
        app.run_polling(allowed_updates=Update.ALL_TYPES)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    if not BOT_TOKEN or not ADMIN_ID:
        raise SystemExit(
            "Set BOT_TOKEN and ADMIN_ID environment variables before running."
        )
    WinGoBot(BOT_TOKEN).run()
