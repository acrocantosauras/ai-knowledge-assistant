"""Static checks on the production deployment files."""

import re
from pathlib import Path

import pytest
import yaml

from app.config import Settings

ROOT = Path(__file__).resolve().parent.parent

# Settings that Compose sets itself or that make no sense in the container.
NOT_OPERATOR_SETTINGS = {
    "app_name",
    "app_version",
    "test_database_url",
    "database_echo",
    "jwt_algorithm",
    "local_embedding_model_path",  # the image has no local-model library
}


class _ComposeLoader(yaml.SafeLoader):
    """Understands Compose's !reset and !override tags."""


def _tagged(loader, node):
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node)
    return loader.construct_scalar(node)


_ComposeLoader.add_constructor("!reset", _tagged)
_ComposeLoader.add_constructor("!override", _tagged)


def _load(name: str) -> dict:
    text = (ROOT / name).read_text(encoding="utf-8")
    return yaml.load(text, Loader=_ComposeLoader)  # noqa: S506


def _api_environment() -> dict:
    base = _load("docker-compose.yml")["services"]["api"]["environment"]
    production = _load("docker-compose.prod.yml")["services"]["api"]["environment"]
    return {**base, **production}


@pytest.mark.parametrize(
    "field", sorted(set(Settings.model_fields) - NOT_OPERATOR_SETTINGS)
)
def test_every_operator_setting_reaches_the_api_container(field) -> None:
    assert f"APP_{field.upper()}" in _api_environment()


def test_optional_settings_keep_the_application_default_when_unset() -> None:
    """A null value passes a variable through only if the operator set it."""
    environment = _api_environment()
    for name in ("APP_LLM_MODEL", "APP_RATE_LIMIT_AUTH", "APP_EMBEDDING_DIMENSION"):
        assert environment[name] is None, name


def test_every_variable_in_the_production_example_is_used() -> None:
    example = (ROOT / ".env.production.example").read_text(encoding="utf-8")
    names = re.findall(r"^#?\s?([A-Z][A-Z0-9_]+)=", example, flags=re.MULTILINE)
    compose = "".join(
        (ROOT / file).read_text(encoding="utf-8")
        for file in ("docker-compose.yml", "docker-compose.prod.yml")
    )
    assert names
    for name in names:
        assert re.search(rf"\$\{{{name}\b|^\s+{name}:", compose, re.MULTILINE), name


def test_only_the_proxy_is_published_beyond_this_machine() -> None:
    services = _load("docker-compose.prod.yml")["services"]
    assert services["postgres"]["ports"] == []
    assert services["redis"]["ports"] == []
    assert services["api"]["ports"] == ["127.0.0.1:${APP_PORT:-8000}:8000"]
    published = {name for name, s in services.items() if s.get("ports")}
    assert published == {"api", "caddy"}
    text = (ROOT / "docker-compose.prod.yml").read_text(encoding="utf-8")
    assert "ports: !override" in text  # otherwise the public mapping is merged in


def test_api_trusts_forwarded_addresses_from_the_proxy_only() -> None:
    services = _load("docker-compose.prod.yml")["services"]
    proxy_address = services["caddy"]["networks"]["default"]["ipv4_address"]
    assert _api_environment()["FORWARDED_ALLOW_IPS"] == proxy_address
    assert "*" not in proxy_address


def test_proxy_image_is_pinned_and_keeps_its_certificates() -> None:
    document = _load("docker-compose.prod.yml")
    caddy = document["services"]["caddy"]
    assert re.fullmatch(r"caddy:\d+\.\d+\.\d+-alpine", caddy["image"])
    assert "caddy_data:/data" in caddy["volumes"]
    assert "caddy_data" in document["volumes"]


def test_proxy_size_limit_leaves_room_above_the_app_limit() -> None:
    """Otherwise users get the proxy's refusal instead of the app's."""
    from app.core.http_safety import MAX_UPLOAD_REQUEST_BYTES

    caddyfile = (ROOT / "deploy" / "Caddyfile").read_text(encoding="utf-8")
    number, unit = re.search(r"max_size\s+(\d+)\s*([A-Za-z]+)", caddyfile).groups()
    # Caddy: MB is 1,000,000 bytes and MiB is 1,048,576.
    proxy_limit = int(number) * {"MB": 1000**2, "MiB": 1024**2}[unit]

    assert proxy_limit >= MAX_UPLOAD_REQUEST_BYTES + 1024**2
    assert "handle_errors 413" in caddyfile  # and its refusal is still readable


@pytest.mark.parametrize(
    "field", sorted(set(Settings.model_fields) - NOT_OPERATOR_SETTINGS)
)
def test_readme_documents_every_operator_setting_with_its_default(field) -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    name = f"APP_{field.upper()}"
    row = re.search(rf"^\| `{name}` \| ([^|]*)\|", readme, re.MULTILINE)
    assert row, f"{name} is not in the README table"
    default = Settings.model_fields[field].default
    if isinstance(default, int | float) or field.startswith("rate_limit"):
        assert f"`{default}`" in row.group(1), (name, default)
