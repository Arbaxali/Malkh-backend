from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import SiteEvent
from app.security import require_permission

router = APIRouter(prefix="/analytics", tags=["Website & Product Analytics"])


class TrackEventRequest(BaseModel):
    visitor_id: str = Field(..., min_length=4, max_length=80)
    session_id: str = Field("", max_length=80)
    event_type: str = Field(..., max_length=50)  # page_view | product_view | product_scroll | add_to_cart | checkout_start
    page_path: str = Field("/", max_length=255)
    product_slug: str = Field("", max_length=100)
    product_name: str = Field("", max_length=200)
    scroll_depth: int = Field(0, ge=0, le=100)
    referrer: str = Field("", max_length=500)
    device_type: str = Field("", max_length=30)


def _detect_device(user_agent: str, explicit: str) -> str:
    if explicit in ("mobile", "tablet", "desktop"):
        return explicit
    ua = (user_agent or "").lower()
    if "ipad" in ua or "tablet" in ua:
        return "tablet"
    if "mobile" in ua or "android" in ua or "iphone" in ua:
        return "mobile"
    return "desktop"


@router.post("/event", status_code=201)
def track_event(payload: TrackEventRequest, request: Request, db: Session = Depends(get_db)):
    allowed = {"page_view", "product_view", "product_scroll", "add_to_cart", "checkout_start"}
    ev_type = payload.event_type if payload.event_type in allowed else "page_view"
    device = _detect_device(request.headers.get("user-agent", ""), payload.device_type)
    event = SiteEvent(
        visitor_id=payload.visitor_id.strip(),
        session_id=payload.session_id.strip(),
        event_type=ev_type,
        page_path=payload.page_path.strip() or "/",
        product_slug=payload.product_slug.strip(),
        product_name=payload.product_name.strip(),
        scroll_depth=int(payload.scroll_depth or 0),
        referrer=payload.referrer.strip()[:500],
        device_type=device,
    )
    db.add(event)
    db.commit()
    return {"ok": True}


@router.get("/summary")
def analytics_summary(
    days: int = Query(30, ge=1, le=365),
    db: Session = Depends(get_db),
    _user=Depends(require_permission("dashboard:read")),
):
    since = datetime.now(timezone.utc) - timedelta(days=days)
    base = db.query(SiteEvent).filter(SiteEvent.created_at >= since)

    unique_visitors = int(
        db.query(func.count(func.distinct(SiteEvent.visitor_id)))
        .filter(SiteEvent.created_at >= since)
        .scalar() or 0
    )
    total_page_views = base.filter(SiteEvent.event_type == "page_view").count()
    product_views = base.filter(SiteEvent.event_type == "product_view").count()
    unique_product_scrollers = int(
        db.query(func.count(func.distinct(SiteEvent.visitor_id)))
        .filter(SiteEvent.created_at >= since, SiteEvent.event_type == "product_scroll")
        .scalar() or 0
    )
    scroll_events = base.filter(SiteEvent.event_type == "product_scroll").count()
    add_to_carts = base.filter(SiteEvent.event_type == "add_to_cart").count()
    checkout_starts = base.filter(SiteEvent.event_type == "checkout_start").count()
    avg_scroll_depth = round(float(
        db.query(func.coalesce(func.avg(SiteEvent.scroll_depth), 0))
        .filter(SiteEvent.created_at >= since, SiteEvent.event_type == "product_scroll")
        .scalar() or 0
    ), 1)

    # Device breakdown (by unique visitors)
    devices = [
        {"device": dev or "desktop", "visitors": int(cnt)}
        for dev, cnt in db.query(
            SiteEvent.device_type,
            func.count(func.distinct(SiteEvent.visitor_id)),
        ).filter(SiteEvent.created_at >= since).group_by(SiteEvent.device_type).all()
    ]

    # Top pages
    top_pages = [
        {
            "page_path": path,
            "views": int(views),
            "unique_visitors": int(uv),
        }
        for path, views, uv in db.query(
            SiteEvent.page_path,
            func.count(SiteEvent.id),
            func.count(func.distinct(SiteEvent.visitor_id)),
        )
        .filter(SiteEvent.created_at >= since, SiteEvent.event_type == "page_view")
        .group_by(SiteEvent.page_path)
        .order_by(func.count(SiteEvent.id).desc())
        .limit(10)
        .all()
    ]

    # Product engagement (views, scrollers, add-to-cart)
    prod_rows = (
        db.query(
            SiteEvent.product_slug,
            func.max(SiteEvent.product_name),
            func.count(SiteEvent.id).filter(SiteEvent.event_type == "product_view"),
            func.count(func.distinct(SiteEvent.visitor_id)).filter(SiteEvent.event_type == "product_scroll"),
            func.count(SiteEvent.id).filter(SiteEvent.event_type == "add_to_cart"),
            func.coalesce(func.max(SiteEvent.scroll_depth), 0),
        )
        .filter(SiteEvent.created_at >= since, SiteEvent.product_slug != "")
        .group_by(SiteEvent.product_slug)
        .all()
    )
    products = [
        {
            "product_slug": slug,
            "product_name": name or slug,
            "views": int(views or 0),
            "scrollers": int(scrollers or 0),
            "add_to_carts": int(atc or 0),
            "max_scroll_depth": int(max_sd or 0),
        }
        for slug, name, views, scrollers, atc, max_sd in prod_rows
    ]

    # Recent activity feed
    recent_rows = (
        db.query(SiteEvent)
        .filter(SiteEvent.created_at >= since)
        .order_by(SiteEvent.created_at.desc())
        .limit(40)
        .all()
    )
    recent = [
        {
            "id": e.id,
            "visitor_id": e.visitor_id[:12] + "...",
            "event_type": e.event_type,
            "page_path": e.page_path,
            "product_name": e.product_name,
            "scroll_depth": e.scroll_depth,
            "device_type": e.device_type,
            "created_at": e.created_at.isoformat() if e.created_at else None,
        }
        for e in recent_rows
    ]

    return {
        "days": days,
        "kpis": {
            "unique_visitors": unique_visitors,
            "total_page_views": total_page_views,
            "product_views": product_views,
            "unique_product_scrollers": unique_product_scrollers,
            "scroll_events": scroll_events,
            "avg_scroll_depth": avg_scroll_depth,
            "add_to_carts": add_to_carts,
            "checkout_starts": checkout_starts,
        },
        "devices": devices,
        "top_pages": top_pages,
        "products": products,
        "recent": recent,
    }
