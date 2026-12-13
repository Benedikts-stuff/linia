from pathlib import Path

FIXDIR = Path(__file__).parent / "fixtures"
FIX = FIXDIR / "minirepo"

def words(text: str) -> int:
    return len(text.split())

SCORES = {
    "shop/pricing.py::compute_total": 1.0,
    "shop/api.py::create_order": 0.9,
    "shop/service.py::OrderService.place": 0.8,
    "shop/pricing.py::apply_discount": 0.6,
    "shop/billing.py::build_lines": 0.5,
    "tests/test_api.py::test_create_order": 0.95,
    "shop/repo.py::save_order": 0.0,
}
