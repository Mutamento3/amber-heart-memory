"""Admin routes for OpenAI-compatible platforms and background model roles."""

import asyncio
from dataclasses import asdict
import os
from uuid import UUID

import httpx
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, StrictStr
from starlette.concurrency import run_in_threadpool

from memory_core.models.http_transport import ModelCallError, post_json
from ..models.role_config import BACKUP_ROLES, ROLE_LABELS, removable_model_env
from .model_configuration import Assignment, PlatformInUse, platform_credentials


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class KeyBody(Body):
    api_key: StrictStr


class PlatformBody(KeyBody):
    base_url: StrictStr
    name: StrictStr


class TestModelBody(Body):
    model: StrictStr | None = None


class TestCredentialsBody(KeyBody, TestModelBody):
    base_url: StrictStr


class ModelsBody(Body):
    models: list[StrictStr]


class RoleBody(Body):
    platform_id: UUID | None = None
    model: StrictStr | None = None
    backup_platform_id: UUID | None = None
    backup_model: StrictStr | None = None


def model_name(value):
    value = value.strip()
    if not value or len(value) > 256:
        raise ValueError("模型名称须为 1–256 字符的非空文本")
    return value


async def fetch_models(base_url, api_key):
    try:
        async with asyncio.timeout(10):
            async with httpx.AsyncClient(follow_redirects=False, trust_env=False) as client:
                response = await client.get(base_url.rstrip("/") + "/models",
                    headers={"Authorization": "Bearer " + api_key})
                response.raise_for_status()
                value = response.json()
        rows = value.get("data") if isinstance(value, dict) else None
        if not isinstance(rows, list):
            raise ValueError
        models = []
        for row in rows:
            name = row.get("id") if isinstance(row, dict) else None
            if not isinstance(name, str):
                raise ValueError
            if api_key not in name:
                models.append(model_name(name))
        return list(dict.fromkeys(models))
    except (TimeoutError, httpx.HTTPError, ValueError):
        raise ModelCallError("model_list_unavailable") from None


async def test_connection(base_url, api_key, model):
    try:
        await fetch_models(base_url, api_key)
        return {"ok": True, "method": "models"}
    except ModelCallError:
        if model is None:
            return {"ok": False, "code": "model_list_unavailable"}
    model = model_name(model)
    try:
        result = await post_json(base_url, api_key, "chat/completions", dict(
            model=model, messages=[{"role": "user", "content": "Reply OK."}], max_tokens=16, stream=False,
        ), role="platform_test", timeout=10)
        choices = result.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            return {"ok": False, "code": "platform_test_invalid_response"}
        if not isinstance(choices[0].get("message"), dict):
            return {"ok": False, "code": "platform_test_invalid_response"}
        return {"ok": True, "method": "chat_completions"}
    except ModelCallError as exc:
        return {"ok": False, "code": exc.code}


def attach_model_configuration(app, config, *, recall_models):
    platforms_path = "/api/model-platforms"
    platform_path = platforms_path + "/{platform_id}"
    removable = [name for name in removable_model_env(recall_models.embedding) if name in os.environ]

    @app.get("/api/model-configuration/status")
    def configuration_status():
        snapshot = config.snapshot
        return {
            "embedding_model": recall_models.embedding.model,
            "document_rerank_model": recall_models.reranker.model,
            "removable_env": removable if snapshot.roles or snapshot.platforms else [],
        }

    @app.get(platforms_path)
    def platforms():
        return [platform.public() for platform in config.snapshot.platforms.values()]

    @app.post(platforms_path, status_code=201)
    def add_platform(body: PlatformBody):
        return config.add_platform(body.name, body.base_url, body.api_key).public()

    @app.post(platforms_path + "/test")
    async def test_credentials(body: TestCredentialsBody):
        base_url, key = platform_credentials(body.base_url, body.api_key)
        return await test_connection(base_url, key, body.model)

    @app.delete(platform_path)
    def delete_platform(platform_id: UUID, body: Body):
        try:
            config.delete_platform(platform_id)
        except PlatformInUse as exc:
            return JSONResponse({"detail": str(exc), "code": "platform_in_use", "roles": exc.roles}, 409)
        return {"deleted": True}

    @app.put(platform_path + "/key")
    def change_key(platform_id: UUID, body: KeyBody):
        return config.change_key(platform_id, body.api_key).public()

    @app.put(platform_path + "/default")
    def set_default(platform_id: UUID, body: Body):
        return config.set_default(platform_id).public()

    @app.post(platform_path + "/test")
    async def test_platform(platform_id: UUID, body: TestModelBody):
        platform = config.platform(platform_id)
        return await test_connection(platform.base_url, platform.api_key, body.model)

    @app.post(platform_path + "/models/refresh")
    async def refresh_models(platform_id: UUID, body: Body):
        platform = config.platform(platform_id)
        try:
            models = await fetch_models(platform.base_url, platform.api_key)
        except ModelCallError as exc:
            return JSONResponse({"detail": "上游未能返回模型列表，可手填模型", "code": exc.code}, 502)
        saved = await run_in_threadpool(config.save_model_list, platform.id, models, source_key=platform.api_key)
        return saved.public()

    @app.put(platform_path + "/chat-models")
    def save_chat_models(platform_id: UUID, body: ModelsBody):
        return config.save_model_list(platform_id, [model_name(name) for name in body.models]).public()

    @app.get("/api/model-roles")
    def roles():
        assigned = config.snapshot.roles
        return {name: dict(asdict(assigned.get(name, Assignment())), label=label, supports_backup=name in BACKUP_ROLES)
            for name, label in ROLE_LABELS.items()}

    @app.put("/api/model-roles/{name}")
    def set_role(name: str, body: RoleBody):
        role = Assignment(body.platform_id, model_name(body.model) if body.model is not None else None,
            body.backup_platform_id, model_name(body.backup_model) if body.backup_model is not None else None)
        return asdict(config.set_role(name, role))
