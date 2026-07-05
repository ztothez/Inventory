import unittest

from sqlalchemy import create_engine
from sqlalchemy.orm import joinedload, sessionmaker

from app.core.config import Settings
from app.core.database import Base
from app.models.material import Material
from app.models.work_order import WorkOrder
from app.services.completion_service import complete_work_order
from app.services.inventory_service import (
    InventoryError,
    adjust_reserved,
    adjust_stock,
    ensure_can_consume,
    ensure_can_reserve,
)


class InventoryServiceTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        self.db = sessionmaker(bind=engine, autocommit=False, autoflush=False)()

    def tearDown(self):
        self.db.close()

    def make_work_order(self, *, stock, reserved, required, status="in_progress"):
        material = Material(
            code="PIPE-1",
            description="Pipe",
            dimensions="40x40x3",
            standard_length_mm=6000,
            stock_quantity=stock,
            reserved_quantity=reserved,
            reorder_threshold=0,
        )
        self.db.add(material)
        self.db.flush()
        work_order = WorkOrder(
            work_order_number="WO-1",
            customer="Customer",
            product="Product",
            part="Part",
            required_pieces=1,
            cut_length_mm=6000,
            required_quantity=required,
            status=status,
            material_id=material.id,
        )
        self.db.add(work_order)
        self.db.commit()
        return (
            self.db.query(WorkOrder)
            .options(joinedload(WorkOrder.material))
            .filter(WorkOrder.id == work_order.id)
            .one()
        )

    def test_completion_can_consume_own_reserved_stock_when_no_free_stock_exists(self):
        work_order = self.make_work_order(stock=5, reserved=5, required=5)

        complete_work_order(
            self.db,
            work_order=work_order,
            actual_quantity=5,
            scrap_quantity=0,
            leftover_quantity=0,
        )

        material = self.db.query(Material).one()
        self.assertEqual(work_order.status, "completed")
        self.assertAlmostEqual(material.stock_quantity, 0)
        self.assertAlmostEqual(material.reserved_quantity, 0)

    def test_completion_preserves_other_reservations_after_reusable_remnant_return(self):
        work_order = self.make_work_order(stock=4, reserved=4, required=1)

        complete_work_order(
            self.db,
            work_order=work_order,
            actual_quantity=1.5,
            scrap_quantity=0,
            leftover_quantity=3000,
        )

        material = self.db.query(Material).one()
        self.assertEqual(work_order.status, "completed")
        self.assertAlmostEqual(material.stock_quantity, 3)
        self.assertAlmostEqual(material.reserved_quantity, 3)

    def test_unreserve_below_zero_clamps_reserved_at_zero(self):
        material = Material(
            code="PIPE-2",
            description="Pipe",
            dimensions="40x40x3",
            standard_length_mm=6000,
            stock_quantity=10,
            reserved_quantity=1,
            reorder_threshold=0,
        )
        self.db.add(material)
        self.db.flush()

        adjust_reserved(
            self.db,
            material=material,
            delta=-2,
            reason="unreserve more than reserved",
            created_by="test",
        )

        self.assertAlmostEqual(material.reserved_quantity, 0)

    def test_stock_may_go_below_reserved_quantity(self):
        # Negative available stock is allowed by design: work can proceed
        # before replenishment is received.
        material = Material(
            code="PIPE-3",
            description="Pipe",
            dimensions="40x40x3",
            standard_length_mm=6000,
            stock_quantity=5,
            reserved_quantity=4,
            reorder_threshold=0,
        )
        self.db.add(material)
        self.db.flush()

        adjust_stock(
            self.db,
            material=material,
            delta=-2,
            reason="stock correction",
            created_by="test",
        )

        self.assertAlmostEqual(material.stock_quantity, 3)
        self.assertAlmostEqual(material.available_quantity, -1)

    def test_reservation_amount_must_be_positive(self):
        material = Material(
            code="PIPE-4",
            description="Pipe",
            dimensions="40x40x3",
            standard_length_mm=6000,
            stock_quantity=5,
            reserved_quantity=0,
            reorder_threshold=0,
        )
        self.db.add(material)
        self.db.flush()

        with self.assertRaises(InventoryError):
            ensure_can_reserve(material, 0)
        with self.assertRaises(InventoryError):
            ensure_can_consume(material, -1)


class SettingsValidationTests(unittest.TestCase):
    def test_production_requires_explicit_allowed_hosts(self):
        settings = Settings(
            app_env="production",
            database_url="sqlite:///test.db",
            admin_username="admin",
            admin_password="0123456789abcdef",
            allowed_hosts=(),
            seed_demo_data=False,
            docs_enabled=False,
            csrf_cookie_secure=True,
        )

        with self.assertRaisesRegex(RuntimeError, "ALLOWED_HOSTS"):
            settings.validate()

    def test_production_rejects_global_host_wildcard(self):
        settings = Settings(
            app_env="production",
            database_url="sqlite:///test.db",
            admin_username="admin",
            admin_password="0123456789abcdef",
            allowed_hosts=("*",),
            seed_demo_data=False,
            docs_enabled=False,
            csrf_cookie_secure=True,
        )

        with self.assertRaisesRegex(RuntimeError, "cannot contain"):
            settings.validate()

    def test_production_rejects_unsafe_runtime_flags(self):
        base = {
            "app_env": "production",
            "database_url": "sqlite:///test.db",
            "admin_username": "admin",
            "admin_password": "0123456789abcdef",
            "allowed_hosts": ("inventory.example.com",),
        }

        cases = [
            ({"seed_demo_data": True, "docs_enabled": False, "csrf_cookie_secure": True}, "SEED_DEMO_DATA"),
            ({"seed_demo_data": False, "docs_enabled": True, "csrf_cookie_secure": True}, "ENABLE_DOCS"),
            ({"seed_demo_data": False, "docs_enabled": False, "csrf_cookie_secure": False}, "CSRF_COOKIE_SECURE"),
        ]

        for overrides, message in cases:
            with self.subTest(message=message):
                settings = Settings(**base, **overrides)
                with self.assertRaisesRegex(RuntimeError, message):
                    settings.validate()


if __name__ == "__main__":
    unittest.main()
