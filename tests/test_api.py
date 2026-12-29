"""API integration smoke tests for MALKH FastAPI backend."""
from fastapi.testclient import TestClient
from app.main import app


def test_health_and_catalog():
    with TestClient(app) as client:
        r = client.get("/api/health")
        assert r.status_code == 200
        assert r.json()["status"] == "ok"

        prod = client.get("/api/v1/catalog/products")
        assert prod.status_code == 200
        data = prod.json()
        assert data["total"] >= 3
        slugs = {p["slug"] for p in data["items"]}
        assert {"multiflora", "forest", "acacia"}.issubset(slugs)


def test_admin_login_and_crm_seeded_prospects():
    with TestClient(app) as client:
        login = client.post("/api/v1/auth/login", json={"email": "admin@malkh.me", "password": "Malkh@Admin2026!"})
        assert login.status_code == 200
        token = login.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        crm = client.get("/api/v1/crm/dashboard", headers=headers)
        assert crm.status_code == 200
        assert crm.json()["total_leads"] == 79

        cfg = client.get("/api/v1/public/store-config")
        assert cfg.status_code == 200
        assert cfg.json()["is_gst_registered"] is False


def test_checkout_sandbox_and_invoice_gst_disabled():
    with TestClient(app) as client:
        prods = client.get("/api/v1/catalog/products").json()["items"]
        variant_id = prods[0]["variants"][0]["id"]

        co = client.post("/api/v1/orders/checkout", json={
            "items": [{"variant_id": variant_id, "quantity": 1}],
            "customer_name": "Test Buyer",
            "customer_email": "buyer@example.com",
            "customer_phone": "+91 98765 43210",
            "shipping_address": "12 MG Road, Indiranagar",
            "city": "Bengaluru",
            "state": "Karnataka",
            "pin_code": "560038",
            "payment_method": "razorpay",
            "coupon_code": "",
        })
        assert co.status_code == 201
        order = co.json()["order"]
        assert order["is_gst_applied"] is False
        assert order["tax_amount"] == 0.0

        ver = client.post("/api/v1/orders/payments/webhook/sandbox-verify", json={"order_number": order["order_number"]})
        assert ver.status_code == 200
        assert ver.json()["payment_status"] == "Paid"
        assert ver.json()["invoice_number"].startswith("MALKH/")

        track = client.get(f"/api/v1/orders/track?order_number={order['order_number']}&phone=9876543210")
        assert track.status_code == 200
        assert track.json()["payment_status"] == "Paid"

        # Verify order notification logged WhatsApp contact/message automatically
        login = client.post("/api/v1/auth/login", json={"email": "admin@malkh.me", "password": "Malkh@Admin2026!"})
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        wa_contacts = client.get("/api/v1/whatsapp/contacts", headers=headers)
        assert wa_contacts.status_code == 200
        assert any(c["phone"] == "+91 98765 43210" for c in wa_contacts.json())


def test_website_analytics_and_scroll_tracking():
    with TestClient(app) as client:
        for payload in [
            {"visitor_id": "vis_test_001", "event_type": "page_view", "page_path": "/shop"},
            {"visitor_id": "vis_test_001", "event_type": "product_view", "page_path": "/shop/multiflora", "product_slug": "multiflora", "product_name": "Multi-flora Honey"},
            {"visitor_id": "vis_test_001", "event_type": "product_scroll", "page_path": "/shop/multiflora", "product_slug": "multiflora", "product_name": "Multi-flora Honey", "scroll_depth": 75},
            {"visitor_id": "vis_test_002", "event_type": "page_view", "page_path": "/"},
        ]:
            r = client.post("/api/v1/analytics/event", json=payload)
            assert r.status_code == 201

        login = client.post("/api/v1/auth/login", json={"email": "admin@malkh.me", "password": "Malkh@Admin2026!"})
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        summary = client.get("/api/v1/analytics/summary?days=30", headers=headers)
        assert summary.status_code == 200
        kpis = summary.json()["kpis"]
        assert kpis["unique_visitors"] >= 2
        assert kpis["unique_product_scrollers"] >= 1
        assert kpis["product_views"] >= 1

