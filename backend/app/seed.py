import getpass

from sqlalchemy import select

from app.db import Session
from app.modules.identity.models import Membership, Organization, User
from app.modules.identity.router import passwords
from app.modules.receivables.models import Buyer


def main():
    password = getpass.getpass("Password for owner@example.com (10–128 characters): ")
    if not 10 <= len(password) <= 128:
        raise SystemExit("Password must be 10–128 characters")
    with Session() as db, db.begin():
        if db.scalar(select(User).where(User.email == "owner@example.com")):
            print("Synthetic owner already exists")
            return
        user = User(name="Demo Owner", email="owner@example.com", password_hash=passwords.hash(password))
        organization = Organization(name="Demo Packaging")
        db.add_all([user, organization])
        db.flush()
        db.add(Membership(user_id=user.id, organization_id=organization.id, role="owner"))
        db.add(Buyer(organization_id=organization.id, name="Example Wholesale", reference="DEMO-001"))
    print("Created synthetic owner and buyer")


if __name__ == "__main__":
    main()
