from sqlalchemy import Column, DateTime, Float, ForeignKey, Integer, String
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from app.core.database import Base


class WorkOrder(Base):
    __tablename__ = "work_orders"

    id = Column(Integer, primary_key=True, index=True)
    work_order_number = Column(String, unique=True, nullable=False, index=True)
    customer = Column(String, nullable=True)
    customer_id = Column(Integer, nullable=True, index=True)
    product = Column(String, nullable=False)
    part = Column(String, nullable=False)
    program = Column(String, nullable=True)
    required_pieces = Column(Integer, nullable=False, default=1)
    cut_length_mm = Column(Integer, nullable=False, default=0)
    required_quantity = Column(Float, nullable=False)
    status = Column(String, nullable=False, default="pending", index=True)  # pending | in_progress | completed | cancelled
    priority = Column(Integer, nullable=True)
    cutting_time_seconds = Column(Integer, nullable=True)
    source_filename = Column(String, nullable=True)
    material_id = Column(Integer, ForeignKey("materials.id"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    started_at = Column(DateTime(timezone=True), nullable=True)
    cancelled_at = Column(DateTime(timezone=True), nullable=True)

    material = relationship("Material")
