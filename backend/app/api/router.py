from fastapi import APIRouter

from app.api.routes import competitions, compliance, evidence, health, rules, stage2, stage5, submissions

api_v1_router = APIRouter()
api_v1_router.include_router(health.router)
api_v1_router.include_router(competitions.router)
api_v1_router.include_router(rules.router)
api_v1_router.include_router(submissions.router)
api_v1_router.include_router(stage2.router)
api_v1_router.include_router(stage5.router)
api_v1_router.include_router(compliance.router)
api_v1_router.include_router(evidence.router)
