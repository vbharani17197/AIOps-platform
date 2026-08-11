"""Seed development data: users (one per role) and the demo service topology.

Development credentials only — never reuse in real deployments.
Idempotent: safe to run repeatedly.
"""
import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import SessionLocal
from app.core.security import hash_password
from app.models.core import RoleName, Service, ServiceDependency, User

logger = logging.getLogger(__name__)

DEV_USERS = [
    ("viewer", "viewer@example.com", "viewer_dev_password", RoleName.VIEWER),
    ("operator", "operator@example.com", "operator_dev_password", RoleName.OPERATOR),
    ("admin", "admin@example.com", "admin_dev_password", RoleName.ADMIN),
]

# name, display, tier
DEMO_SERVICES = [
    ("frontend", "Frontend", "edge"),
    ("api-gateway", "API Gateway", "edge"),
    ("authentication-service", "Authentication Service", "application"),
    ("order-service", "Order Service", "application"),
    ("payment-service", "Payment Service", "application"),
    ("inventory-service", "Inventory Service", "application"),
    ("notification-service", "Notification Service", "application"),
    ("postgres", "PostgreSQL", "datastore"),
    ("redis", "Redis", "datastore"),
]

# service -> depends_on
DEMO_EDGES = [
    ("frontend", "api-gateway"),
    ("api-gateway", "authentication-service"),
    ("api-gateway", "order-service"),
    ("order-service", "payment-service"),
    ("order-service", "inventory-service"),
    ("order-service", "notification-service"),
    ("authentication-service", "postgres"),
    ("authentication-service", "redis"),
    ("order-service", "postgres"),
    ("payment-service", "postgres"),
    ("inventory-service", "postgres"),
    ("inventory-service", "redis"),
    ("notification-service", "redis"),
]


def seed(db: Session) -> dict:
    created = {"users": 0, "services": 0, "edges": 0}

    for username, email, password, role in DEV_USERS:
        if not db.execute(select(User).where(User.username == username)).scalar_one_or_none():
            db.add(User(username=username, email=email, hashed_password=hash_password(password), role=role))
            created["users"] += 1

    services: dict[str, Service] = {}
    for name, display, tier in DEMO_SERVICES:
        existing = db.execute(select(Service).where(Service.name == name)).scalar_one_or_none()
        if not existing:
            existing = Service(name=name, display_name=display, tier=tier)
            db.add(existing)
            created["services"] += 1
        services[name] = existing
    db.flush()

    for src, dst in DEMO_EDGES:
        exists = db.execute(
            select(ServiceDependency).where(
                ServiceDependency.service_id == services[src].id,
                ServiceDependency.depends_on_id == services[dst].id,
            )
        ).scalar_one_or_none()
        if not exists:
            db.add(ServiceDependency(service_id=services[src].id, depends_on_id=services[dst].id))
            created["edges"] += 1

    db.commit()
    logger.info("seed complete: %s", created)
    return created


if __name__ == "__main__":
    from app.core.logging import configure_logging
    from app.rag.incident_retrieval import seed_knowledge

    configure_logging()
    with SessionLocal() as session:
        print(seed(session))
        print(seed_knowledge(session))
