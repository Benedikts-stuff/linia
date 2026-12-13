def apply_discount(total, code):
    if code == "TEN":
        return total * 0.9
    return total

def compute_total(items, code=None):
    total = sum(item["price"] for item in items)
    return apply_discount(total, code)
