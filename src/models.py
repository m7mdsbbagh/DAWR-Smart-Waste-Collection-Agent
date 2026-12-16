
from __future__ import annotations

import os
import re
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from dotenv import load_dotenv
from geoalchemy2 import Geometry

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    MetaData,
    Numeric,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    mapped_column,
    relationship,
)


# ==================================================
# DATABASE CONFIGURATION
# ==================================================

PROJECT_ROOT = Path(__file__).resolve().parents[1]
load_dotenv(PROJECT_ROOT / ".env")

DB_SCHEMA = os.getenv("DB_SCHEMA", "dawr")

if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", DB_SCHEMA):
    raise ValueError("Invalid database schema name")


NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_name)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(
        schema=DB_SCHEMA,
        naming_convention=NAMING_CONVENTION,
    )


# ==================================================
# 1. ROUTING NODES
# ==================================================

class RoutingNode(Base):
    __tablename__ = "routing_nodes"

    node_id: Mapped[str] = mapped_column(
        String(80),
        primary_key=True,
    )

    node_type: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
    )

    location: Mapped[Any] = mapped_column(
        Geometry(
            geometry_type="POINT",
            srid=4326,
            spatial_index=True,
        ),
        nullable=False,
    )

    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("true"),
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    __table_args__ = (
        CheckConstraint(
            "node_type IN ('depot', 'container')",
            name="node_type_valid",
        ),
        UniqueConstraint(
            "node_id",
            "node_type",
            name="uq_routing_nodes_id_type",
        ),
    )

    depot: Mapped[Depot | None] = relationship(
        back_populates="routing_node",
        uselist=False,
    )

    container: Mapped[Container | None] = relationship(
        back_populates="routing_node",
        uselist=False,
    )


# ==================================================
# 2. DEPOTS
# ==================================================

class Depot(Base):
    __tablename__ = "depots"

    node_id: Mapped[str] = mapped_column(
        String(80),
        primary_key=True,
    )

    node_type: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        server_default=text("'depot'"),
    )

    code: Mapped[str] = mapped_column(
        String(40),
        unique=True,
        nullable=False,
    )

    name: Mapped[str] = mapped_column(
        String(120),
        nullable=False,
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["node_id", "node_type"],
            [
                f"{DB_SCHEMA}.routing_nodes.node_id",
                f"{DB_SCHEMA}.routing_nodes.node_type",
            ],
            name="fk_depots_routing_node_type",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "node_type = 'depot'",
            name="node_type_matches_depot",
        ),
    )

    routing_node: Mapped[RoutingNode] = relationship(
        back_populates="depot",
    )


# ==================================================
# 3. CONTAINERS
# ==================================================

class Container(Base):
    __tablename__ = "containers"

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        default=uuid4,
        server_default=text("gen_random_uuid()"),
    )

    code: Mapped[str] = mapped_column(
        String(40),
        unique=True,
        nullable=False,
    )

    node_id: Mapped[str] = mapped_column(
        String(80),
        unique=True,
        nullable=False,
    )

    node_type: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        server_default=text("'container'"),
    )

    capacity_liters: Mapped[Decimal] = mapped_column(
        Numeric(10, 2),
        nullable=False,
    )

    collection_threshold_percent: Mapped[Decimal] = mapped_column(
        Numeric(5, 2),
        nullable=False,
        server_default=text("80.00"),
    )

    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        server_default=text("'active'"),
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["node_id", "node_type"],
            [
                f"{DB_SCHEMA}.routing_nodes.node_id",
                f"{DB_SCHEMA}.routing_nodes.node_type",
            ],
            name="fk_containers_routing_node_type",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "node_type = 'container'",
            name="node_type_matches_container",
        ),
        CheckConstraint(
            "capacity_liters > 0",
            name="capacity_positive",
        ),
        CheckConstraint(
            "collection_threshold_percent BETWEEN 0 AND 100",
            name="threshold_valid",
        ),
        CheckConstraint(
            "status IN ('active', 'inactive', 'maintenance')",
            name="status_valid",
        ),
    )

    routing_node: Mapped[RoutingNode] = relationship(
        back_populates="container",
    )

    sensor_readings: Mapped[list[SensorReading]] = relationship(
        back_populates="container",
    )


# ==================================================
# 4. VEHICLES
# ==================================================

class Vehicle(Base):
    __tablename__ = "vehicles"

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        default=uuid4,
        server_default=text("gen_random_uuid()"),
    )

    code: Mapped[str] = mapped_column(
        String(40),
        unique=True,
        nullable=False,
    )

    capacity_liters: Mapped[Decimal] = mapped_column(
        Numeric(10, 2),
        nullable=False,
    )

    max_reloads: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("0"),
    )

    shift_limit_minutes: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    start_depot_node_id: Mapped[str] = mapped_column(
        ForeignKey(
            f"{DB_SCHEMA}.depots.node_id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )

    reload_depot_node_id: Mapped[str] = mapped_column(
        ForeignKey(
            f"{DB_SCHEMA}.depots.node_id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )

    end_depot_node_id: Mapped[str] = mapped_column(
        ForeignKey(
            f"{DB_SCHEMA}.depots.node_id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )

    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        server_default=text("'available'"),
    )

    __table_args__ = (
        CheckConstraint(
            "capacity_liters > 0",
            name="capacity_positive",
        ),
        CheckConstraint(
            "max_reloads >= 0",
            name="max_reloads_valid",
        ),
        CheckConstraint(
            "shift_limit_minutes > 0",
            name="shift_limit_valid",
        ),
        CheckConstraint(
            "status IN ('available', 'in_service', 'maintenance', 'disabled')",
            name="status_valid",
        ),
    )


# ==================================================
# 5. SENSOR READINGS
# ==================================================

class SensorReading(Base):
    __tablename__ = "sensor_readings"

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        default=uuid4,
        server_default=text("gen_random_uuid()"),
    )

    container_id: Mapped[UUID] = mapped_column(
        ForeignKey(
            f"{DB_SCHEMA}.containers.id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )

    fill_percent: Mapped[Decimal] = mapped_column(
        Numeric(5, 2),
        nullable=False,
    )

    raw_distance_mm: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    source: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
    )

    quality_status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        server_default=text("'valid'"),
    )

    measured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    __table_args__ = (
        CheckConstraint(
            "fill_percent BETWEEN 0 AND 100",
            name="fill_percent_valid",
        ),
        CheckConstraint(
            "raw_distance_mm IS NULL OR raw_distance_mm >= 0",
            name="raw_distance_valid",
        ),
        CheckConstraint(
            "source IN ('hardware', 'simulated')",
            name="source_valid",
        ),
        CheckConstraint(
            "quality_status IN ('valid', 'suspect', 'invalid')",
            name="quality_status_valid",
        ),
        Index(
            "ix_sensor_readings_container_measured_at",
            "container_id",
            "measured_at",
        ),
    )

    container: Mapped[Container] = relationship(
        back_populates="sensor_readings",
    )
