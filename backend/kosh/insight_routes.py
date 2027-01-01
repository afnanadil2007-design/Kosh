"""Explicit routes for read models, scenario previews and deliberate review checkpoints."""

from fastapi import APIRouter

from kosh import contracts as c
from kosh import desk_insights as views
from kosh.desk import DeskService
from kosh.strategy_language import interpret_strategy


def insight_routes(service: DeskService) -> APIRouter:
    router = APIRouter(prefix="/api")

    @router.get("/activity", response_model=list[c.ActivityEvent])
    def activity(start: str | None = None, end: str | None = None) -> list[c.ActivityEvent]:
        return views.activity(service, start, end)

    @router.get("/activity/{event_id}", response_model=c.ActivityDetail)
    def activity_detail(event_id: str) -> c.ActivityDetail:
        return views.activity_detail(service, event_id)

    @router.post("/reviews", response_model=c.ReviewComparison)
    def review(request: c.ReviewRequest) -> c.ReviewComparison:
        return views.checkpoint(service, request)

    @router.post("/goals/preview", response_model=c.GoalPreview)
    def preview(request: c.GoalPreviewInput) -> c.GoalPreview:
        return views.preview(service, request)

    @router.post("/strategies/interpret", response_model=c.StrategyDraft)
    def strategy(request: c.StrategyDraftInput) -> c.StrategyDraft:
        return interpret_strategy(request.text)

    return router
