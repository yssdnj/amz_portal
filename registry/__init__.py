"""Central project registry loader and compatibility adapters."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

DEFAULT_REGISTRY_PATH = Path(__file__).resolve().with_name("projects.json")
ALLOWED_TYPES = {"web", "client", "mcp", "job"}


def _validate_registry(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise RuntimeError("Invalid registry: root must be a JSON object")

    layers = data.get("layers")
    platforms = data.get("platforms")
    projects = data.get("projects")
    if not isinstance(layers, list) or not isinstance(platforms, list) or not isinstance(projects, list):
        raise RuntimeError("Invalid registry: layers, platforms, and projects must be lists")

    layer_ids: set[str] = set()
    for layer in layers:
        if not isinstance(layer, dict) or not isinstance(layer.get("id"), str) or not layer["id"].strip():
            raise RuntimeError("Invalid registry: each layer must have a non-empty string id")
        if layer["id"] in layer_ids:
            raise RuntimeError(f"Invalid registry: duplicate layer id '{layer['id']}'")
        layer_ids.add(layer["id"])

    platform_ids: set[str] = set()
    for plat in platforms:
        if not isinstance(plat, dict) or not isinstance(plat.get("id"), str) or not plat["id"].strip():
            raise RuntimeError("Invalid registry: each platform must have a non-empty string id")
        if plat["id"] in platform_ids:
            raise RuntimeError(f"Invalid registry: duplicate platform id '{plat['id']}'")
        platform_ids.add(plat["id"])

    seen_ids: set[str] = set()
    seen_ports: set[int] = set()
    for proj in projects:
        if not isinstance(proj, dict):
            raise RuntimeError("Invalid registry: each project must be an object")
        pid = proj.get("id")
        if not isinstance(pid, str) or not pid.strip():
            raise RuntimeError("Invalid registry: project id must be a non-empty string")
        if pid in seen_ids:
            raise RuntimeError(f"Invalid registry: duplicate project id '{pid}'")
        seen_ids.add(pid)

        if not isinstance(proj.get("name"), str) or not proj["name"].strip():
            raise RuntimeError(f"Invalid registry: project '{pid}' missing non-empty name")
        if proj.get("platform") not in platform_ids:
            raise RuntimeError(f"Invalid registry: project '{pid}' references unknown platform")
        if proj.get("layer") not in layer_ids:
            raise RuntimeError(f"Invalid registry: project '{pid}' references unknown layer")

        ptype = proj.get("type")
        if ptype not in ALLOWED_TYPES:
            raise RuntimeError(f"Invalid registry: project '{pid}' has unsupported type")

        if ptype == "web":
            port = proj.get("port")
            if isinstance(port, bool) or not isinstance(port, int) or not (1 <= port <= 65535):
                raise RuntimeError(f"Invalid registry: web project '{pid}' must have valid integer port")
            if port in seen_ports:
                raise RuntimeError(f"Invalid registry: duplicate port {port}")
            seen_ports.add(port)

            project_dir = proj.get("project")
            command = proj.get("command")
            if not isinstance(project_dir, str) or not project_dir.strip():
                raise RuntimeError(f"Invalid registry: web project '{pid}' missing project directory")
            if not isinstance(command, list) or not command or not all(isinstance(c, str) and c for c in command):
                raise RuntimeError(f"Invalid registry: web project '{pid}' must have non-empty string command list")
        elif ptype == "client":
            project_dir = proj.get("project")
            if not isinstance(project_dir, str) or not project_dir.strip():
                raise RuntimeError(f"Invalid registry: client project '{pid}' missing project directory")
        elif ptype == "mcp":
            mcp_server = proj.get("mcp_server")
            if not isinstance(mcp_server, str) or not mcp_server.strip():
                raise RuntimeError(f"Invalid registry: mcp project '{pid}' missing mcp_server")

    return data


def load_registry(path: Path | str | None = None) -> dict[str, Any]:
    target = Path(path) if path is not None else DEFAULT_REGISTRY_PATH
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"Failed to load registry from {target}: {exc}") from None
    return _validate_registry(raw)


def web_services(registry: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        proj["id"]: {"name": proj["name"], "port": proj["port"]}
        for proj in registry["projects"]
        if proj.get("type") == "web"
    }


def project_config(registry: dict[str, Any]) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for proj in registry["projects"]:
        if proj.get("type") != "web":
            continue
        cfg: dict[str, Any] = {
            "project": proj["project"],
            "command": list(proj["command"]),
        }
        for opt in ("cwd", "python_version", "port_env"):
            val = proj.get(opt)
            if val is not None and val != "":
                cfg[opt] = val
        result[proj["id"]] = cfg
    return result


REGISTRY = load_registry()
