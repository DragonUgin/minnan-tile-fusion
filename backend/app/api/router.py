from fastapi import APIRouter

from app.api import (
    assets,
    auth,
    configs,
    exports,
    external_reviews,
    intake_drafts,
    models,
    monitoring,
    patterns,
    reviews,
    sample_imports,
    samples,
    search,
    tasks,
    users,
)

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(auth.router)
api_router.include_router(users.router)
api_router.include_router(patterns.router)
api_router.include_router(search.router)
api_router.include_router(assets.router)
api_router.include_router(sample_imports.router)
api_router.include_router(samples.router)
api_router.include_router(configs.router)
api_router.include_router(models.router)
api_router.include_router(monitoring.router)
api_router.include_router(tasks.router)
api_router.include_router(reviews.router)
api_router.include_router(external_reviews.router)
api_router.include_router(intake_drafts.router)
api_router.include_router(exports.router)