import html
import logging
import os
import re
import traceback
import warnings

from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
    Update,
)
from telegram.constants import ParseMode
from telegram.error import BadRequest
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    PicklePersistence,
    filters,
)
from telegram.warnings import PTBUserWarning

try:  # необязательно: подхватываем переменные из файла .env, если он есть
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

import db
from catalog import (
    CATEGORIES,
    DELIVERY_PRICE,
    FREE_DELIVERY_FROM,
    MAX_QTY,
    MIN_ORDER,
    PRODUCTS,
    cart_totals,
    products_in,
)

TOKEN = os.getenv("TOKEN")
if not TOKEN:
    raise ValueError("🔥 TOKEN не найден! Задай переменную окружения TOKEN.")

# Чат, куда падают новые заказы (твой user id или id группы). Узнать свой id: @userinfobot
ADMIN_CHAT_ID = int(os.getenv("ADMIN_CHAT_ID", "0")) or None
# Телефон магазина для раздела «Инфо». Пока тестовый (555-01xx — зарезервированные
# в США «киношные» номера), настоящий задаётся переменной SHOP_PHONE.
SHOP_PHONE = os.getenv("SHOP_PHONE", "+1 (424) 555-0123").strip()

logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)
# ConversationHandler ругается на CallbackQueryHandler при per_message=False — нам так и надо
warnings.filterwarnings("ignore", message=".*per_message.*", category=PTBUserWarning)

# Покупательские обработчики работают только в личке и только на новые сообщения
# (не на отредактированные — там update.message пустой, и бот падал).
PRIVATE = filters.ChatType.PRIVATE & filters.UpdateType.MESSAGE

# Кнопки главного меню
BTN_CATALOG = "🛍 Каталог"
BTN_CART = "🛒 Корзина"
BTN_ORDERS = "📦 Мои заказы"
BTN_INFO = "ℹ Инфо"
BTN_CANCEL = "❌ Отмена"
BTN_SKIP = "➡ Пропустить"
BTN_CONFIRM = "✅ Подтвердить заказ"

MAIN_MENU = ReplyKeyboardMarkup(
    [[KeyboardButton(BTN_CATALOG), KeyboardButton(BTN_CART)],
     [KeyboardButton(BTN_ORDERS), KeyboardButton(BTN_INFO)]],
    resize_keyboard=True,
)

# Шаги оформления заказа
NAME, PHONE, ADDRESS, COMMENT, CONFIRM = range(5)


# === ВСПОМОГАТЕЛЬНОЕ ===
def get_cart(context: ContextTypes.DEFAULT_TYPE) -> dict[str, int]:
    cart = context.user_data.setdefault("cart", {})
    # Если товар убрали из каталога — выкидываем его из корзины
    for pid in [pid for pid in cart if pid not in PRODUCTS]:
        del cart[pid]
    return cart


def cart_count(cart: dict[str, int]) -> int:
    return sum(cart.values())


def money(amount: int) -> str:
    return f"${amount}"


async def safe_edit(query, text: str, markup: InlineKeyboardMarkup | None = None) -> None:
    """Редактирует сообщение, игнорируя ошибку 'message is not modified'."""
    try:
        await query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=markup)
    except BadRequest as e:
        if "not modified" not in str(e).lower():
            raise


def cart_text(cart: dict[str, int]) -> str:
    if not cart:
        return "🛒 <b>Корзина пуста</b>\n\nЗагляни в каталог — там вкусно 🥟"
    lines = ["🛒 <b>Твоя корзина:</b>\n"]
    for pid, qty in cart.items():
        p = PRODUCTS[pid]
        lines.append(f"• {html.escape(p['name'])} ({p['weight']}) — {qty} × {money(p['price'])} = <b>{money(p['price'] * qty)}</b>")
    subtotal, delivery, total = cart_totals(cart)
    lines.append(f"\nТовары: {money(subtotal)}")
    lines.append(f"Доставка: {'бесплатно 🎉' if delivery == 0 else money(delivery)}")
    if delivery:
        lines.append(f"<i>До бесплатной доставки осталось {money(FREE_DELIVERY_FROM - subtotal)}</i>")
    lines.append(f"\n💰 <b>Итого: {money(total)}</b>")
    if subtotal < MIN_ORDER:
        lines.append(f"\n⚠ Минимальный заказ — {money(MIN_ORDER)}")
    return "\n".join(lines)


def cart_keyboard(cart: dict[str, int]) -> InlineKeyboardMarkup:
    rows = []
    for pid, qty in cart.items():
        rows.append([
            InlineKeyboardButton("➖", callback_data=f"cdec:{pid}"),
            InlineKeyboardButton(f"{PRODUCTS[pid]['name']} × {qty}", callback_data=f"prod:{pid}"),
            InlineKeyboardButton("➕", callback_data=f"cinc:{pid}"),
        ])
    if cart:
        rows.append([InlineKeyboardButton("🗑 Очистить", callback_data="cart_clear"),
                     InlineKeyboardButton("✅ Оформить", callback_data="checkout")])
    rows.append([InlineKeyboardButton("🛍 В каталог", callback_data="cats")])
    return InlineKeyboardMarkup(rows)


def categories_keyboard(cart: dict[str, int]) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(title, callback_data=f"cat:{cid}")] for cid, title in CATEGORIES.items()]
    rows.append([InlineKeyboardButton(f"🛒 Корзина ({cart_count(cart)})", callback_data="cart")])
    return InlineKeyboardMarkup(rows)


def category_keyboard(cid: str, cart: dict[str, int]) -> InlineKeyboardMarkup:
    rows = []
    for pid, p in products_in(cid):
        mark = f" ✅{cart[pid]}" if pid in cart else ""
        rows.append([InlineKeyboardButton(f"{p['name']} — {money(p['price'])}{mark}", callback_data=f"prod:{pid}")])
    rows.append([InlineKeyboardButton("⬅ Категории", callback_data="cats"),
                 InlineKeyboardButton(f"🛒 Корзина ({cart_count(cart)})", callback_data="cart")])
    return InlineKeyboardMarkup(rows)


def product_text(pid: str, cart: dict[str, int]) -> str:
    p = PRODUCTS[pid]
    text = (
        f"<b>{html.escape(p['name'])}</b>\n"
        f"{CATEGORIES[p['category']]}\n\n"
        f"{html.escape(p['desc'])}\n\n"
        f"⚖ {p['weight']}\n"
        f"💵 <b>{money(p['price'])}</b>"
    )
    if pid in cart:
        text += f"\n\n🛒 В корзине: <b>{cart[pid]} шт</b> на {money(cart[pid] * p['price'])}"
    return text


def product_keyboard(pid: str, cart: dict[str, int]) -> InlineKeyboardMarkup:
    qty = cart.get(pid, 0)
    rows = [
        [InlineKeyboardButton("➖", callback_data=f"dec:{pid}"),
         InlineKeyboardButton(f"{qty} шт", callback_data="noop"),
         InlineKeyboardButton("➕", callback_data=f"inc:{pid}")],
        [InlineKeyboardButton("⬅ Назад", callback_data=f"cat:{PRODUCTS[pid]['category']}"),
         InlineKeyboardButton(f"🛒 Корзина ({cart_count(cart)})", callback_data="cart")],
    ]
    return InlineKeyboardMarkup(rows)


def change_qty(cart: dict[str, int], pid: str, delta: int) -> bool:
    """Меняет количество. Возвращает False, если упёрлись в лимит."""
    new = cart.get(pid, 0) + delta
    if new > MAX_QTY:
        return False
    if new <= 0:
        cart.pop(pid, None)
    else:
        cart[pid] = new
    return True


def order_text(order: dict, for_admin: bool = False) -> str:
    lines = [f"📦 <b>Заказ №{order['id']}</b> — {db.STATUSES[order['status']]}",
             f"🕒 {order['created_at']}\n"]
    for item in order["items"]:
        lines.append(f"• {html.escape(item['name'])} — {item['qty']} × {money(item['price'])}")
    delivery = "бесплатно" if order["delivery"] == 0 else money(order["delivery"])
    lines.append(f"\nДоставка: {delivery}")
    lines.append(f"💰 <b>Итого: {money(order['total'])}</b>")
    if for_admin:
        user = f"@{order['username']}" if order["username"] else f"id {order['user_id']}"
        lines.append(
            f"\n👤 {html.escape(order['name'])} ({html.escape(user)})\n"
            f"📞 {html.escape(order['phone'])}\n"
            f"📍 {html.escape(order['address'])}"
        )
        if order["comment"]:
            lines.append(f"💬 {html.escape(order['comment'])}")
    return "\n".join(lines)


def admin_keyboard(order_id: int, current: str = "new") -> InlineKeyboardMarkup:
    # Показываем все статусы, кроме текущего: так можно исправить случайное нажатие
    buttons = [InlineKeyboardButton(title, callback_data=f"adm:{order_id}:{status}")
               for status, title in db.STATUSES.items() if status not in ("new", current)]
    return InlineKeyboardMarkup([buttons[i:i + 2] for i in range(0, len(buttons), 2)])


# === ГЛАВНОЕ МЕНЮ ===
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "<b>Пельмени ЛА</b> 🥟\nСвежие, как у бабушки! Лепим вручную, доставляем по Лос-Анджелесу.\n\n"
        "Жми <b>🛍 Каталог</b>, чтобы выбрать вкусняшки.",
        parse_mode=ParseMode.HTML, reply_markup=MAIN_MENU,
    )


async def show_info(update: Update, context: ContextTypes.DEFAULT_TYPE):
    lines = [
        "ℹ <b>Информация</b>\n",
        f"🚚 Доставка по LA — <b>{money(DELIVERY_PRICE)}</b>, от {money(FREE_DELIVERY_FROM)} — бесплатно",
        f"🛒 Минимальный заказ — {money(MIN_ORDER)}",
        "⏳ Готовим и везём ~2 часа",
    ]
    if SHOP_PHONE:
        lines.append(f"📞 {html.escape(SHOP_PHONE)}")
    lines += [
        "💳 Оплата при получении (наличные / карта)",
        "❄ Пельмени замороженные — храни в морозилке до 3 месяцев",
    ]
    await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)


async def show_catalog(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("🛍 <b>Каталог</b>\n\nВыбери категорию:", parse_mode=ParseMode.HTML,
                                    reply_markup=categories_keyboard(get_cart(context)))


async def show_cart(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cart = get_cart(context)
    await update.message.reply_text(cart_text(cart), parse_mode=ParseMode.HTML, reply_markup=cart_keyboard(cart))


async def show_orders(update: Update, context: ContextTypes.DEFAULT_TYPE):
    orders = db.user_orders(update.effective_user.id)
    if not orders:
        await update.message.reply_text("📦 У тебя пока нет заказов. Самое время исправить 😉")
        return
    # Telegram режет сообщения длиннее 4096 символов — добавляем заказы, пока влезают
    text = ""
    for o in orders:
        part = order_text(o)
        candidate = f"{text}\n\n➖➖➖➖➖\n\n{part}" if text else part
        if len(candidate) > 4000:
            break
        text = candidate
    await update.message.reply_text(text, parse_mode=ParseMode.HTML)


async def unknown(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("🤔 Не понял. Пользуйся кнопками внизу 👇", reply_markup=MAIN_MENU)


async def unknown_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("🤔 Нет такой команды. Есть /catalog, /cart, /orders, /info")


# === INLINE-КНОПКИ КАТАЛОГА И КОРЗИНЫ ===
async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    data = query.data
    cart = get_cart(context)
    action, _, arg = data.partition(":")

    if action == "noop":
        await query.answer()
        return

    if action == "cats":
        await query.answer()
        await safe_edit(query, "🛍 <b>Каталог</b>\n\nВыбери категорию:", categories_keyboard(cart))
        return

    if action == "cat" and arg in CATEGORIES:
        await query.answer()
        await safe_edit(query, f"<b>{CATEGORIES[arg]}</b>\n\nВыбери товар:", category_keyboard(arg, cart))
        return

    if action == "cart":
        await query.answer()
        await safe_edit(query, cart_text(cart), cart_keyboard(cart))
        return

    if action == "cart_clear":
        cart.clear()
        await query.answer("Корзина очищена")
        await safe_edit(query, cart_text(cart), cart_keyboard(cart))
        return

    if arg not in PRODUCTS:
        await query.answer("Этого товара больше нет 😢", show_alert=True)
        return

    if action == "prod":
        await query.answer()
    elif action in ("inc", "cinc"):
        if not change_qty(cart, arg, +1):
            await query.answer(f"Максимум {MAX_QTY} шт одной позиции", show_alert=True)
            return
        await query.answer(f"➕ {PRODUCTS[arg]['name']}")
    elif action in ("dec", "cdec"):
        change_qty(cart, arg, -1)
        await query.answer()
    else:
        await query.answer()
        return

    # Кнопки из корзины обновляют корзину, остальные — карточку товара
    if action in ("cinc", "cdec"):
        await safe_edit(query, cart_text(cart), cart_keyboard(cart))
    else:
        await safe_edit(query, product_text(arg, cart), product_keyboard(arg, cart))


# === ОФОРМЛЕНИЕ ЗАКАЗА ===
def cancel_keyboard(*extra: KeyboardButton) -> ReplyKeyboardMarkup:
    rows = [[b] for b in extra] + [[KeyboardButton(BTN_CANCEL)]]
    return ReplyKeyboardMarkup(rows, resize_keyboard=True)


async def checkout_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    cart = get_cart(context)
    if not cart:
        await query.answer("Корзина пуста", show_alert=True)
        return ConversationHandler.END
    subtotal, _, _ = cart_totals(cart)
    if subtotal < MIN_ORDER:
        await query.answer(f"Минимальный заказ — {money(MIN_ORDER)}. Добавь ещё на {money(MIN_ORDER - subtotal)}",
                           show_alert=True)
        return ConversationHandler.END

    await query.answer()
    context.user_data["checkout"] = {}
    saved_name = context.user_data.get("last_name") or update.effective_user.first_name
    await query.message.reply_text(
        "📝 <b>Оформление заказа</b>\n\nКак к тебе обращаться?",
        parse_mode=ParseMode.HTML,
        reply_markup=cancel_keyboard(KeyboardButton(saved_name)) if saved_name else cancel_keyboard(),
    )
    return NAME


async def checkout_name(update: Update, context: ContextTypes.DEFAULT_TYPE):
    name = update.message.text.strip()
    if not 2 <= len(name) <= 50:
        await update.message.reply_text("Имя должно быть от 2 до 50 символов. Попробуй ещё раз:")
        return NAME
    context.user_data["checkout"]["name"] = name

    extra = [KeyboardButton("📱 Отправить мой номер", request_contact=True)]
    if context.user_data.get("last_phone"):
        extra.insert(0, KeyboardButton(context.user_data["last_phone"]))
    await update.message.reply_text("📞 Телефон для связи? Нажми кнопку или напиши номер:",
                                    reply_markup=cancel_keyboard(*extra))
    return PHONE


async def checkout_phone(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.message.contact:
        contact = update.message.contact
        if contact.user_id and contact.user_id != update.effective_user.id:
            await update.message.reply_text("Нужен твой собственный номер 🙂 Нажми кнопку или напиши номер:")
            return PHONE
        phone = contact.phone_number
        if not phone.startswith("+"):
            phone = "+" + phone
    else:
        phone = update.message.text.strip()
    digits = re.sub(r"\D", "", phone)
    if not 7 <= len(digits) <= 15:
        await update.message.reply_text("Что-то не похоже на номер 🤔 Пример: <code>+1 424 555 1234</code>",
                                        parse_mode=ParseMode.HTML)
        return PHONE
    context.user_data["checkout"]["phone"] = phone

    extra = [KeyboardButton(context.user_data["last_address"])] if context.user_data.get("last_address") else []
    await update.message.reply_text("📍 Адрес доставки? (улица, дом, квартира, город)",
                                    reply_markup=cancel_keyboard(*extra))
    return ADDRESS


async def checkout_address(update: Update, context: ContextTypes.DEFAULT_TYPE):
    address = update.message.text.strip()
    if len(address) < 8 or not re.search(r"\d", address):
        await update.message.reply_text("Адрес слишком короткий. Пример: <i>1234 Sunset Blvd, apt 5, Los Angeles</i>",
                                        parse_mode=ParseMode.HTML)
        return ADDRESS
    context.user_data["checkout"]["address"] = address
    await update.message.reply_text("💬 Комментарий к заказу? (код домофона, время доставки и т.п.)",
                                    reply_markup=cancel_keyboard(KeyboardButton(BTN_SKIP)))
    return COMMENT


async def checkout_comment(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    context.user_data["checkout"]["comment"] = "" if text == BTN_SKIP else text[:500]

    return await send_summary(update, context)


async def send_summary(update: Update, context: ContextTypes.DEFAULT_TYPE):
    co = context.user_data["checkout"]
    cart = get_cart(context)
    # Запоминаем корзину, которую клиент увидел, — подтверждать будем именно её
    co["cart_snapshot"] = dict(cart)
    summary = cart_text(cart).replace("🛒 <b>Твоя корзина:</b>", "🧾 <b>Проверь заказ:</b>")
    summary += (
        f"\n\n👤 {html.escape(co['name'])}\n"
        f"📞 {html.escape(co['phone'])}\n"
        f"📍 {html.escape(co['address'])}"
    )
    if co["comment"]:
        summary += f"\n💬 {html.escape(co['comment'])}"
    summary += "\n\n💳 Оплата при получении. Всё верно?"
    await update.message.reply_text(summary, parse_mode=ParseMode.HTML,
                                    reply_markup=cancel_keyboard(KeyboardButton(BTN_CONFIRM)))
    return CONFIRM


async def checkout_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cart = get_cart(context)
    co = context.user_data.pop("checkout", None)
    if not cart or not co:
        await update.message.reply_text("Корзина пуста — нечего оформлять.", reply_markup=MAIN_MENU)
        return ConversationHandler.END
    if co.get("cart_snapshot") != cart:
        # Корзину поменяли кнопками ➕/➖, пока шло оформление — показываем сводку заново
        context.user_data["checkout"] = co
        await update.message.reply_text("⚠ Корзина изменилась, пока ты оформлял заказ. Проверь ещё раз:")
        return await send_summary(update, context)
    subtotal, delivery, total = cart_totals(cart)
    if subtotal < MIN_ORDER:
        await update.message.reply_text(f"Минимальный заказ — {money(MIN_ORDER)}. Добавь ещё товаров в корзину.",
                                        reply_markup=MAIN_MENU)
        return ConversationHandler.END

    items = [{"name": PRODUCTS[pid]["name"], "price": PRODUCTS[pid]["price"], "qty": qty} for pid, qty in cart.items()]
    user = update.effective_user
    order_id = db.create_order(user.id, user.username, co["name"], co["phone"], co["address"], co["comment"],
                               items, subtotal, delivery, total)

    # Запоминаем данные, чтобы в следующий раз подставить их одной кнопкой
    context.user_data.update(last_name=co["name"], last_phone=co["phone"], last_address=co["address"])
    cart.clear()

    order = db.get_order(order_id)
    await update.message.reply_text(
        f"✅ <b>Заказ №{order_id} принят!</b>\n\n"
        "Скоро свяжемся для подтверждения. Готовим и везём ~2 часа.\n"
        "Статус можно посмотреть в «📦 Мои заказы».",
        parse_mode=ParseMode.HTML, reply_markup=MAIN_MENU,
    )

    if ADMIN_CHAT_ID:
        try:
            await context.bot.send_message(ADMIN_CHAT_ID, "🔔 <b>НОВЫЙ ЗАКАЗ</b>\n\n" + order_text(order, for_admin=True),
                                           parse_mode=ParseMode.HTML, reply_markup=admin_keyboard(order_id, order["status"]))
        except Exception:
            logging.exception("Не удалось отправить заказ №%s админу", order_id)
    return ConversationHandler.END


async def checkout_confirm_hint(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(f"Нажми «{BTN_CONFIRM}» или «{BTN_CANCEL}» 👇")
    return CONFIRM


async def checkout_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.pop("checkout", None)
    await update.message.reply_text("Оформление отменено. Корзина сохранена 🛒", reply_markup=MAIN_MENU)
    return ConversationHandler.END


# === АДМИНКА: СМЕНА СТАТУСА ЗАКАЗА ===
async def on_admin_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not ADMIN_CHAT_ID or query.message.chat_id != ADMIN_CHAT_ID:
        await query.answer("Нет доступа", show_alert=True)
        return

    _, order_id, status = query.data.split(":")
    order = db.get_order(int(order_id))
    if not order or status not in db.STATUSES:
        await query.answer("Заказ не найден", show_alert=True)
        return
    if order["status"] == status:
        await query.answer("Статус уже такой")
        return

    db.set_status(order["id"], status)
    order["status"] = status
    await query.answer(f"Статус: {db.STATUSES[status]}")
    await safe_edit(query, order_text(order, for_admin=True), admin_keyboard(order["id"], status))

    try:
        await context.bot.send_message(order["user_id"],
                                       f"🔔 Заказ №{order['id']}: статус изменён на <b>{db.STATUSES[status]}</b>",
                                       parse_mode=ParseMode.HTML)
    except Exception:
        logging.exception("Не удалось уведомить клиента о заказе №%s", order["id"])


async def admin_orders(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/admin в админ-чате — список незакрытых заказов с кнопками статусов."""
    if not ADMIN_CHAT_ID or update.effective_chat.id != ADMIN_CHAT_ID:
        return
    orders = db.active_orders()
    if not orders:
        await update.message.reply_text("✨ Открытых заказов нет")
        return
    for order in reversed(orders):
        await update.message.reply_text(order_text(order, for_admin=True), parse_mode=ParseMode.HTML,
                                        reply_markup=admin_keyboard(order["id"], order["status"]))


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE):
    logging.error("Ошибка при обработке апдейта", exc_info=context.error)
    if isinstance(update, Update) and update.effective_chat and update.effective_chat.type == "private":
        try:
            await context.bot.send_message(update.effective_chat.id,
                                           "😔 Что-то пошло не так. Попробуй ещё раз или нажми /start")
        except Exception:
            pass
    if ADMIN_CHAT_ID:
        tb = "".join(traceback.format_exception(None, context.error, context.error.__traceback__))
        try:
            await context.bot.send_message(ADMIN_CHAT_ID, f"⚠ Ошибка в боте:\n<pre>{html.escape(tb[-3500:])}</pre>",
                                           parse_mode=ParseMode.HTML)
        except Exception:
            logging.exception("Не удалось отправить ошибку админу")


# === ЗАПУСК ===
def build_app() -> Application:
    db.init_db()
    # update_interval=10: корзины сбрасываются на диск каждые 10 секунд, а не раз в минуту
    persistence = PicklePersistence(filepath=os.getenv("STATE_PATH", "bot_state.pickle"), update_interval=10)
    app = Application.builder().token(TOKEN).persistence(persistence).build()

    text_btn = lambda label: PRIVATE & filters.Text([label])  # noqa: E731
    cmd = lambda name, cb: CommandHandler(name, cb, filters=PRIVATE)  # noqa: E731
    step_text = PRIVATE & filters.TEXT & ~filters.COMMAND & ~filters.Text([BTN_CANCEL])

    checkout = ConversationHandler(
        entry_points=[CallbackQueryHandler(checkout_start, pattern="^checkout$")],
        states={
            NAME: [MessageHandler(step_text, checkout_name)],
            PHONE: [MessageHandler((PRIVATE & filters.CONTACT) | step_text, checkout_phone)],
            ADDRESS: [MessageHandler(step_text, checkout_address)],
            COMMENT: [MessageHandler(step_text, checkout_comment)],
            CONFIRM: [MessageHandler(text_btn(BTN_CONFIRM), checkout_confirm),
                      MessageHandler(step_text, checkout_confirm_hint)],
        },
        fallbacks=[cmd("cancel", checkout_cancel), MessageHandler(text_btn(BTN_CANCEL), checkout_cancel),
                   cmd("start", checkout_cancel)],
        name="checkout",
        persistent=True,
        allow_reentry=True,
    )

    app.add_handler(checkout)
    app.add_handler(cmd("start", start))
    app.add_handler(cmd("catalog", show_catalog))
    app.add_handler(cmd("cart", show_cart))
    app.add_handler(cmd("orders", show_orders))
    app.add_handler(cmd("info", show_info))
    app.add_handler(CommandHandler("admin", admin_orders, filters=filters.UpdateType.MESSAGE))
    app.add_handler(MessageHandler(text_btn(BTN_CATALOG), show_catalog))
    app.add_handler(MessageHandler(text_btn(BTN_CART), show_cart))
    app.add_handler(MessageHandler(text_btn(BTN_ORDERS), show_orders))
    app.add_handler(MessageHandler(text_btn(BTN_INFO), show_info))
    app.add_handler(MessageHandler(text_btn(BTN_CANCEL), start))
    app.add_handler(CallbackQueryHandler(on_admin_button, pattern=r"^adm:"))
    app.add_handler(CallbackQueryHandler(on_button))
    app.add_handler(MessageHandler(PRIVATE & filters.COMMAND, unknown_command))
    app.add_handler(MessageHandler(PRIVATE & ~filters.COMMAND, unknown))
    app.add_error_handler(on_error)
    return app


def main():
    app = build_app()
    print("🚀 Магазин «Пельмени ЛА» запущен!")
    # Отредактированные сообщения и прочие типы апдейтов боту не нужны
    app.run_polling(allowed_updates=[Update.MESSAGE, Update.CALLBACK_QUERY])


if __name__ == "__main__":
    main()
