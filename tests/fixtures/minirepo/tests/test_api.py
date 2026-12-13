from shop.api import create_order

def test_create_order():
    assert create_order({"items": [{"price": 10}]})["total"] == 10
