from fastapi import APIRouter

from app.api import (
    assets,
    auth,
    cleaning,
    configs,
    exports,
    external_reviews,
    intake_drafts,
    library,
    models,
    monitoring,
    patterns,
    pipeline,
    pr_pool,
    reviews,
    sample_imports,
    samples,
    search,
    settings,
    tasks,
    users,
)

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(auth.router)
api_router.include_router(cleaning.router)
api_router.include_router(users.router)
api_router.include_router(patterns.router)
api_router.include_router(library.router)
api_router.include_router(search.router)
api_router.include_router(assets.router)
api_router.include_router(sample_imports.router)
api_router.include_router(samples.router)
api_router.include_router(configs.router)
api_router.include_router(settings.router)
api_router.include_router(models.router)
api_router.include_router(monitoring.router)
api_router.include_router(tasks.router)
api_router.include_router(reviews.router)
api_router.include_router(pr_pool.router)
api_router.include_router(pipeline.router)
api_router.include_router(external_reviews.router)
api_router.include_router(intake_drafts.router)
api_router.include_router(exports.router)
