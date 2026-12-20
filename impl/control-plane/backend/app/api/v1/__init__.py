from fastapi import APIRouter
from app.api.v1.endpoints import models, experiments, hardware, analysis, remote, system, candidates, targets

api_router = APIRouter()

# 注册各个模块的路由
api_router.include_router(
    models.router,
    prefix="/models",
    tags=["Models"]
)

api_router.include_router(
    experiments.router,
    prefix="/experiments",
    tags=["Experiments"]
)

api_router.include_router(
    hardware.router,
    prefix="/hardware",
    tags=["Hardware"]
)

api_router.include_router(
    analysis.router,
    prefix="/analysis",
    tags=["Analysis"]
)

api_router.include_router(
    remote.router,
    prefix="/remote",
    tags=["RemoteBenchmark"]
)
api_router.include_router(
    system.router,
    prefix="/system",
    tags=["System"]
)
api_router.include_router(candidates.router, prefix='/candidates', tags=['ModelCandidates'])
api_router.include_router(
    targets.router,
    prefix="/targets",
    tags=["Targets"]
)
