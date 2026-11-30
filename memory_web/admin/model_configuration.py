"""Model configuration is read from a process-local snapshot and written by the owner."""

from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from threading import Lock
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from cryptography.fernet import InvalidToken

from memory_core.models.model_config import ModelRole
from memory_core.storage.db import connect
from ..models.role_config import BACKUP_ROLES, MAX_CHAT_MODEL_ID_LENGTH, ROLE_LABELS, legacy_role_models
from .access_keys import KeyConfigurationError, key_cipher


PLATFORM_QUERY = """SELECT id,name,base_url,ciphertext,is_default,available_models,chat_models
    FROM memory_web.model_platforms ORDER BY name"""
ROLE_QUERY = """SELECT role,platform_id,model,backup_platform_id,backup_model
    FROM memory_web.model_roles"""


@dataclass(frozen=True)
class Platform:
    id: UUID
    name: str
    base_url: str
    api_key: str = field(repr=False)
    is_default: bool = False
    available_models: tuple[str, ...] = ()
    chat_models: tuple[str, ...] = ()

    def public(self):
        return dict(id=self.id, name=self.name, base_url=self.base_url, is_default=self.is_default,
            key_last4=self.api_key[-4:] if len(self.api_key) > 4 else None,
            available_models=self.available_models, chat_models=self.chat_models)


@dataclass(frozen=True)
class Assignment:
    platform_id: UUID | None = None
    model: str | None = None
    backup_platform_id: UUID | None = None
    backup_model: str | None = None


@dataclass(frozen=True)
class Snapshot:
    platforms: dict[UUID, Platform]
    roles: dict[str, Assignment]

    @property
    def default_platform(self):
        return next((platform for platform in self.platforms.values() if platform.is_default), None)

    def chat_route(self, model):
        prefix, slash, suffix = model.partition("/")
        if slash:
            for platform in self.platforms.values():
                if platform.name == prefix:
                    return platform, suffix
        return self.default_platform, model

    def models_for(self, name):
        def resolve(platform_id, model):
            platform = self.platforms.get(platform_id)
            return ModelRole(model, platform.base_url, platform.api_key) if platform else ModelRole(model)

        role = self.roles.get(name, Assignment())
        return resolve(role.platform_id, role.model), resolve(role.backup_platform_id, role.backup_model)


class PlatformInUse(ValueError):
    def __init__(self, roles):
        self.roles = roles
        super().__init__("平台仍被以下岗位使用：" + "、".join(ROLE_LABELS[name] for name in roles))


def platform_credentials(base_url, api_key):
    base_url, api_key = base_url.strip().rstrip("/"), api_key.strip()
    # People often paste the full endpoint; the platform address stops at /v1.
    base_url = base_url.removesuffix("/chat/completions").rstrip("/")
    if not api_key or not api_key.isascii() or not api_key.isprintable():
        raise ValueError("请填写有效的 API key")
    ModelRole(base_url=base_url, api_key=api_key)
    return base_url, api_key


class ModelConfiguration:
    def __init__(self, settings, legacy_settings):
        self.config_dsn = settings.config_dsn
        self.cipher = key_cipher(settings.access_key_master) if settings.access_key_master else None
        self.lock = Lock()
        with connect(settings.dsn) as connection:
            self.snapshot = self._read(connection)
        if not self.snapshot.platforms and not self.snapshot.roles:
            with self._write() as connection:
                connection.execute("SELECT pg_advisory_xact_lock(7242261004)")
                current = self._read(connection)
                if not current.platforms and not current.roles:
                    self._seed(connection, legacy_settings())

    def _encrypt(self, key):
        if self.cipher is None:
            raise KeyConfigurationError("请配置 MEMORY_ACCESS_KEY_MASTER_KEY，以加密平台 API key")
        return self.cipher.encrypt(key.encode()).decode("ascii")

    def _decrypt(self, ciphertext):
        if self.cipher is not None:
            try:
                return self.cipher.decrypt(ciphertext.encode()).decode()
            except (InvalidToken, ValueError):
                pass
        raise KeyConfigurationError("无法解密平台 API key，请恢复正确的 MEMORY_ACCESS_KEY_MASTER_KEY")

    def _read(self, connection):
        platforms = {}
        for row in connection.execute(PLATFORM_QUERY):
            platform = Platform(
                row["id"], row["name"], row["base_url"], self._decrypt(row["ciphertext"]), row["is_default"],
                tuple(row["available_models"]), tuple(row["chat_models"]),
            )
            platforms[platform.id] = platform
        roles = {}
        for row in connection.execute(ROLE_QUERY):
            name = row.pop("role")
            roles[name] = Assignment(**row)
        return Snapshot(platforms, roles)

    @contextmanager
    def _write(self):
        # Keep concurrent saves in commit order. Each caller reads one complete snapshot.
        with self.lock:
            with connect(self.config_dsn) as connection:
                yield connection
                current = self._read(connection)
            self.snapshot = current

    def _insert_platform(self, connection, name, base_url, key, is_default):
        platform_id = uuid4()
        connection.execute("""INSERT INTO memory_web.model_platforms (id,name,base_url,ciphertext,is_default)
            VALUES (%s,%s,%s,%s,%s)""", (platform_id, name, base_url, self._encrypt(key), is_default))
        return platform_id

    def _seed(self, connection, legacy):
        pairs, names = {}, set()

        def platform_for(base_url, key, is_default=False):
            if not base_url or not key:
                return None
            pair = (base_url, key)
            if pair not in pairs:
                host = urlsplit(base_url).hostname
                base_name = {"openrouter.ai": "OpenRouter", "api.deepseek.com": "DeepSeek"}.get(host, host)
                name, suffix = base_name, 2
                while name in names:
                    name = f"{base_name}-{suffix}"
                    suffix += 1
                pairs[pair] = self._insert_platform(connection, name, base_url, key, is_default)
                names.add(name)
            return pairs[pair]

        platform_for(legacy.upstream_base_url, legacy.upstream_api_key, is_default=True)
        assignments = {}
        for name in ROLE_LABELS:
            primary, backup = legacy_role_models(legacy, name)
            primary_id = platform_for(primary.base_url, primary.api_key)
            assignments[name] = Assignment(primary_id if primary.model else None, primary.model,
                primary_id if backup.model else None, backup.model)
        if pairs or any(assignment.model for assignment in assignments.values()):
            # Even if all platforms are later deleted, these rows record completed migration.
            for name, assignment in assignments.items():
                self._save_role(connection, name, assignment)

    def models_for(self, name):
        return self.snapshot.models_for(name)

    def platform(self, platform_id):
        platform = self.snapshot.platforms.get(platform_id)
        if platform is None:
            raise ValueError("平台不存在")
        return platform

    def add_platform(self, name, base_url, key):
        name = name.strip()
        if not name or "/" in name:
            raise ValueError("平台名称不能为空或包含 /")
        base_url, key = platform_credentials(base_url, key)
        with self._write() as connection:
            platforms = self.snapshot.platforms.values()
            if any(platform.name == name for platform in platforms):
                raise ValueError("平台名称已存在")
            is_default = self.snapshot.default_platform is None
            platform_id = self._insert_platform(connection, name, base_url, key, is_default)
            if not self.snapshot.roles:
                for role in ROLE_LABELS:
                    self._save_role(connection, role, Assignment())
        return Platform(platform_id, name, base_url, key, is_default)

    def delete_platform(self, platform_id):
        with self._write() as connection:
            self.platform(platform_id)
            roles = [name for name, role in self.snapshot.roles.items()
                if platform_id in (role.platform_id, role.backup_platform_id)]
            if roles:
                raise PlatformInUse(roles)
            connection.execute("DELETE FROM memory_web.model_platforms WHERE id=%s", (platform_id,))

    def change_key(self, platform_id, key):
        with self._write() as connection:
            platform = self.platform(platform_id)
            _, key = platform_credentials(platform.base_url, key)
            connection.execute("UPDATE memory_web.model_platforms SET ciphertext=%s WHERE id=%s",
                (self._encrypt(key), platform_id))
        return replace(platform, api_key=key)

    def set_default(self, platform_id):
        with self._write() as connection:
            platform = self.platform(platform_id)
            if not platform.is_default:
                connection.execute("UPDATE memory_web.model_platforms SET is_default=false WHERE is_default")
                connection.execute("UPDATE memory_web.model_platforms SET is_default=true WHERE id=%s", (platform_id,))
        return replace(platform, is_default=True)

    def save_model_list(self, platform_id, models, *, source_key=None):
        models = tuple(dict.fromkeys(models))
        with self._write() as connection:
            platform = self.platform(platform_id)
            if source_key is not None and source_key != platform.api_key:
                raise ValueError("平台 key 已更新，请重新刷新模型列表")
            column = "chat_models" if source_key is None else "available_models"
            if source_key is None and any(len(platform.name) + 1 + len(model) > MAX_CHAT_MODEL_ID_LENGTH for model in models):
                raise ValueError(f"带平台前缀的聊天模型名不能超过 {MAX_CHAT_MODEL_ID_LENGTH} 个字符")
            connection.execute(f"UPDATE memory_web.model_platforms SET {column}=%s WHERE id=%s",
                (list(models), platform_id))
        return replace(platform, **{column: models})

    @staticmethod
    def _save_role(connection, name, role):
        connection.execute("""INSERT INTO memory_web.model_roles
            (role,platform_id,model,backup_platform_id,backup_model) VALUES (%s,%s,%s,%s,%s)
            ON CONFLICT (role) DO UPDATE SET platform_id=excluded.platform_id,model=excluded.model,
            backup_platform_id=excluded.backup_platform_id,backup_model=excluded.backup_model""",
            (name, role.platform_id, role.model, role.backup_platform_id, role.backup_model))

    def set_role(self, name, role):
        if name not in ROLE_LABELS:
            raise ValueError("岗位不存在")
        if role.backup_model and (name not in BACKUP_ROLES or not role.model):
            raise ValueError("此岗位不支持备用模型，或尚未配置主模型")
        for platform_id, model in ((role.platform_id, role.model), (role.backup_platform_id, role.backup_model)):
            if (platform_id is None) != (model is None):
                raise ValueError("岗位的平台和型号须一起填写或清空")
            ModelRole(model)
        with self._write() as connection:
            for platform_id in (role.platform_id, role.backup_platform_id):
                if platform_id is not None:
                    self.platform(platform_id)
            self._save_role(connection, name, role)
        return role
