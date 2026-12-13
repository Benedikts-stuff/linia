from shop.pricing import compute_total
from shop.repo import save_order

class OrderService:
    def place(self, items, code=None):
        total = compute_total(items, code)
        return save_order(items, total)
