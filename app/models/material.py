from sqlalchemy import Column, Float, Integer, String

from app.core.database import Base


class Material(Base):
    __tablename__ = "materials"

    id = Column(Integer, primary_key=True, index=True)
    code = Column(String, unique=True, nullable=False, index=True)
    description = Column(String, nullable=False)
    dimensions = Column(String, nullable=False)
    standard_length_mm = Column(Integer, nullable=False)
    stock_quantity = Column(Float, nullable=False, default=0)
    reserved_quantity = Column(Float, nullable=False, default=0)
    reorder_threshold = Column(Float, nullable=False, default=0)
    location = Column(String, nullable=True)

    @property
    def available_quantity(self) -> float:
        return float(self.stock_quantity or 0) - float(self.reserved_quantity or 0)
