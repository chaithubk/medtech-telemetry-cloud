"""Health check endpoint."""

from fastapi import APIRouter

from api.models import HealthResponse
from api.services import database
from api.services.mqtt_client import mqtt_client

router = APIRouter()


@router.get("/health", response_model=HealthResponse)
async def health_check():
    """Service health, including the broker and database this service depends on."""
    mqtt_ok = mqtt_client.is_connected
    database_ok = await database.is_available()
    healthy = mqtt_ok and database_ok
    return HealthResponse(
        status="healthy" if healthy else "degraded",
        message=(
            "MedTech Telemetry Cloud API is running"
            if healthy
            else "API is running, but telemetry is not being received or stored"
        ),
        mqtt="connected" if mqtt_ok else "disconnected",
        database="connected" if database_ok else "unavailable",
        storage_backlog=mqtt_client.storage_backlog,
    )
