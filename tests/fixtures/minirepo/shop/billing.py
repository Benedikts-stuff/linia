from shop.pricing import compute_total

def build_lines(items):
    return [compute_total([item]) for item in items]

def render_pdf(items):
    lines = build_lines(items)
    return "\n".join(str(line) for line in lines)
