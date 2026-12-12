# === АССОРТИМЕНТ / CATALOG ===
# name / desc — по-английски, name_ru / desc_ru — по-русски (показываются в скобках курсивом).
# unit "lb": цена за фунт, покупатель выбирает количество фунтов. unit "jar": цена за баночку.

CATEGORIES = {
    "pelmeni": ("🥟 Pelmeni", "Пельмени"),
    "vareniki": ("🥠 Vareniki", "Вареники"),
    "manty": ("🍜 Manti & Khinkali", "Манты и хинкали"),
    "extra": ("🧂 Sauces & Extras", "Соусы и добавки"),
}

PRODUCTS = {
    # --- Pelmeni ---
    "classic": {
        "category": "pelmeni", "unit": "lb", "price": 12,
        "name": "Classic", "name_ru": "Классические",
        "desc": "Pork + beef in thin handmade dough, just like grandma's.",
        "desc_ru": "Свинина + говядина, тонкое тесто, как у бабушки.",
    },
    "chicken": {
        "category": "pelmeni", "unit": "lb", "price": 10,
        "name": "Chicken", "name_ru": "С курицей",
        "desc": "Tender chicken breast with onion. Light and juicy.",
        "desc_ru": "Нежное куриное филе с луком. Лёгкие и сочные.",
    },
    "beef": {
        "category": "pelmeni", "unit": "lb", "price": 14,
        "name": "Beef", "name_ru": "Говяжьи",
        "desc": "100% beef, black pepper and herbs.",
        "desc_ru": "100% говядина, чёрный перец, зелень.",
    },
    "siberian": {
        "category": "pelmeni", "unit": "lb", "price": 15,
        "name": "Siberian", "name_ru": "Сибирские",
        "desc": "Three meats: pork, beef and lamb.",
        "desc_ru": "Три вида мяса: свинина, говядина, баранина.",
    },
    "turkey": {
        "category": "pelmeni", "unit": "lb", "price": 13,
        "name": "Turkey", "name_ru": "С индейкой",
        "desc": "Lean turkey with spinach dough.",
        "desc_ru": "Диетические, с индейкой и шпинатом в тесте.",
    },
    "vegan": {
        "category": "pelmeni", "unit": "lb", "price": 11,
        "name": "Vegan", "name_ru": "Веганские",
        "desc": "Mushrooms, tofu and cabbage. Zero animal products.",
        "desc_ru": "Грибы, тофу и капуста. Ноль животных продуктов.",
    },
    # --- Vareniki ---
    "potato": {
        "category": "vareniki", "unit": "lb", "price": 9,
        "name": "Potato & Mushroom", "name_ru": "С картошкой и грибами",
        "desc": "Mashed potato, fried onion and mushrooms.",
        "desc_ru": "Картофельное пюре, жареный лук, шампиньоны.",
    },
    "cottage": {
        "category": "vareniki", "unit": "lb", "price": 10,
        "name": "Sweet Farmer's Cheese", "name_ru": "С творогом",
        "desc": "Sweet homemade farmer's cheese. Perfect with sour cream.",
        "desc_ru": "Сладкий домашний творог. Идеально со сметаной.",
    },
    "cherry": {
        "category": "vareniki", "unit": "lb", "price": 12,
        "name": "Cherry", "name_ru": "С вишней",
        "desc": "Whole pitted cherries. Dessert for dinner.",
        "desc_ru": "Целая вишня без косточек. Десерт на ужин.",
    },
    # --- Manti & Khinkali ---
    "manty": {
        "category": "manty", "unit": "lb", "price": 16,
        "name": "Manti", "name_ru": "Манты",
        "desc": "Lamb with pumpkin, to be steamed. About 5 pieces per lb.",
        "desc_ru": "Баранина с тыквой, готовить на пару. Около 5 шт в фунте.",
    },
    "khinkali": {
        "category": "manty", "unit": "lb", "price": 17,
        "name": "Khinkali", "name_ru": "Хинкали",
        "desc": "Beef and pork with cilantro, broth inside. About 4 pieces per lb.",
        "desc_ru": "Говядина и свинина с кинзой, внутри бульон. Около 4 шт в фунте.",
    },
    # --- Sauces & Extras ---
    "sour_cream": {
        "category": "extra", "unit": "jar", "price": 3,
        "name": "Sour Cream 20% (8 oz)", "name_ru": "Сметана 20%",
        "desc": "Thick country-style sour cream.",
        "desc_ru": "Густая деревенская сметана.",
    },
    "adjika": {
        "category": "extra", "unit": "jar", "price": 4,
        "name": "Spicy Adjika (7 oz)", "name_ru": "Аджика острая",
        "desc": "For those who like it hot.",
        "desc_ru": "Для тех, кто любит погорячее.",
    },
    "garlic_sauce": {
        "category": "extra", "unit": "jar", "price": 3,
        "name": "Garlic Sauce (7 oz)", "name_ru": "Чесночный соус",
        "desc": "Sour cream, garlic and dill.",
        "desc_ru": "Сметана, чеснок, укроп.",
    },
}

# Единицы: (англ. ед., англ. мн., рус.)
UNITS = {
    "lb": ("lb", "lb", "фунт"),
    "jar": ("jar", "jars", "шт"),
}

# === ДОСТАВКА / DELIVERY ===
DELIVERY_PRICE = 5
FREE_DELIVERY_FROM = 50   # бесплатная доставка от этой суммы
MIN_ORDER = 40            # минимальная сумма заказа (без доставки)
MAX_QTY = 20              # максимум одной позиции в корзине (фунтов или баночек)


def unit_label(pid: str, qty: int | None = None) -> str:
    one, many, _ = UNITS[PRODUCTS[pid]["unit"]]
    return one if qty == 1 else many


def price_label(pid: str) -> str:
    p = PRODUCTS[pid]
    return f"${p['price']}/{UNITS[p['unit']][0]}"


def products_in(category: str) -> list[tuple[str, dict]]:
    return [(pid, p) for pid, p in PRODUCTS.items() if p["category"] == category]


def cart_totals(cart: dict[str, int]) -> tuple[int, int, int]:
    """Возвращает (сумма товаров, доставка, итого)."""
    subtotal = sum(PRODUCTS[pid]["price"] * qty for pid, qty in cart.items() if pid in PRODUCTS)
    delivery = 0 if subtotal >= FREE_DELIVERY_FROM else DELIVERY_PRICE
    return subtotal, delivery, subtotal + delivery
