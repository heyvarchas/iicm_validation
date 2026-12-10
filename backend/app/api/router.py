from fastapi import APIRouter

from app.api.routes import competitions, health, rules, submissions

api_v1_router = APIRouter()
api_v1_router.include_router(health.router)
api_v1_router.include_router(competitions.router)
api_v1_router.include_router(rules.router)
api_v1_router.include_router(submissions.router)
