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
from telegram.error import BadRequest, NetworkError, TimedOut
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
    price_label,
    products_in,
    unit_label,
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
BTN_CATALOG = "🛍 Menu (Каталог)"
BTN_CART = "🛒 Cart (Корзина)"
BTN_ORDERS = "📦 My orders (Мои заказы)"
BTN_INFO = "ℹ Info (Инфо)"
BTN_CANCEL = "❌ Cancel (Отмена)"
BTN_SKIP = "➡ Skip (Пропустить)"
BTN_CONFIRM = "✅ Place order (Подтвердить)"

# Старые русские кнопки, которые могли остаться у пользователей в клавиатуре
LEGACY_BTNS = {"🛍 Каталог": "catalog", "🛒 Корзина": "cart", "📦 Мои заказы": "orders", "ℹ Инфо": "info"}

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


def tr(en: str, ru: str) -> str:
    """Английский текст + русский перевод в скобках курсивом (для HTML-сообщений).
    Telegram не умеет уменьшать шрифт, поэтому русский выделяем курсивом."""
    return f"{en} <i>({ru})</i>"


def bt(en: str, ru: str) -> str:
    """То же для кнопок и всплывающих уведомлений — там форматирование не работает."""
    return f"{en} ({ru})"


def pname(pid: str) -> str:
    p = PRODUCTS[pid]
    return tr(f"<b>{html.escape(p['name'])}</b>", html.escape(p["name_ru"]))


def cat_title(cid: str, html_mode: bool = True) -> str:
    en, ru = CATEGORIES[cid]
    return tr(f"<b>{html.escape(en)}</b>", html.escape(ru)) if html_mode else bt(en, ru)


def qty_label(pid: str, qty: int) -> str:
    return f"{qty} {unit_label(pid, qty)}"


async def safe_edit(query, text: str, markup: InlineKeyboardMarkup | None = None) -> None:
    """Редактирует сообщение, игнорируя ошибку 'message is not modified'."""
    try:
        await query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=markup)
    except BadRequest as e:
        if "not modified" not in str(e).lower():
            raise


def cart_text(cart: dict[str, int]) -> str:
    if not cart:
        return (tr("🛒 <b>Your cart is empty</b>", "Корзина пуста") + "\n\n"
                + tr("Check out the menu, it's delicious 🥟", "Загляни в каталог — там вкусно"))
    lines = [tr("🛒 <b>Your cart</b>", "Твоя корзина") + "\n"]
    for pid, qty in cart.items():
        p = PRODUCTS[pid]
        lines.append(f"• {pname(pid)} — {qty_label(pid, qty)} × {price_label(pid)} = <b>{money(p['price'] * qty)}</b>")
    subtotal, delivery, total = cart_totals(cart)
    lines.append("\n" + tr("Subtotal", "Товары") + f": {money(subtotal)}")
    lines.append(tr("Delivery", "Доставка") + ": "
                 + (tr("FREE 🎉", "бесплатно") if delivery == 0 else money(delivery)))
    if delivery:
        lines.append(tr(f"Add {money(FREE_DELIVERY_FROM - subtotal)} more for free delivery",
                        f"до бесплатной доставки {money(FREE_DELIVERY_FROM - subtotal)}"))
    lines.append("\n💰 " + tr(f"<b>Total: {money(total)}</b>", "Итого"))
    if subtotal < MIN_ORDER:
        lines.append("\n⚠ " + tr(f"Minimum order is {money(MIN_ORDER)}", f"минимальный заказ {money(MIN_ORDER)}"))
    return "\n".join(lines)


def cart_keyboard(cart: dict[str, int]) -> InlineKeyboardMarkup:
    rows = []
    for pid, qty in cart.items():
        rows.append([
            InlineKeyboardButton("➖", callback_data=f"cdec:{pid}"),
            InlineKeyboardButton(f"{PRODUCTS[pid]['name']} × {qty_label(pid, qty)}", callback_data=f"prod:{pid}"),
            InlineKeyboardButton("➕", callback_data=f"cinc:{pid}"),
        ])
    if cart:
        rows.append([InlineKeyboardButton(bt("🗑 Clear", "Очистить"), callback_data="cart_clear"),
                     InlineKeyboardButton(bt("✅ Checkout", "Оформить"), callback_data="checkout")])
    rows.append([InlineKeyboardButton(bt("🛍 Menu", "Каталог"), callback_data="cats")])
    return InlineKeyboardMarkup(rows)


def cart_btn(cart: dict[str, int]) -> str:
    return f"🛒 Cart · Корзина ({cart_count(cart)})"


def categories_keyboard(cart: dict[str, int]) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(cat_title(cid, html_mode=False), callback_data=f"cat:{cid}")] for cid in CATEGORIES]
    rows.append([InlineKeyboardButton(cart_btn(cart), callback_data="cart")])
    return InlineKeyboardMarkup(rows)


def category_keyboard(cid: str, cart: dict[str, int]) -> InlineKeyboardMarkup:
    rows = []
    for pid, p in products_in(cid):
        mark = f" ✅{cart[pid]}" if pid in cart else ""
        rows.append([InlineKeyboardButton(f"{p['name']} ({p['name_ru']}) — {price_label(pid)}{mark}",
                                          callback_data=f"prod:{pid}")])
    rows.append([InlineKeyboardButton(bt("⬅ Back", "Назад"), callback_data="cats"),
                 InlineKeyboardButton(cart_btn(cart), callback_data="cart")])
    return InlineKeyboardMarkup(rows)


def product_text(pid: str, cart: dict[str, int]) -> str:
    p = PRODUCTS[pid]
    text = (
        f"{pname(pid)}\n"
        f"{cat_title(p['category'])}\n\n"
        f"{tr(html.escape(p['desc']), html.escape(p['desc_ru']))}\n\n"
        f"💵 <b>{price_label(pid)}</b>"
    )
    if pid in cart:
        text += ("\n\n🛒 " + tr(f"In cart: <b>{qty_label(pid, cart[pid])}</b> = {money(cart[pid] * p['price'])}",
                                 "в корзине"))
    return text


def product_keyboard(pid: str, cart: dict[str, int]) -> InlineKeyboardMarkup:
    qty = cart.get(pid, 0)
    rows = [
        [InlineKeyboardButton("➖", callback_data=f"dec:{pid}"),
         InlineKeyboardButton(qty_label(pid, qty), callback_data="noop"),
         InlineKeyboardButton("➕", callback_data=f"inc:{pid}")],
        [InlineKeyboardButton(bt("⬅ Back", "Назад"), callback_data=f"cat:{PRODUCTS[pid]['category']}"),
         InlineKeyboardButton(cart_btn(cart), callback_data="cart")],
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
    lines = ["📦 " + tr(f"<b>Order #{order['id']}</b>", f"заказ №{order['id']}") + f" — {db.STATUSES[order['status']]}",
             f"🕒 {order['created_at']}\n"]
    for item in order["items"]:
        unit = f" {item['unit']}" if item.get("unit") else ""
        lines.append(f"• {html.escape(item['name'])} — {item['qty']}{unit} × {money(item['price'])}")
    delivery = tr("FREE", "бесплатно") if order["delivery"] == 0 else money(order["delivery"])
    lines.append("\n" + tr("Delivery", "Доставка") + f": {delivery}")
    lines.append("💰 " + tr(f"<b>Total: {money(order['total'])}</b>", "Итого"))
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
        tr("<b>Pelmeni LA</b> 🥟", "Пельмени ЛА") + "\n"
        + tr("Handmade Russian dumplings, delivered frozen across Los Angeles.",
             "Лепим вручную, доставляем замороженными по Лос-Анджелесу.") + "\n\n"
        + tr("Tap <b>🛍 Menu</b> to start your order.", "жми «Каталог», чтобы выбрать"),
        parse_mode=ParseMode.HTML, reply_markup=MAIN_MENU,
    )


async def show_info(update: Update, context: ContextTypes.DEFAULT_TYPE):
    lines = [
        "ℹ " + tr("<b>Info</b>", "Информация") + "\n",
        "🚚 " + tr(f"Delivery in LA: <b>{money(DELIVERY_PRICE)}</b>, FREE over {money(FREE_DELIVERY_FROM)}",
                  f"доставка {money(DELIVERY_PRICE)}, от {money(FREE_DELIVERY_FROM)} бесплатно"),
        "🛒 " + tr(f"Minimum order: <b>{money(MIN_ORDER)}</b>", f"минимальный заказ {money(MIN_ORDER)}"),
        "⚖ " + tr("Prices are per pound (lb)", "цены за фунт, 1 lb ≈ 454 г"),
        "⏳ " + tr("Delivery in about 2 hours", "привезём примерно за 2 часа"),
    ]
    if SHOP_PHONE:
        lines.append(f"📞 {html.escape(SHOP_PHONE)}")
    lines += [
        "💳 " + tr("Pay on delivery: cash or card", "оплата при получении, наличные или карта"),
        "❄ " + tr("Frozen, keeps up to 3 months in the freezer", "храни в морозилке до 3 месяцев"),
    ]
    await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)


MENU_TEXT = ("🛍 " + tr("<b>Menu</b>", "Каталог") + "\n\n"
             + tr("Choose a category:", "выбери категорию"))


async def show_catalog(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(MENU_TEXT, parse_mode=ParseMode.HTML,
                                    reply_markup=categories_keyboard(get_cart(context)))


async def show_cart(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cart = get_cart(context)
    await update.message.reply_text(cart_text(cart), parse_mode=ParseMode.HTML, reply_markup=cart_keyboard(cart))


async def show_orders(update: Update, context: ContextTypes.DEFAULT_TYPE):
    orders = db.user_orders(update.effective_user.id)
    if not orders:
        await update.message.reply_text("📦 " + tr("No orders yet. Time to fix that 😉", "заказов пока нет"),
                                        parse_mode=ParseMode.HTML)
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
    legacy = LEGACY_BTNS.get(update.message.text or "")
    if legacy:  # старая русская кнопка — выполняем действие и обновляем клавиатуру
        await {"catalog": show_catalog, "cart": show_cart, "orders": show_orders, "info": show_info}[legacy](update, context)
        await update.message.reply_text(tr("Menu updated 👇", "меню обновлено"), parse_mode=ParseMode.HTML,
                                        reply_markup=MAIN_MENU)
        return
    await update.message.reply_text("🤔 " + tr("Please use the buttons below 👇", "пользуйся кнопками внизу"),
                                    parse_mode=ParseMode.HTML, reply_markup=MAIN_MENU)


async def unknown_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("🤔 " + tr("Unknown command. Try /catalog, /cart, /orders, /info",
                                             "нет такой команды"), parse_mode=ParseMode.HTML)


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
        await safe_edit(query, MENU_TEXT, categories_keyboard(cart))
        return

    if action == "cat" and arg in CATEGORIES:
        await query.answer()
        await safe_edit(query, cat_title(arg) + "\n\n" + tr("Choose an item (prices per lb):", "выбери товар"),
                        category_keyboard(arg, cart))
        return

    if action == "cart":
        await query.answer()
        await safe_edit(query, cart_text(cart), cart_keyboard(cart))
        return

    if action == "cart_clear":
        cart.clear()
        await query.answer(bt("Cart cleared", "Корзина очищена"))
        await safe_edit(query, cart_text(cart), cart_keyboard(cart))
        return

    if arg not in PRODUCTS:
        await query.answer(bt("This item is no longer available 😢", "товара больше нет"), show_alert=True)
        return

    if action == "prod":
        await query.answer()
    elif action in ("inc", "cinc"):
        if not change_qty(cart, arg, +1):
            await query.answer(bt(f"Max {MAX_QTY} per item", f"максимум {MAX_QTY} одной позиции"), show_alert=True)
            return
        await query.answer(f"➕ {PRODUCTS[arg]['name']} ({PRODUCTS[arg]['name_ru']})")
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
        await query.answer(bt("Your cart is empty", "Корзина пуста"), show_alert=True)
        return ConversationHandler.END
    subtotal, _, _ = cart_totals(cart)
    if subtotal < MIN_ORDER:
        await query.answer(bt(f"Minimum order is {money(MIN_ORDER)}. Add {money(MIN_ORDER - subtotal)} more",
                              f"минимальный заказ {money(MIN_ORDER)}, добавь ещё на {money(MIN_ORDER - subtotal)}"),
                           show_alert=True)
        return ConversationHandler.END

    await query.answer()
    context.user_data["checkout"] = {}
    saved_name = context.user_data.get("last_name") or update.effective_user.first_name
    await query.message.reply_text(
        "📝 " + tr("<b>Checkout</b>", "Оформление заказа") + "\n\n" + tr("What's your name?", "как к тебе обращаться"),
        parse_mode=ParseMode.HTML,
        reply_markup=cancel_keyboard(KeyboardButton(saved_name)) if saved_name else cancel_keyboard(),
    )
    return NAME


async def checkout_name(update: Update, context: ContextTypes.DEFAULT_TYPE):
    name = update.message.text.strip()
    if not 2 <= len(name) <= 50:
        await update.message.reply_text(tr("Name should be 2–50 characters. Try again:", "от 2 до 50 символов"),
                                        parse_mode=ParseMode.HTML)
        return NAME
    context.user_data["checkout"]["name"] = name

    extra = [KeyboardButton(bt("📱 Share my number", "Отправить номер"), request_contact=True)]
    if context.user_data.get("last_phone"):
        extra.insert(0, KeyboardButton(context.user_data["last_phone"]))
    await update.message.reply_text("📞 " + tr("Your phone number? Tap the button or type it:",
                                             "телефон для связи, нажми кнопку или напиши номер"),
                                    parse_mode=ParseMode.HTML, reply_markup=cancel_keyboard(*extra))
    return PHONE


async def checkout_phone(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.message.contact:
        contact = update.message.contact
        if contact.user_id and contact.user_id != update.effective_user.id:
            await update.message.reply_text(tr("Please share your own number 🙂", "нужен твой собственный номер"),
                                            parse_mode=ParseMode.HTML)
            return PHONE
        phone = contact.phone_number
        if not phone.startswith("+"):
            phone = "+" + phone
    else:
        phone = update.message.text.strip()
    digits = re.sub(r"\D", "", phone)
    if not 7 <= len(digits) <= 15:
        await update.message.reply_text("🤔 " + tr("That doesn't look like a phone number. Example: <code>+1 424 555 1234</code>",
                                                 "не похоже на номер"),
                                        parse_mode=ParseMode.HTML)
        return PHONE
    context.user_data["checkout"]["phone"] = phone

    extra = [KeyboardButton(context.user_data["last_address"])] if context.user_data.get("last_address") else []
    await update.message.reply_text("📍 " + tr("Delivery address? (street, apt, city, ZIP)",
                                             "адрес доставки: улица, дом, квартира, город"),
                                    parse_mode=ParseMode.HTML, reply_markup=cancel_keyboard(*extra))
    return ADDRESS


async def checkout_address(update: Update, context: ContextTypes.DEFAULT_TYPE):
    address = update.message.text.strip()
    if len(address) < 8 or not re.search(r"\d", address):
        await update.message.reply_text(tr("Address looks too short. Example: <b>1234 Sunset Blvd, apt 5, Los Angeles 90026</b>",
                                           "адрес слишком короткий"),
                                        parse_mode=ParseMode.HTML)
        return ADDRESS
    context.user_data["checkout"]["address"] = address
    await update.message.reply_text("💬 " + tr("Any notes? (gate code, delivery time, etc.)",
                                             "комментарий: код домофона, время доставки"),
                                    parse_mode=ParseMode.HTML, reply_markup=cancel_keyboard(KeyboardButton(BTN_SKIP)))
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
    summary = cart_text(cart).replace(tr("🛒 <b>Your cart</b>", "Твоя корзина"),
                                      tr("🧾 <b>Please review your order</b>", "проверь заказ"))
    summary += (
        f"\n\n👤 {html.escape(co['name'])}\n"
        f"📞 {html.escape(co['phone'])}\n"
        f"📍 {html.escape(co['address'])}"
    )
    if co["comment"]:
        summary += f"\n💬 {html.escape(co['comment'])}"
    summary += "\n\n💳 " + tr("Pay on delivery. Is everything correct?", "оплата при получении, всё верно?")
    await update.message.reply_text(summary, parse_mode=ParseMode.HTML,
                                    reply_markup=cancel_keyboard(KeyboardButton(BTN_CONFIRM)))
    return CONFIRM


async def checkout_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cart = get_cart(context)
    co = context.user_data.pop("checkout", None)
    if not cart or not co:
        await update.message.reply_text(tr("Your cart is empty.", "корзина пуста"), parse_mode=ParseMode.HTML,
                                        reply_markup=MAIN_MENU)
        return ConversationHandler.END
    if co.get("cart_snapshot") != cart:
        # Корзину поменяли кнопками ➕/➖, пока шло оформление — показываем сводку заново
        context.user_data["checkout"] = co
        await update.message.reply_text("⚠ " + tr("Your cart changed during checkout. Please review again:",
                                                "корзина изменилась, проверь ещё раз"), parse_mode=ParseMode.HTML)
        return await send_summary(update, context)
    subtotal, delivery, total = cart_totals(cart)
    if subtotal < MIN_ORDER:
        await update.message.reply_text(tr(f"Minimum order is {money(MIN_ORDER)}. Please add more items.",
                                           f"минимальный заказ {money(MIN_ORDER)}"),
                                        parse_mode=ParseMode.HTML, reply_markup=MAIN_MENU)
        return ConversationHandler.END

    items = [{"name": f"{PRODUCTS[pid]['name']} ({PRODUCTS[pid]['name_ru']})", "price": PRODUCTS[pid]["price"],
              "qty": qty, "unit": unit_label(pid, qty)} for pid, qty in cart.items()]
    user = update.effective_user
    order_id = db.create_order(user.id, user.username, co["name"], co["phone"], co["address"], co["comment"],
                               items, subtotal, delivery, total)

    # Запоминаем данные, чтобы в следующий раз подставить их одной кнопкой
    context.user_data.update(last_name=co["name"], last_phone=co["phone"], last_address=co["address"])
    cart.clear()

    order = db.get_order(order_id)
    await update.message.reply_text(
        "✅ " + tr(f"<b>Order #{order_id} received!</b>", f"заказ №{order_id} принят") + "\n\n"
        + tr("We'll contact you shortly to confirm. Delivery in about 2 hours.",
             "скоро свяжемся для подтверждения, привезём примерно за 2 часа") + "\n"
        + tr("Track it in «📦 My orders».", "статус в «Мои заказы»"),
        parse_mode=ParseMode.HTML, reply_markup=MAIN_MENU,
    )

    if ADMIN_CHAT_ID:
        try:
            await context.bot.send_message(ADMIN_CHAT_ID, "🔔 " + tr("<b>NEW ORDER</b>", "новый заказ") + "\n\n" + order_text(order, for_admin=True),
                                           parse_mode=ParseMode.HTML, reply_markup=admin_keyboard(order_id, order["status"]))
        except Exception:
            logging.exception("Не удалось отправить заказ №%s админу", order_id)
    return ConversationHandler.END


async def checkout_confirm_hint(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(f"👇 «{BTN_CONFIRM}» / «{BTN_CANCEL}»")
    return CONFIRM


async def checkout_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.pop("checkout", None)
    await update.message.reply_text(tr("Checkout canceled. Your cart is saved 🛒", "оформление отменено, корзина сохранена"),
                                    parse_mode=ParseMode.HTML, reply_markup=MAIN_MENU)
    return ConversationHandler.END


# === АДМИНКА: СМЕНА СТАТУСА ЗАКАЗА ===
async def on_admin_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not ADMIN_CHAT_ID or query.message.chat_id != ADMIN_CHAT_ID:
        await query.answer(bt("Access denied", "Нет доступа"), show_alert=True)
        return

    _, order_id, status = query.data.split(":")
    order = db.get_order(int(order_id))
    if not order or status not in db.STATUSES:
        await query.answer(bt("Order not found", "Заказ не найден"), show_alert=True)
        return
    if order["status"] == status:
        await query.answer(bt("Status unchanged", "Статус уже такой"))
        return

    db.set_status(order["id"], status)
    order["status"] = status
    await query.answer(f"Status: {db.STATUSES[status]}")
    await safe_edit(query, order_text(order, for_admin=True), admin_keyboard(order["id"], status))

    try:
        await context.bot.send_message(order["user_id"],
                                       "🔔 " + tr(f"Order #{order['id']} status: <b>{db.STATUSES[status]}</b>", f"заказ №{order['id']}"),
                                       parse_mode=ParseMode.HTML)
    except Exception:
        logging.exception("Не удалось уведомить клиента о заказе №%s", order["id"])


async def admin_orders(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/admin в админ-чате — список незакрытых заказов с кнопками статусов."""
    if not ADMIN_CHAT_ID or update.effective_chat.id != ADMIN_CHAT_ID:
        return
    orders = db.active_orders()
    if not orders:
        await update.message.reply_text("✨ " + tr("No open orders", "открытых заказов нет"), parse_mode=ParseMode.HTML)
        return
    for order in reversed(orders):
        await update.message.reply_text(order_text(order, for_admin=True), parse_mode=ParseMode.HTML,
                                        reply_markup=admin_keyboard(order["id"], order["status"]))


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE):
    # Кратковременные сбои связи с Telegram (Bad Gateway, таймауты) бот переживает сам:
    # библиотека повторяет запрос. Админа ими не беспокоим, только пишем в лог.
    if isinstance(context.error, (NetworkError, TimedOut)):
        logging.warning("Сбой связи с Telegram, бот повторит запрос: %s", context.error)
        return
    logging.error("Ошибка при обработке апдейта", exc_info=context.error)
    if isinstance(update, Update) and update.effective_chat and update.effective_chat.type == "private":
        try:
            await context.bot.send_message(update.effective_chat.id,
                                           "😔 " + tr("Something went wrong. Please try again or tap /start",
                                                     "что-то пошло не так, попробуй ещё раз или нажми /start"),
                                           parse_mode=ParseMode.HTML)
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
    print("🚀 Pelmeni LA bot started")
    # Отредактированные сообщения и прочие типы апдейтов боту не нужны
    app.run_polling(allowed_updates=[Update.MESSAGE, Update.CALLBACK_QUERY])


if __name__ == "__main__":
    main()
