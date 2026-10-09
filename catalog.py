# === АССОРТИМЕНТ ===
# Цены в долларах за упаковку. Чтобы добавить товар — просто допиши его в PRODUCTS.

CATEGORIES = {
    "pelmeni": "🥟 Пельмени",
    "vareniki": "🥠 Вареники",
    "manty": "🍜 Манты и хинкали",
    "extra": "🧂 Соусы и добавки",
}

PRODUCTS = {
    # --- Пельмени ---
    "classic": {
        "category": "pelmeni",
        "name": "Классические",
        "desc": "Свинина + говядина, тонкое тесто, как у бабушки.",
        "weight": "1 кг",
        "price": 12,
    },
    "chicken": {
        "category": "pelmeni",
        "name": "С курицей",
        "desc": "Нежное куриное филе с луком. Лёгкие и сочные.",
        "weight": "1 кг",
        "price": 10,
    },
    "beef": {
        "category": "pelmeni",
        "name": "Говяжьи",
        "desc": "100% говядина, чёрный перец, зелень.",
        "weight": "1 кг",
        "price": 14,
    },
    "siberian": {
        "category": "pelmeni",
        "name": "Сибирские",
        "desc": "Три вида мяса: свинина, говядина, баранина.",
        "weight": "1 кг",
        "price": 15,
    },
    "turkey": {
        "category": "pelmeni",
        "name": "С индейкой",
        "desc": "Диетические, с индейкой и шпинатом в тесте.",
        "weight": "1 кг",
        "price": 13,
    },
    "vegan": {
        "category": "pelmeni",
        "name": "Веганские",
        "desc": "Грибы, тофу и капуста. Ноль животных продуктов.",
        "weight": "1 кг",
        "price": 11,
    },
    # --- Вареники ---
    "potato": {
        "category": "vareniki",
        "name": "С картошкой и грибами",
        "desc": "Картофельное пюре, жареный лук, шампиньоны.",
        "weight": "1 кг",
        "price": 9,
    },
    "cottage": {
        "category": "vareniki",
        "name": "С творогом",
        "desc": "Сладкий домашний творог. Идеально со сметаной.",
        "weight": "1 кг",
        "price": 10,
    },
    "cherry": {
        "category": "vareniki",
        "name": "С вишней",
        "desc": "Целая вишня без косточек. Десерт на ужин.",
        "weight": "1 кг",
        "price": 12,
    },
    # --- Манты и хинкали ---
    "manty": {
        "category": "manty",
        "name": "Манты",
        "desc": "Баранина с тыквой, готовить на пару.",
        "weight": "1 кг (≈12 шт)",
        "price": 16,
    },
    "khinkali": {
        "category": "manty",
        "name": "Хинкали",
        "desc": "Говядина и свинина с кинзой, внутри бульон.",
        "weight": "1 кг (≈10 шт)",
        "price": 17,
    },
    # --- Соусы и добавки ---
    "sour_cream": {
        "category": "extra",
        "name": "Сметана 20%",
        "desc": "Густая деревенская сметана.",
        "weight": "250 г",
        "price": 3,
    },
    "adjika": {
        "category": "extra",
        "name": "Аджика острая",
        "desc": "Для тех, кто любит погорячее.",
        "weight": "200 г",
        "price": 4,
    },
    "garlic_sauce": {
        "category": "extra",
        "name": "Чесночный соус",
        "desc": "Сметана, чеснок, укроп.",
        "weight": "200 г",
        "price": 3,
    },
}

# === ДОСТАВКА ===
DELIVERY_PRICE = 5
FREE_DELIVERY_FROM = 50   # бесплатная доставка от этой суммы
MIN_ORDER = 15            # минимальная сумма заказа (без доставки)
MAX_QTY = 20              # максимум одной позиции в корзине


def products_in(category: str) -> list[tuple[str, dict]]:
    return [(pid, p) for pid, p in PRODUCTS.items() if p["category"] == category]


def cart_totals(cart: dict[str, int]) -> tuple[int, int, int]:
    """Возвращает (сумма товаров, доставка, итого)."""
    subtotal = sum(PRODUCTS[pid]["price"] * qty for pid, qty in cart.items() if pid in PRODUCTS)
    delivery = 0 if subtotal >= FREE_DELIVERY_FROM else DELIVERY_PRICE
    return subtotal, delivery, subtotal + delivery
