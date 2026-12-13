from shop.service import OrderService

def create_order(payload):
    service = OrderService()
    return service.place(payload["items"], payload.get("code"))
