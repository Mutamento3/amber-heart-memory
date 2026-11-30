CREATE TABLE memory_web.model_platforms (
    id uuid PRIMARY KEY,
    name text NOT NULL UNIQUE CHECK (btrim(name) <> '' AND strpos(name, '/') = 0),
    base_url text NOT NULL CHECK (base_url <> ''),
    ciphertext text NOT NULL CHECK (ciphertext <> ''),
    is_default boolean NOT NULL DEFAULT false,
    available_models text[] NOT NULL DEFAULT '{}',
    chat_models text[] NOT NULL DEFAULT '{}'
);
CREATE UNIQUE INDEX model_platforms_one_default ON memory_web.model_platforms (is_default) WHERE is_default;

CREATE TABLE memory_web.model_roles (
    role text PRIMARY KEY,
    platform_id uuid REFERENCES memory_web.model_platforms(id),
    model text CHECK (char_length(model) BETWEEN 1 AND 256 AND btrim(model) <> ''),
    backup_platform_id uuid REFERENCES memory_web.model_platforms(id),
    backup_model text CHECK (char_length(backup_model) BETWEEN 1 AND 256 AND btrim(backup_model) <> ''),
    CHECK (platform_id IS NULL OR model IS NOT NULL),
    CHECK (backup_model IS NULL OR model IS NOT NULL),
    CHECK (backup_platform_id IS NULL OR backup_model IS NOT NULL)
);
REVOKE ALL ON memory_web.model_platforms, memory_web.model_roles FROM PUBLIC;
