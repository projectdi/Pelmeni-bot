"""Прогон бота без Telegram: подменяем сетевые вызовы и шлём апдейты в Application.

Запуск: TOKEN=1:test python -m pytest tests
"""
import asyncio
import datetime as dt
import importlib
import os
import sys
from unittest.mock import AsyncMock, patch

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from telegram import Bot, CallbackQuery, Chat, Contact, Message, Update, User  # noqa: E402

ADMIN = -100500
CLIENT = User(42, "Ivan", False, username="ivan")
ADMIN_USER = User(7, "Admin", False)


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("TOKEN", "1:test")
    monkeypatch.setenv("ADMIN_CHAT_ID", str(ADMIN))
    monkeypatch.setenv("DB_PATH", str(tmp_path / "orders.db"))
    monkeypatch.setenv("STATE_PATH", str(tmp_path / "state.pickle"))
    import db
    import Bot as bot_module
    importlib.reload(db)
    importlib.reload(bot_module)
    return bot_module, db


class Harness:
    def __init__(self, app):
        self.app = app
        self.n = 0
        self.sent = []      # (chat_id, text, markup) всего, что бот отправил

    def _next(self):
        self.n += 1
        return self.n

    def _msg(self, chat, user, text=None, contact=None):
        m = Message(self._next(), dt.datetime.now(dt.timezone.utc), chat, from_user=user, text=text, contact=contact)
        if text and text.startswith("/"):
            from telegram import MessageEntity
            m = Message(m.message_id, m.date, chat, from_user=user, text=text,
                        entities=[MessageEntity("bot_command", 0, len(text.split()[0]))])
        m.set_bot(self.app.bot)
        return m

    async def text(self, text, user=CLIENT, chat=None, edited=False):
        chat = chat or Chat(user.id, "private")
        m = self._msg(chat, user, text=text)
        upd = Update(self._next(), edited_message=m) if edited else Update(self._next(), message=m)
        await self.app.process_update(upd)

    async def contact(self, phone, user_id):
        chat = Chat(CLIENT.id, "private")
        m = self._msg(chat, CLIENT, contact=Contact(phone, "X", user_id=user_id))
        await self.app.process_update(Update(self._next(), message=m))

    async def press(self, data, user=CLIENT, chat=None):
        chat = chat or Chat(user.id, "private")
        m = self._msg(chat, User(1, "bot", True), text="old")
        q = CallbackQuery(str(self._next()), user, "x", message=m, data=data)
        q.set_bot(self.app.bot)
        await self.app.process_update(Update(self._next(), callback_query=q))

    def last(self, chat_id=CLIENT.id):
        return [t for c, t, _ in self.sent if c == chat_id][-1]


def run(coro):
    return asyncio.run(coro)


async def make(bot_module):
    app = bot_module.build_app()
    h = Harness(app)

    async def send_message(self, chat_id, text, *a, **kw):
        h.sent.append((chat_id, text, kw.get("reply_markup")))

    async def reply_text(self, text, *a, **kw):
        h.sent.append((self.chat_id, text, kw.get("reply_markup")))

    async def edit(self, text, *a, **kw):
        h.sent.append((self.message.chat_id, text, kw.get("reply_markup")))

    patches = [
        patch.object(Bot, "get_me", AsyncMock(return_value=User(1, "bot", True, username="pelmeni_bot"))),
        patch.object(Bot, "send_message", send_message),
        patch.object(Message, "reply_text", reply_text),
        patch.object(CallbackQuery, "edit_message_text", edit),
        patch.object(CallbackQuery, "answer", AsyncMock()),
    ]
    for p in patches:
        p.start()
    await app.initialize()
    app.bot._bot_user = User(1, "bot", True, username="pelmeni_bot")  # get_me подменён, задаём вручную
    return h, patches


async def finish(h, patches):
    await h.app.shutdown()
    for p in patches:
        p.stop()


def test_full_order_and_admin(env):
    bot_module, db = env

    async def scenario():
        h, patches = await make(bot_module)
        try:
            await h.text("/start")
            assert "Pelmeni LA" in h.last() and "Пельмени ЛА" in h.last()
            await h.text(bot_module.BTN_INFO)
            assert "555-0123" in h.last() and "1488" not in h.last()

            await h.press("inc:classic")
            await h.press("checkout")                             # $12 < минимума $40
            assert db.get_order(1) is None
            for _ in range(3):
                await h.press("inc:classic")
            await h.press("checkout")
            await h.text("Иван")
            await h.contact("+15550001111", user_id=999)          # чужой контакт
            assert "own number" in h.last()
            await h.contact("15550001111", user_id=CLIENT.id)
            await h.text("1234 Sunset Blvd, Los Angeles")
            await h.text(bot_module.BTN_SKIP)
            assert "review your order" in h.last() and "4 lb" in h.last()

            await h.press("inc:classic")                          # поменял корзину посреди оформления
            await h.text(bot_module.BTN_CONFIRM)
            assert "cart changed" in "".join(t for _, t, _ in h.sent[-2:])
            await h.text(bot_module.BTN_CONFIRM)
            assert "Order #1 received" in h.last()

            order = db.get_order(1)
            assert order["total"] == 12 * 5 and order["delivery"] == 0 and order["phone"] == "+15550001111"
            assert "NEW ORDER" in h.last(ADMIN) and "5 lb" in h.last(ADMIN)

            admin_chat = Chat(ADMIN, "supergroup")
            await h.press("adm:1:done", user=ADMIN_USER, chat=admin_chat)
            assert db.get_order(1)["status"] == "done"
            # кнопки остаются — можно откатить ошибочный статус
            await h.press("adm:1:accepted", user=ADMIN_USER, chat=admin_chat)
            assert db.get_order(1)["status"] == "accepted"
            assert "Preparing" in h.last()

            await h.text("/admin", user=ADMIN_USER, chat=admin_chat)
            assert "Order #1" in h.last(ADMIN)
        finally:
            await finish(h, patches)

    run(scenario())


def test_edited_and_group_messages_are_ignored(env):
    bot_module, _ = env

    async def scenario():
        h, patches = await make(bot_module)
        try:
            await h.text("привет", edited=True)                   # раньше тут падало
            await h.text("спасибо", user=ADMIN_USER, chat=Chat(ADMIN, "supergroup"))
            assert h.sent == []                                   # ни ошибок, ни «Не понял»
            await h.text("/nope")
            assert "Unknown command" in h.last()
            await h.text("🛍 Каталог")                          # старая русская кнопка
            assert "Menu updated" in h.last()
        finally:
            await finish(h, patches)

    run(scenario())


def test_order_time_in_shop_timezone(env):
    _, db = env
    db.init_db()
    oid = db.create_order(1, None, "A", "+1", "addr 1", "", [], 20, 5, 25)
    created = dt.datetime.strptime(db.get_order(oid)["created_at"], "%Y-%m-%d %H:%M")
    la_now = dt.datetime.now(db.TZ).replace(tzinfo=None)
    assert abs((la_now - created).total_seconds()) < 120


def test_network_errors_do_not_spam_admin(env):
    bot_module, _ = env
    from types import SimpleNamespace
    from telegram.error import NetworkError

    async def scenario():
        h, patches = await make(bot_module)
        try:
            await bot_module.on_error(None, SimpleNamespace(error=NetworkError("Bad Gateway"), bot=h.app.bot))
            assert h.sent == []
            await bot_module.on_error(None, SimpleNamespace(error=ValueError("boom"), bot=h.app.bot))
            assert "boom" in h.last(ADMIN)
        finally:
            await finish(h, patches)

    run(scenario())
