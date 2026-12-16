
"""create core operational tables

Revision ID: 897ef5054d4c
Revises:
Create Date: 2026-11-24 21:59:08.890942

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
import geoalchemy2


# Revision identifiers
revision: str = "897ef5054d4c"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create DAWR core operational tables."""

    # 1. Routing nodes
    op.create_table(
        "routing_nodes",

        sa.Column(
            "node_id",
            sa.String(80),
            nullable=False,
        ),

        sa.Column(
            "node_type",
            sa.String(20),
            nullable=False,
        ),

        sa.Column(
            "location",
            geoalchemy2.types.Geometry(
                geometry_type="POINT",
                srid=4326,
                dimension=2,
                from_text="ST_GeomFromEWKT",
                name="geometry",
                nullable=False,
                spatial_index=False,
            ),
            nullable=False,
        ),

        sa.Column(
            "is_active",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),

        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),

        sa.CheckConstraint(
            "node_type IN ('depot', 'container')",
            name=op.f("ck_routing_nodes_node_type_valid"),
        ),

        sa.PrimaryKeyConstraint(
            "node_id",
            name=op.f("pk_routing_nodes"),
        ),

        sa.UniqueConstraint(
            "node_id",
            "node_type",
            name="uq_routing_nodes_id_type",
        ),

        schema="dawr",
    )

    # Explicit spatial index.
    # spatial_index=False above prevents duplicate creation.
    op.create_index(
        "idx_routing_nodes_location",
        "routing_nodes",
        ["location"],
        unique=False,
        schema="dawr",
        postgresql_using="gist",
    )

    # 2. Containers
    op.create_table(
        "containers",

        sa.Column(
            "id",
            sa.UUID(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),

        sa.Column(
            "code",
            sa.String(40),
            nullable=False,
        ),

        sa.Column(
            "node_id",
            sa.String(80),
            nullable=False,
        ),

        sa.Column(
            "node_type",
            sa.String(20),
            server_default=sa.text("'container'"),
            nullable=False,
        ),

        sa.Column(
            "capacity_liters",
            sa.Numeric(10, 2),
            nullable=False,
        ),

        sa.Column(
            "collection_threshold_percent",
            sa.Numeric(5, 2),
            server_default=sa.text("80.00"),
            nullable=False,
        ),

        sa.Column(
            "status",
            sa.String(20),
            server_default=sa.text("'active'"),
            nullable=False,
        ),

        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),

        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),

        sa.CheckConstraint(
            "node_type = 'container'",
            name=op.f("ck_containers_node_type_matches_container"),
        ),

        sa.CheckConstraint(
            "status IN ('active', 'inactive', 'maintenance')",
            name=op.f("ck_containers_status_valid"),
        ),

        sa.CheckConstraint(
            "capacity_liters > 0",
            name=op.f("ck_containers_capacity_positive"),
        ),

        sa.CheckConstraint(
            "collection_threshold_percent BETWEEN 0 AND 100",
            name=op.f("ck_containers_threshold_valid"),
        ),

        sa.ForeignKeyConstraint(
            ["node_id", "node_type"],
            [
                "dawr.routing_nodes.node_id",
                "dawr.routing_nodes.node_type",
            ],
            name="fk_containers_routing_node_type",
            ondelete="RESTRICT",
        ),

        sa.PrimaryKeyConstraint(
            "id",
            name=op.f("pk_containers"),
        ),

        sa.UniqueConstraint(
            "code",
            name=op.f("uq_containers_code"),
        ),

        sa.UniqueConstraint(
            "node_id",
            name=op.f("uq_containers_node_id"),
        ),

        schema="dawr",
    )

    # 3. Depots
    op.create_table(
        "depots",

        sa.Column(
            "node_id",
            sa.String(80),
            nullable=False,
        ),

        sa.Column(
            "node_type",
            sa.String(20),
            server_default=sa.text("'depot'"),
            nullable=False,
        ),

        sa.Column(
            "code",
            sa.String(40),
            nullable=False,
        ),

        sa.Column(
            "name",
            sa.String(120),
            nullable=False,
        ),

        sa.CheckConstraint(
            "node_type = 'depot'",
            name=op.f("ck_depots_node_type_matches_depot"),
        ),

        sa.ForeignKeyConstraint(
            ["node_id", "node_type"],
            [
                "dawr.routing_nodes.node_id",
                "dawr.routing_nodes.node_type",
            ],
            name="fk_depots_routing_node_type",
            ondelete="RESTRICT",
        ),

        sa.PrimaryKeyConstraint(
            "node_id",
            name=op.f("pk_depots"),
        ),

        sa.UniqueConstraint(
            "code",
            name=op.f("uq_depots_code"),
        ),

        schema="dawr",
    )

    # 4. Sensor readings
    op.create_table(
        "sensor_readings",

        sa.Column(
            "id",
            sa.UUID(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),

        sa.Column(
            "container_id",
            sa.UUID(),
            nullable=False,
        ),

        sa.Column(
            "fill_percent",
            sa.Numeric(5, 2),
            nullable=False,
        ),

        sa.Column(
            "raw_distance_mm",
            sa.Integer(),
            nullable=True,
        ),

        sa.Column(
            "source",
            sa.String(20),
            nullable=False,
        ),

        sa.Column(
            "quality_status",
            sa.String(20),
            server_default=sa.text("'valid'"),
            nullable=False,
        ),

        sa.Column(
            "measured_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),

        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),

        sa.CheckConstraint(
            "quality_status IN ('valid', 'suspect', 'invalid')",
            name=op.f("ck_sensor_readings_quality_status_valid"),
        ),

        sa.CheckConstraint(
            "source IN ('hardware', 'simulated')",
            name=op.f("ck_sensor_readings_source_valid"),
        ),

        sa.CheckConstraint(
            "fill_percent BETWEEN 0 AND 100",
            name=op.f("ck_sensor_readings_fill_percent_valid"),
        ),

        sa.CheckConstraint(
            "raw_distance_mm IS NULL OR raw_distance_mm >= 0",
            name=op.f("ck_sensor_readings_raw_distance_valid"),
        ),

        sa.ForeignKeyConstraint(
            ["container_id"],
            ["dawr.containers.id"],
            name=op.f("fk_sensor_readings_container_id_containers"),
            ondelete="RESTRICT",
        ),

        sa.PrimaryKeyConstraint(
            "id",
            name=op.f("pk_sensor_readings"),
        ),

        schema="dawr",
    )

    op.create_index(
        "ix_sensor_readings_container_measured_at",
        "sensor_readings",
        ["container_id", "measured_at"],
        unique=False,
        schema="dawr",
    )

    # 5. Vehicles
    op.create_table(
        "vehicles",

        sa.Column(
            "id",
            sa.UUID(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),

        sa.Column(
            "code",
            sa.String(40),
            nullable=False,
        ),

        sa.Column(
            "capacity_liters",
            sa.Numeric(10, 2),
            nullable=False,
        ),

        sa.Column(
            "max_reloads",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),

        sa.Column(
            "shift_limit_minutes",
            sa.Integer(),
            nullable=False,
        ),

        sa.Column(
            "start_depot_node_id",
            sa.String(80),
            nullable=False,
        ),

        sa.Column(
            "reload_depot_node_id",
            sa.String(80),
            nullable=False,
        ),

        sa.Column(
            "end_depot_node_id",
            sa.String(80),
            nullable=False,
        ),

        sa.Column(
            "status",
            sa.String(20),
            server_default=sa.text("'available'"),
            nullable=False,
        ),

        sa.CheckConstraint(
            "status IN ('available', 'in_service', 'maintenance', 'disabled')",
            name=op.f("ck_vehicles_status_valid"),
        ),

        sa.CheckConstraint(
            "capacity_liters > 0",
            name=op.f("ck_vehicles_capacity_positive"),
        ),

        sa.CheckConstraint(
            "max_reloads >= 0",
            name=op.f("ck_vehicles_max_reloads_valid"),
        ),

        sa.CheckConstraint(
            "shift_limit_minutes > 0",
            name=op.f("ck_vehicles_shift_limit_valid"),
        ),

        sa.ForeignKeyConstraint(
            ["end_depot_node_id"],
            ["dawr.depots.node_id"],
            name=op.f("fk_vehicles_end_depot_node_id_depots"),
            ondelete="RESTRICT",
        ),

        sa.ForeignKeyConstraint(
            ["reload_depot_node_id"],
            ["dawr.depots.node_id"],
            name=op.f("fk_vehicles_reload_depot_node_id_depots"),
            ondelete="RESTRICT",
        ),

        sa.ForeignKeyConstraint(
            ["start_depot_node_id"],
            ["dawr.depots.node_id"],
            name=op.f("fk_vehicles_start_depot_node_id_depots"),
            ondelete="RESTRICT",
        ),

        sa.PrimaryKeyConstraint(
            "id",
            name=op.f("pk_vehicles"),
        ),

        sa.UniqueConstraint(
            "code",
            name=op.f("uq_vehicles_code"),
        ),

        schema="dawr",
    )


def downgrade() -> None:
    """Remove DAWR core operational tables."""

    op.drop_table("vehicles", schema="dawr")

    op.drop_index(
        "ix_sensor_readings_container_measured_at",
        table_name="sensor_readings",
        schema="dawr",
    )

    op.drop_table("sensor_readings", schema="dawr")
    op.drop_table("depots", schema="dawr")
    op.drop_table("containers", schema="dawr")

    op.drop_index(
        "idx_routing_nodes_location",
        table_name="routing_nodes",
        schema="dawr",
    )

    op.drop_table("routing_nodes", schema="dawr")
