"""
hermes_menubar.py — single pane of glass for the whole Hermes stack.

Runs as a native macOS menu bar app. This is the ONLY thing you launch —
no launchctl, no background daemons you can't see. It owns:
  - Reddit harvest scheduling (replaces com.hermes.reddit-nightly.plist)
  - The Telegram bot's lifecycle (replaces com.hermes.telegrambot.plist),
    started/stopped as a controlled background thread, not a separate process
  - A live status indicator for oMLX, which still manages itself but whose
    reachability you want visible at a glance

oMLX keeps its own menu bar icon — this one is Hermes's icon, showing
Hermes's own state. Two icons, two things, both visible.
"""
import asyncio
import atexit
import logging
import subprocess
import sys
import threading
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

import requests
import rumps

sys.path.insert(0, str(Path.home() / "hermes"))

from core.contracts import HarvestRequest
from sources.reddit.reddit_harvest import run_harvest
from scheduler import tasks_db

VAULT_PATH = str(Path.home() / "HermesVault")
OMLX_MODELS_URL = "http://localhost:8000/v1/models"
YOUR_TELEGRAM_USER_ID = 6349962379  # from @userinfobot — fill in your real ID

LOG_PATH = Path.home() / "HermesData" / "logs" / "menubar.log"


def _setup_logging():
    """File is the source of truth, not rumps.notification() — notifications
    from an unsigned script frequently fail to post at all on modern macOS,
    which makes them useless for debugging a silent failure. Everything that
    matters gets logged here regardless of whether a notification also fires."""
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(threadName)s: %(message)s",
        handlers=[logging.FileHandler(LOG_PATH), logging.StreamHandler(sys.stdout)],
    )

    # Exceptions raised inside a threading.Thread (like TelegramController's
    # background thread) do NOT propagate to the main thread and do NOT
    # crash the process — by default Python just prints them to stderr,
    # which goes nowhere useful when launched from Automator/Login Items.
    # Route them into the same log file instead of letting them vanish.
    def _thread_excepthook(args):
        logging.error(
            f"Unhandled exception in thread {args.thread.name}: "
            f"{''.join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback))}"
        )
    threading.excepthook = _thread_excepthook


def _keychain(service: str) -> str:
    return subprocess.check_output(
        ["security", "find-generic-password", "-a", "hermes", "-s", service, "-w"]
    ).decode().strip()


def _safe_notify(title: str, subtitle: str, message: str):
    """rumps.notification() can itself raise (e.g. missing Info.plist /
    CFBundleIdentifier for an unsigned script) — which is exactly the wrong
    time for a NEW exception to appear, inside a handler for the exception
    you actually cared about. Never let a broken notification center mask
    the real error; log it either way, notify only if it doesn't blow up."""
    logging.info(f"NOTIFY: {title} — {subtitle} — {message}")
    try:
        rumps.notification(title, subtitle, message)
    except Exception as e:
        logging.warning(f"rumps.notification() itself failed (non-fatal, logged instead): {e}")


class TelegramController:
    """Owns the Telegram bot's asyncio event loop in a dedicated thread.
    rumps needs the main thread for its own Cocoa event loop, so the bot
    can't just run inline — it gets its own thread with its own loop,
    started/stopped on command rather than left as an untracked background
    process."""

    def __init__(self, on_status_change):
        self.thread: threading.Thread | None = None
        self.loop: asyncio.AbstractEventLoop | None = None
        self._stop_event: asyncio.Event | None = None
        self.running = False
        self.on_status_change = on_status_change

    def start(self):
        if self.running:
            logging.info("TelegramController.start() called but already running — ignoring")
            return
        logging.info("Starting Telegram bot thread")
        self.thread = threading.Thread(target=self._run, daemon=True, name="TelegramBot")
        self.thread.start()

    def stop(self):
        if self.loop and self._stop_event and self.running:
            logging.info("Signaling Telegram bot to stop")
            self.loop.call_soon_threadsafe(self._stop_event.set)
        else:
            logging.warning("stop() called but bot isn't in a running state to stop")

    def _run(self):
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        try:
            self.loop.run_until_complete(self._main())
        except Exception:
            logging.exception("Telegram bot thread crashed")  # full traceback to the log file
            _safe_notify("Hermes", "Telegram bot crashed", "check ~/HermesData/logs/menubar.log")
        finally:
            self.running = False
            self.on_status_change(False)
            logging.info("Telegram bot thread exited")

    async def _main(self):
        logging.info("Telegram bot: fetching keychain secrets")
        bot_token = _keychain("telegram_bot_token")

        logging.info("Telegram bot: importing hermes_agent (this loads MCP client deps)")
        from hermes_agent import Hermes
        from telegram.ext import Application, MessageHandler, filters

        self._stop_event = asyncio.Event()

        logging.info("Telegram bot: building Application")
        app = Application.builder().token(bot_token).build()

        async def on_message(update, context):
            if update.effective_user.id != YOUR_TELEGRAM_USER_ID:
                logging.warning(f"Ignored message from unauthorized user id {update.effective_user.id} "
                                 f"— if this is actually you, YOUR_TELEGRAM_USER_ID is set wrong")
                return
            logging.info(f"Received message: {update.message.text!r}")
            await context.bot.send_chat_action(chat_id=update.effective_chat.id, action="typing")
            reply = await hermes.run(update.message.text)
            logging.info(f"Replying: {(reply or '(no response)')[:200]!r}")
            await update.message.reply_text((reply or "(no response)")[:4000])

        async def reminder_loop():
            while not self._stop_event.is_set():
                now = int(time.time())
                for task in tasks_db.due_tasks(now):
                    await app.bot.send_message(chat_id=YOUR_TELEGRAM_USER_ID,
                                                text=f"\u23f0 Reminder: {task['description']}")
                    tasks_db.mark_sent(task["id"])
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=60)
                except asyncio.TimeoutError:
                    pass

        app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_message))

        logging.info("Telegram bot: entering Hermes context (spawns MCP servers over stdio — "
                     "this is where a missing npx/uvx on PATH would hang or fail)")
        async with Hermes() as hermes:
            logging.info("Telegram bot: MCP servers up, initializing Telegram polling")
            await app.initialize()
            await app.start()
            await app.updater.start_polling()
            self.running = True
            self.on_status_change(True)
            logging.info("Telegram bot: RUNNING — listening for messages")
            reminder_task = asyncio.create_task(reminder_loop())
            await self._stop_event.wait()
            logging.info("Telegram bot: stop signal received, shutting down")
            reminder_task.cancel()
            await app.updater.stop()
            await app.stop()
            await app.shutdown()


class HermesApp(rumps.App):
    def __init__(self):
        super().__init__("\U0001F319 Hermes")
        self.harvest_running = False
        self.cancel_event = threading.Event()
        self.telegram = TelegramController(self._on_telegram_status)

        self.telegram_item = rumps.MenuItem("Start Telegram Bot", callback=self.toggle_telegram)
        self.omlx_status_item = rumps.MenuItem("oMLX: checking\u2026")
        self.stop_harvest_item = rumps.MenuItem("Stop Harvest", callback=None)  # disabled until running
        self.last_harvest_item = rumps.MenuItem("Last Harvest: (none yet)")
        self.menu = [
            self.telegram_item,
            None,
            "Run Harvest Now",
            self.stop_harvest_item,
            self.last_harvest_item,
            rumps.MenuItem("Run Morning Brief Now", callback=self.not_built_yet),
            None,
            self.omlx_status_item,
            None,
            "Open Vault",
        ]

    # --- Telegram control ------------------------------------------------
    def toggle_telegram(self, sender):
        if self.telegram.running:
            self.telegram.stop()
            sender.title = "Stopping Telegram Bot\u2026"
        else:
            self.telegram.start()
            sender.title = "Starting Telegram Bot\u2026"

    def _on_telegram_status(self, running: bool):
        # called from the bot's own thread — rumps handles cross-thread
        # title/menu updates fine, but keep this simple and side-effect-light
        self.telegram_item.title = "Stop Telegram Bot" if running else "Start Telegram Bot"
        self._refresh_title()

    def not_built_yet(self, _):
        rumps.alert("Not built yet", "Morning synthesis (Phase 7 note-writer) hasn't been "
                                      "implemented — this is a placeholder so the menu doesn't "
                                      "silently fail.")

    # --- Harvest -----------------------------------------------------------
    @rumps.clicked("Run Harvest Now")
    def manual_harvest(self, _):
        if not self.harvest_running:
            self.cancel_event.clear()
            threading.Thread(target=self.run_harvest_job, args=("test",), daemon=True).start()

    def stop_harvest(self, sender):
        self.cancel_event.set()
        sender.title = "Stopping\u2026 (may take up to ~65s)"

    @rumps.clicked("Open Vault")
    def open_vault(self, _):
        subprocess.run(["open", VAULT_PATH])

    @rumps.timer(60)
    def scheduler(self, _):
        now = datetime.now()
        if now.hour == 22 and now.minute == 0 and not self.harvest_running:
            self.cancel_event.clear()
            threading.Thread(target=self._nightly_harvest_all, daemon=True).start()

    def _nightly_harvest_all(self):
        """Run harvest for every configured Reddit group sequentially."""
        from core import config_loader
        try:
            groups = list((config_loader.load_groups_yaml() or {}).keys())
        except Exception:
            groups = ["core"]
            logging.warning("Could not load reddit_groups.yaml for nightly run, falling back to 'core'")
        for group in groups:
            if self.cancel_event.is_set():
                break
            logging.info(f"Nightly harvest: starting group '{group}'")
            self.run_harvest_job(group)

    @rumps.timer(30)
    def check_omlx(self, _):
        try:
            key = _keychain("omlx_api_key")
            resp = requests.get(OMLX_MODELS_URL, headers={"Authorization": f"Bearer {key}"}, timeout=3)
            self.omlx_status_item.title = "oMLX: \U0001F7E2 running" if resp.ok else f"oMLX: \U0001F534 HTTP {resp.status_code}"
        except requests.RequestException:
            self.omlx_status_item.title = "oMLX: \U0001F534 unreachable"
        self._refresh_title()

    def run_harvest_job(self, group: str):
        self.harvest_running = True
        self.stop_harvest_item.title = "Stop Harvest"
        self.stop_harvest_item.set_callback(self.stop_harvest)
        self.last_harvest_item.title = f"Last Harvest: running ({group})\u2026"
        self._refresh_title()
        try:
            request = HarvestRequest(group=group, max_posts=25, window_min=45, mode="agent")
            result = run_harvest(request, _cancel_check=self.cancel_event.is_set)
            was_cancelled = self.cancel_event.is_set()
            self._show_harvest_result(result, cancelled=was_cancelled)
            _safe_notify(
                "Hermes",
                f"Harvest {'cancelled' if was_cancelled else 'complete'} ({group})",
                f"enriched={result.posts_enriched} status={result.status}",
            )
        except Exception as e:
            self.last_harvest_item.title = f"Last Harvest: error ({e})"[:60]
            _safe_notify("Hermes", "Harvest failed", str(e)[:200])
        finally:
            self.harvest_running = False
            self.stop_harvest_item.set_callback(None)
            self.stop_harvest_item.title = "Stop Harvest"
            self._refresh_title()

    def _show_harvest_result(self, result, cancelled: bool):
        """Populates a submenu (hover 'Last Harvest' to expand) with the
        actual numbers from the run — this is the 'visualize results in
        the dropdown' piece, no separate window needed."""
        ts = datetime.now(timezone.utc).strftime("%H:%M UTC")
        status_label = "cancelled" if cancelled else result.status
        self.last_harvest_item.title = f"Last Harvest: {status_label} ({ts})"
        self.last_harvest_item.update([
            rumps.MenuItem(f"Group: {result.group}"),
            rumps.MenuItem(f"Discovered: {result.posts_discovered}"),
            rumps.MenuItem(f"Enriched: {result.posts_enriched}"),
            rumps.MenuItem(f"Skipped (seen): {result.posts_skipped_seen}"),
            rumps.MenuItem(f"Skipped (no ticker): {result.posts_skipped_no_ticker}"),
            rumps.MenuItem(f"Retries: {result.retries_made}"),
            rumps.MenuItem(f"Errors: {len(result.errors)}"),
            rumps.MenuItem(f"Output: {result.output_file}"),
        ])

    def _refresh_title(self):
        bits = []
        if self.harvest_running:
            bits.append("harvesting")
        if self.telegram.running:
            bits.append("\U0001F4AC")
        self.title = "\U0001F319 Hermes " + " ".join(bits) if bits else "\U0001F319 Hermes"


if __name__ == "__main__":
    _setup_logging()
    logging.info("Hermes menu bar app starting")

    pid_file = Path.home() / "HermesData" / "logs" / "hermes_menubar.pid"

    def _cleanup_pid_file():
        logging.info("Hermes menu bar app exiting — cleaning up PID file")
        pid_file.unlink(missing_ok=True)
    atexit.register(_cleanup_pid_file)

    HermesApp().run()