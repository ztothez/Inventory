from sqlalchemy import Column, DateTime, Float, ForeignKey, Integer
from sqlalchemy import String
from sqlalchemy.sql import func

from app.core.database import Base


class JobConsumption(Base):
    __tablename__ = "job_consumptions"

    id = Column(Integer, primary_key=True, index=True)
    work_order_id = Column(Integer, ForeignKey("work_orders.id"), nullable=False)
    material_id = Column(Integer, ForeignKey("materials.id"), nullable=False)
    theoretical_quantity = Column(Float, nullable=False)
    actual_quantity = Column(Float, nullable=False)
    scrap_quantity = Column(Float, nullable=False, default=0)
    leftover_quantity = Column(Float, nullable=False, default=0)
    bars_used = Column(Float, nullable=False, default=0)
    scrap_length_mm = Column(Integer, nullable=False, default=0)
    leftover_length_mm = Column(Integer, nullable=False, default=0)
    net_consumed_quantity = Column(Float, nullable=False, default=0)
    confirmed_by = Column(String, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
