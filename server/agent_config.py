"""Persistent local CLI registrations and role bindings."""
from __future__ import annotations

from copy import deepcopy
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

import yaml


ROOT = Path(__file__).resolve().parents[1]
ROLES = ("prep", "narration", "state", "map", "image")
LEGACY_ROLES = {"decision", "narration", "image"}
PROTOCOLS = ("codex", "agy", "dsh", "generic_cli")
PLACEHOLDERS = {"model", "schema_path", "output_path", "prompt_file", "image_path"}
TOKEN = re.compile(r"\{([a-zA-Z_][a-zA-Z_0-9]*)\}")
IDENTIFIER = re.compile(r"[a-z][a-z0-9_-]{0,47}")

BUILTINS = [
    dict(id="codex", name="Codex CLI", protocol="codex", executable=None,
         default_model="gpt-6.2-sol", models=["gpt-6.2-sol", "gpt-6.2-astra", "gpt-6.1-terra"],
         timeout=120, roles=list(ROLES), args=[], args_template=[]),
    dict(id="agy", name="反重力 (Antigravity CLI)", protocol="agy", executable=None,
         default_model="gemini-4-carbon-medium",
         models=["gemini-4-carbon-high", "gemini-4-carbon-medium", "gemini-4-neon-medium"],
         timeout=300, roles=list(ROLES), args=[], args_template=[]),
    dict(id="dsh", name="DSH CLI", protocol="dsh", executable=None,
         default_model="deepseek-flash", models=["deepseek-flash", "deepseek-v4-pro"],
         timeout=180, roles=list(ROLES), args=[], args_template=[]),
]
DEFAULT_BINDINGS = {
    "prep": {"agent": "dsh", "model": "deepseek-flash"},
    "narration": {"agent": "agy", "model": "gemini-4-carbon-medium"},
    "state": {"agent": "codex", "model": "gpt-6.2-sol"},
    "map": {"agent": "codex", "model": "gpt-6.1-terra"},
    "image": {"agent": "codex", "model": "gpt-6.2-sol"},
}


def _read(path):
    if not path.exists():
        return {}
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise ValueError("配置文件必须包含一个配置对象。")
    return raw


def _legacy(raw):
    agents = deepcopy(BUILTINS)
    bindings = deepcopy(DEFAULT_BINDINGS)
    legacy_runners = "runners" in raw and "model_roles" not in raw and "agents" not in raw
    for agent in agents:
        key = agent["id"]
        config = raw.get("runners", {}).get(key, {})
        model = os.getenv(f"TRPG_{key.upper()}_MODEL") or config.get("model")
        if model:
            agent["default_model"] = model
            if model not in agent["models"]:
                agent["models"].append(model)
            for binding in bindings.values():
                if binding["agent"] == key:
                    binding["model"] = model
        agent["executable"] = (os.getenv(f"TRPG_{key.upper()}_EXECUTABLE")
                               or config.get("executable") or agent["executable"])
        for field in ("args", "timeout", "args_template"):
            if field in config:
                agent[field] = config[field]
    if legacy_runners:
        bindings["map"] = dict(bindings["state"])
        bindings["prep"]["model"] = "deepseek-flash"
    return {"agents": agents, "model_roles": bindings}


def _string(value, label, *, required=False, length=4096):
    if (not isinstance(value, str) or "\x00" in value or len(value) > length
            or (required and not value.strip())):
        raise ValueError(f"{label} 必须是有效文本。")
    return value


def _strings(value, label, *, limit=100):
    if not isinstance(value, list) or (limit is not None and len(value) > limit):
        raise ValueError(f"{label} 必须是文本数组。")
    return [_string(item, label) for item in value]


def validate_settings(payload):
    if not isinstance(payload, dict):
        raise ValueError("模型设置必须是对象。")
    if "runners" in payload and not ({"model_roles", "agents"} & payload.keys()):
        payload = _legacy(payload)
    agents, bindings = payload.get("agents"), payload.get("model_roles")
    if not isinstance(agents, list) or not agents:
        raise ValueError("需要配置 CLI Agent。")
    bound_roles = set(bindings) if isinstance(bindings, dict) else set()
    legacy_roles = bound_roles in (LEGACY_ROLES, LEGACY_ROLES | {"state"},
                                   LEGACY_ROLES | {"state", "combat", "map"})
    if not legacy_roles and bound_roles != set(ROLES):
        raise ValueError("需要为情报填表、主持与叙事、状态归档、地图校准和图片生成设置 Agent。")
    clean = {}
    for agent in agents:
        if not isinstance(agent, dict):
            raise ValueError("每个 CLI Agent 必须是对象。")
        id_ = _string(agent.get("id"), "Agent ID", required=True)
        if not IDENTIFIER.fullmatch(id_) or id_ in clean:
            raise ValueError("Agent ID 必须唯一，以英文小写字母开头，只包含小写字母、数字、下划线或连字符。")
        protocol = agent.get("protocol")
        if protocol not in PROTOCOLS:
            raise ValueError(f"{id_} 的 CLI 协议无效。")
        executable = agent.get("executable") or None
        if executable is not None:
            _string(executable, f"{id_} 的可执行文件", required=True)
        if protocol == "generic_cli" and executable is None:
            raise ValueError(f"{id_} 需要配置可执行文件。")
        timeout = agent.get("timeout", 180)
        if type(timeout) is not int or not 1 <= timeout <= 3600:
            raise ValueError(f"{id_} 的超时须为 1 至 3600 秒。")
        roles = _strings(agent.get("roles"), f"{id_} 的支持角色")
        if legacy_roles:
            text_capable = bool(set(roles) & {"decision", "state", "narration"})
            combat_only = "combat" in roles and not text_capable
            roles = [role for role in roles if role not in {"decision", "combat"}]
            if combat_only and not roles:
                roles.append("narration")
            if text_capable:
                roles.extend(role for role in ("prep", "state", "map") if role not in bound_roles and role not in roles)
        if not roles or any(role not in ROLES for role in roles):
            raise ValueError(f"{id_} 的支持角色无效。")
        template = _strings(agent.get("args_template", []), f"{id_} 的参数模板")
        tokens = {token for item in template for token in TOKEN.findall(item)}
        if tokens - PLACEHOLDERS:
            raise ValueError(f"{id_} 的参数模板包含未知占位符。")
        if "image" in roles and protocol != "codex" and "output_path" not in tokens:
            if protocol == "generic_cli" or template:
                raise ValueError(f"{id_} 的图像参数模板需要 {{output_path}}。")
        clean[id_] = dict(id=id_, name=_string(agent.get("name"), "显示名", required=True, length=120),
                          protocol=protocol, executable=executable, timeout=timeout,
                          default_model=_string(agent.get("default_model", ""), "默认模型", length=200),
                          models=list(dict.fromkeys(_strings(agent.get("models", []), "模型候选", limit=None))),
                          roles=list(dict.fromkeys(roles)), args_template=template,
                          args=_strings(agent.get("args", []), f"{id_} 的额外参数"))
    if legacy_roles:
        bindings = dict(bindings)
        codex = clean.get("codex")
        if "state" not in bindings:
            decision = bindings["decision"]
            if codex and "state" in codex["roles"]:
                bindings["state"] = {"agent": "codex", "model": codex["default_model"]}
            elif isinstance(decision, dict) and "state" in clean.get(decision.get("agent"), {}).get("roles", []):
                bindings["state"] = decision
            else:
                bindings["state"] = bindings["narration"]
        bindings.setdefault("map", bindings["state"])
        dsh = clean.get("dsh")
        if dsh and "prep" in dsh["roles"]:
            model = "deepseek-flash" if "deepseek-flash" in dsh["models"] else dsh["default_model"]
            bindings["prep"] = {"agent": "dsh", "model": model}
        elif codex and "prep" in codex["roles"]:
            bindings["prep"] = {"agent": "codex", "model": codex["default_model"]}
        else:
            bindings["prep"] = bindings["state"]
    for builtin in BUILTINS:
        id_ = builtin["id"]
        if legacy_roles and id_ not in clean:
            # Keep the migrated settings editable, preserving the binding chosen above.
            clean[id_] = deepcopy(builtin)
        if id_ not in clean or clean[id_]["protocol"] != builtin["protocol"]:
            raise ValueError(f"预设 {builtin['name']} 必须保留原 Agent ID 和协议。")
    model_roles = {}
    for role in ROLES:
        binding = bindings[role]
        if not isinstance(binding, dict) or not isinstance(binding.get("agent"), str):
            raise ValueError(f"{role} 的绑定无效。")
        agent = clean.get(binding["agent"])
        if not agent or role not in agent["roles"]:
            raise ValueError(f"{role} 需要绑定支持该角色的 Agent。")
        model = _string(binding.get("model", ""), f"{role} 的模型", length=200)
        model_roles[role] = {"agent": agent["id"], "model": model}
    return {"model_roles": model_roles, "agents": list(clean.values())}


def _with_probes(settings, images):
    from .runners import RunnerError, _executable

    probes = {}
    for agent in settings["agents"]:
        try:
            path = _executable(agent["protocol"], agent["executable"])
            if not os.path.isfile(path):
                _executable.cache_clear()
                path = _executable(agent["protocol"], agent["executable"])
        except (RunnerError, OSError):
            path = None
        probes[agent["id"]] = {"available": path is not None, "path": path}
    return {**settings, "probes": probes, "images": images}


def load_settings(path=ROOT / "config.yaml"):
    raw = _read(Path(path))
    payload = _legacy(raw)
    if "agents" in raw:
        payload.update(agents=raw["agents"], model_roles=raw.get("model_roles"))
    elif "model_roles" in raw:
        payload["model_roles"] = raw["model_roles"]
    return _with_probes(validate_settings(payload), raw.get("images", {}))


def save_settings(path, payload):
    path = Path(path)
    settings = validate_settings(payload)
    raw = _read(path)
    raw.update(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                prefix=f".{path.name}-", delete=False) as file:
            temp = Path(file.name)
            yaml.safe_dump(raw, file, allow_unicode=True, sort_keys=False)
        temp.replace(path)
    finally:
        if temp:
            temp.unlink(missing_ok=True)
    return _with_probes(settings, raw.get("images", {}))


def role_config(settings, role):
    binding = settings["model_roles"][role]
    agent = next(agent for agent in settings["agents"] if agent["id"] == binding["agent"])
    return {**agent, "model": binding["model"] or agent["default_model"]}
