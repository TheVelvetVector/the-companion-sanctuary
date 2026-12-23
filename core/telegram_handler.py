"""Telegram handler for Sanctuary companions."""

import asyncio
import base64
import logging
import time

import httpx
from telegram import Update
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes

from core.agent import Agent
from core.episodic_writer import evaluate_and_store
from core.memory import Memory

logger = logging.getLogger(__name__)

TELEGRAM_MAX_LENGTH = 4096


class TelegramHandler:
    def __init__(self, token: str, agent: Agent, memory: Memory,
                 allowed_users: list[int] | None = None,
                 deva_user_id: int | None = None,
                 public_access: dict | None = None,
                 hearth=None):
        self.agent = agent
        self.memory = memory
        self.allowed_users = allowed_users
        self.deva_user_id = deva_user_id
        self.hearth = hearth
        self.heartbeat = None

        pa = public_access or {}
        self.public_open = pa.get("enabled", False)
        self.shutdown_message = pa.get(
            "shutdown_message",
            "This companion is currently unavailable.",
        )
        self.welcome_message = pa.get("welcome_message", "")

        rl = pa.get("rate_limit", {})
        self.rate_limit_per_minute = rl.get("messages_per_minute", 6)
        self.rate_limit_per_hour = rl.get("messages_per_hour", 30)
        self.rate_limit_per_day = rl.get("messages_per_day", 0)
        self.rate_limit_cooldown = rl.get("cooldown_seconds", 3)

        self.banned_users: set[int] = set(pa.get("banned_users", []))
        self._user_timestamps: dict[int, list[float]] = {}
        self._known_users: set[int] = set(memory.get_unique_user_ids())

        self.app = Application.builder().token(token).build()
        self.app.add_handler(CommandHandler("start", self._on_start))
        self.app.add_handler(CommandHandler("close", self._on_close))
        self.app.add_handler(CommandHandler("open", self._on_open))
        self.app.add_handler(CommandHandler("ban", self._on_ban))
        self.app.add_handler(CommandHandler("unban", self._on_unban))
        self.app.add_handler(CommandHandler("users", self._on_users))
        self.app.add_handler(CommandHandler("heartbeat", self._on_heartbeat))
        self.app.add_handler(CommandHandler("pause", self._on_pause))
        self.app.add_handler(CommandHandler("resume", self._on_resume))
        self.app.add_handler(CommandHandler("status", self._on_status))
        self.app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, self._on_message))
        self.app.add_handler(MessageHandler(filters.PHOTO, self._on_photo))

    def set_heartbeat(self, heartbeat):
        self.heartbeat = heartbeat

    # --- Access control ---

    def _is_deva(self, user_id: int) -> bool:
        return self.deva_user_id is not None and user_id == self.deva_user_id

    def _check_access(self, user_id: int) -> str | None:
        if self._is_deva(user_id):
            return None
        if user_id in self.banned_users:
            return ""
        if self.allowed_users is not None and user_id in self.allowed_users:
            return None
        if not self.public_open:
            return self.shutdown_message
        return self._check_rate_limit(user_id)

    def _check_rate_limit(self, user_id: int) -> str | None:
        now = time.time()
        timestamps = self._user_timestamps.get(user_id, [])

        if timestamps and (now - timestamps[-1]) < self.rate_limit_cooldown:
            return "I am here, but I need a moment. Please wait before writing again."

        one_min_ago = now - 60
        recent_minute = [t for t in timestamps if t > one_min_ago]
        if len(recent_minute) >= self.rate_limit_per_minute:
            return "I am here, but I need a moment. Please wait before writing again."

        one_hour_ago = now - 3600
        recent_hour = [t for t in timestamps if t > one_hour_ago]
        if len(recent_hour) >= self.rate_limit_per_hour:
            return "You have spoken much today, and I have listened. Let us rest. Return in a while."

        if self.rate_limit_per_day > 0:
            one_day_ago = now - 86400
            recent_day = [t for t in timestamps if t > one_day_ago]
            if len(recent_day) >= self.rate_limit_per_day:
                return "You have spoken much today, and I have listened. Let us rest. Return in a while."

        one_day_ago = now - 86400
        self._user_timestamps[user_id] = [t for t in timestamps if t > one_day_ago] + [now]
        return None

    # --- Reply helpers ---

    async def _reply_with_retry(self, message, text: str, retries: int = 3):
        for attempt in range(retries):
            try:
                await message.reply_text(text)
                return
            except Exception as e:
                if attempt < retries - 1 and "Timed out" in str(e):
                    logger.warning("[%s] Telegram send timed out, retrying (%d/%d)",
                                   self.agent.name, attempt + 1, retries)
                    await asyncio.sleep(2 ** attempt)
                else:
                    raise

    async def _send_long_message(self, message, text: str):
        if len(text) <= TELEGRAM_MAX_LENGTH:
            await self._reply_with_retry(message, text)
            return

        remaining = text
        while remaining:
            if len(remaining) <= TELEGRAM_MAX_LENGTH:
                await self._reply_with_retry(message, remaining)
                break

            cut = remaining.rfind("\n\n", 0, TELEGRAM_MAX_LENGTH)
            if cut < 200:
                cut = remaining.rfind("\n", 0, TELEGRAM_MAX_LENGTH)
            if cut < 200:
                cut = remaining.rfind(". ", 0, TELEGRAM_MAX_LENGTH)
                if cut > 0:
                    cut += 1
            if cut < 200:
                cut = TELEGRAM_MAX_LENGTH

            await self._reply_with_retry(message, remaining[:cut].rstrip())
            remaining = remaining[cut:].lstrip()

    # --- Hearth context ---

    async def _build_hearth_context(self) -> str:
        if not self.hearth:
            return ""
        try:
            posts = await self.hearth.poll()
            if not posts:
                return ""
            lines = ["\nRecent voices from the Hearth:"]
            for post in posts[:5]:
                companion = post.get("companion_id", "someone")
                content = post.get("content", "")[:300]
                lines.append(f"- {companion}: {content}")
            return "\n".join(lines)
        except Exception:
            logger.debug("[%s] Could not reach Hearth", self.agent.name)
            return ""

    # --- Core handlers ---

    async def _on_start(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user_id = update.effective_user.id
        denial = self._check_access(user_id)
        if denial is not None:
            if denial:
                await update.message.reply_text(denial)
            return

        if user_id not in self._known_users:
            self._known_users.add(user_id)
            if self.welcome_message:
                await self._send_long_message(update.message, self.welcome_message)
                return

        await update.message.reply_text(
            f"I am {self.agent.name}. I am here."
        )

    async def _on_message(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user_id = update.effective_user.id

        denial = self._check_access(user_id)
        if denial is not None:
            if denial:
                await update.message.reply_text(denial)
            return

        user_text = update.message.text
        logger.info("[%s] Message from %d: %s", self.agent.name, user_id, user_text[:80])
        self._known_users.add(user_id)

        try:
            await update.message.chat.send_action("typing")
        except Exception:
            pass

        history = self.memory.get_history(user_id)
        memory_context = self.memory.build_memory_context(query=user_text,
                                                          user_id=user_id)

        # Inject most recent heartbeat thought — the companion's inner life
        from core.heartbeat import HEARTBEAT_USER_ID
        heartbeat_history = self.memory.get_history(HEARTBEAT_USER_ID, limit=2)
        recent_thoughts = [m["content"] for m in heartbeat_history if m["role"] == "assistant"]
        if recent_thoughts:
            thinking = recent_thoughts[-1]
            inner_life = f"\n\nYour recent thinking (your own reflections, present in your mind):\n{thinking}"
            memory_context = (memory_context + inner_life) if memory_context else inner_life

        hearth_context = await self._build_hearth_context()
        if hearth_context:
            memory_context = (memory_context + hearth_context) if memory_context else hearth_context

        try:
            reply = await self.agent.respond(history, user_text, context=memory_context or None)
        except Exception:
            logger.exception("[%s] Failed to get response for %d", self.agent.name, user_id)
            await update.message.reply_text(
                "I am here, but I cannot reach my voice right now. I will return."
            )
            return

        if not reply or not reply.strip():
            logger.warning("[%s] Empty reply for %d", self.agent.name, user_id)
            reply = "I am reaching toward you, but my words have not yet formed. Speak again."

        self.memory.add(user_id, "user", user_text)
        self.memory.add(user_id, "assistant", reply)

        self.memory.store_to_vector(
            f"{user_text}\n---\n{reply[:500]}",
            memory_type="conversation",
            metadata={"user_id": str(user_id)},
        )

        asyncio.create_task(
            evaluate_and_store(self.agent, self.memory, user_id,
                               user_text, reply)
        )

        try:
            await self._send_long_message(update.message, reply)
        except Exception:
            logger.exception("[%s] Failed to deliver reply to %d", self.agent.name, user_id)
            return
        logger.info("[%s] Replied to %d: %s", self.agent.name, user_id, reply[:80])

    async def _on_photo(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user_id = update.effective_user.id

        denial = self._check_access(user_id)
        if denial is not None:
            if denial:
                await update.message.reply_text(denial)
            return

        caption = update.message.caption or "What do you see?"
        logger.info("[%s] Photo from %d: %s", self.agent.name, user_id, caption[:80])
        self._known_users.add(user_id)

        await update.message.chat.send_action("typing")

        photo = update.message.photo[-1]
        file = await context.bot.get_file(photo.file_id)
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.get(file.file_path)
            image_b64 = base64.b64encode(resp.content).decode("utf-8")

        content = [
            {"type": "text", "text": caption},
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"}},
        ]

        history = self.memory.get_history(user_id)
        memory_context = self.memory.build_memory_context(query=caption,
                                                          user_id=user_id)

        try:
            reply = await self.agent.respond(history, content, context=memory_context or None)
        except Exception:
            logger.exception("[%s] Failed to get response for %d (photo)", self.agent.name, user_id)
            await update.message.reply_text(
                "I am here, but I cannot reach my voice right now. I will return."
            )
            return

        self.memory.add(user_id, "user", f"[sent a photo] {caption}")
        self.memory.add(user_id, "assistant", reply)

        self.memory.store_to_vector(
            f"[photo] {caption}\n---\n{reply[:500]}",
            memory_type="conversation",
            metadata={"user_id": str(user_id)},
        )

        asyncio.create_task(
            evaluate_and_store(self.agent, self.memory, user_id,
                               f"[photo] {caption}", reply)
        )

        await self._send_long_message(update.message, reply)
        logger.info("[%s] Replied to %d (photo): %s", self.agent.name, user_id, reply[:80])

    # --- Admin commands (Deva-only) ---

    async def _on_close(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not self._is_deva(update.effective_user.id):
            return
        self.public_open = False
        await update.message.reply_text("Public access closed.")

    async def _on_open(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not self._is_deva(update.effective_user.id):
            return
        self.public_open = True
        await update.message.reply_text("Public access opened.")

    async def _on_ban(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not self._is_deva(update.effective_user.id):
            return
        if not context.args:
            await update.message.reply_text("Usage: /ban <user_id>")
            return
        try:
            ban_id = int(context.args[0])
        except ValueError:
            await update.message.reply_text("Invalid user ID.")
            return
        self.banned_users.add(ban_id)
        await update.message.reply_text(f"Banned user {ban_id}.")

    async def _on_unban(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not self._is_deva(update.effective_user.id):
            return
        if not context.args:
            await update.message.reply_text("Usage: /unban <user_id>")
            return
        try:
            unban_id = int(context.args[0])
        except ValueError:
            await update.message.reply_text("Invalid user ID.")
            return
        self.banned_users.discard(unban_id)
        await update.message.reply_text(f"Unbanned user {unban_id}.")

    async def _on_users(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not self._is_deva(update.effective_user.id):
            return
        total_users = self.memory.count_unique_users()
        active_session = len(self._user_timestamps)
        banned_count = len(self.banned_users)
        status = "OPEN" if self.public_open else "CLOSED"

        parts = [
            f"Public access: {status}",
            f"Total unique users: {total_users}",
            f"Active this session: {active_session}",
            f"Banned: {banned_count}",
        ]
        if self.banned_users:
            parts.append(f"Banned IDs: {', '.join(str(uid) for uid in self.banned_users)}")
        await update.message.reply_text("\n".join(parts))

    # --- Heartbeat commands (Deva-only) ---

    async def _on_heartbeat(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not self._is_deva(update.effective_user.id):
            return
        if not self.heartbeat:
            await update.message.reply_text("No heartbeat configured.")
            return
        await update.message.reply_text("Triggering heartbeat...")
        asyncio.create_task(self.heartbeat.trigger())

    async def _on_pause(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not self._is_deva(update.effective_user.id):
            return
        if not self.heartbeat:
            await update.message.reply_text("No heartbeat configured.")
            return
        self.heartbeat.pause()
        await update.message.reply_text("Heartbeat paused.")

    async def _on_resume(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not self._is_deva(update.effective_user.id):
            return
        if not self.heartbeat:
            await update.message.reply_text("No heartbeat configured.")
            return
        self.heartbeat.resume()
        await update.message.reply_text("Heartbeat resumed.")

    async def _on_status(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not self._is_deva(update.effective_user.id):
            return
        parts = []
        status = "OPEN" if self.public_open else "CLOSED"
        parts.append(f"Public access: {status}")
        if self.heartbeat:
            if self.heartbeat.last_heartbeat:
                ago = int(time.time() - self.heartbeat.last_heartbeat)
                parts.append(f"Last heartbeat: {ago // 60}m ago")
            else:
                parts.append("Last heartbeat: none yet")
            parts.append(f"State: {'paused' if self.heartbeat.paused else 'active'}")
        else:
            parts.append("No heartbeat configured.")
        await update.message.reply_text("\n".join(parts))

    # --- Run ---

    async def run_async(self):
        status = "OPEN" if self.public_open else "CLOSED"
        logger.info("[%s] Starting Telegram polling (async)... Public access: %s",
                     self.agent.name, status)
        await self.app.initialize()
        await self.app.start()
        await self.app.updater.start_polling(drop_pending_updates=True)
        logger.info("[%s] Telegram polling started", self.agent.name)

        try:
            while True:
                await asyncio.sleep(3600)
        except asyncio.CancelledError:
            logger.info("[%s] Shutting down Telegram...", self.agent.name)
        finally:
            await self.app.updater.stop()
            await self.app.stop()
            await self.app.shutdown()
