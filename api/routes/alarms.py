"""Alarm history: what the device reported. Alarms are raised and acknowledged at the bedside."""

from typing import Optional

from fastapi import APIRouter, Query

from api.services import database

router = APIRouter()


@router.get("/alarms/events")
async def get_alarm_events(
    limit: int = Query(20, ge=1, le=100),
    before_id: Optional[int] = Query(
        None, ge=1, le=2**63 - 1, description="Only events older than this id"
    ),
):
    """Get alarm events, newest first."""
    return await database.get_alarm_events(limit=limit, before_id=before_id)
