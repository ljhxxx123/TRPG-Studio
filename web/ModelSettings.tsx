import React, {useCallback, useEffect, useRef, useState} from "react";
import {Plus, RefreshCw, Trash2, X} from "lucide-react";
import "./model-settings.css";

const roles = {
  prep: "情报填表模型",
  narration: "主持与叙事模型",
  state: "状态归档模型",
  map: "地图校准模型",
  image: "生图模型",
} as const;
type Role = keyof typeof roles;
const roleHints: Record<Role, string> = {
  prep: "前置筛选在场角色、线索、世界书要点与前情提要，压缩输入上下文",
  narration: "合并日常决策、战斗裁决与剧本叙事 · 实时掷骰与流式演出",
  state: "尾部状态补丁编译校验 · 后台档案同步 · 场外问答",
  map: "俯视地图视觉识别 · 地点与人物坐标打点",
  image: "场景背景 · 人物头像 · 地图底图绘制",
};
const protocols = {codex: "Codex", agy: "Antigravity", dsh: "DSH", generic_cli: "通用 CLI"} as const;
type Protocol = keyof typeof protocols;
type Agent = {
  id: string; name: string; protocol: Protocol; executable: string | null;
  default_model: string; models: string[]; timeout: number; roles: Role[];
  args: string[]; args_template: string[];
};
type Settings = {
  agents: Agent[];
  model_roles: Record<Role, {agent: string; model: string}>;
  probes: Record<string, {available: boolean; path: string | null}>;
};
const roleKeys = Object.keys(roles) as Role[];
const protocolKeys = Object.keys(protocols) as Protocol[];
const presets = new Set(["codex", "agy", "dsh"]);
const lines = (text: string) => text === "" ? [] : text.split("\n");

type ModelOption = {id: string; label?: string};
type DiscoveryParams = Pick<Agent, "protocol" | "executable"> & {refresh?: boolean};
type DiscoveryResponse = {
  protocol: Protocol; available: boolean; path: string | null; supported: boolean;
  models: string[]; model_options: ModelOption[]; default_model: string; error: string | null;
};
type DiscoveryState = Partial<DiscoveryResponse> & {status: "idle" | "loading" | "ready" | "error"};
const discoveryKey = (agent: DiscoveryParams) => `${agent.protocol}::${(agent.executable ?? "").trim()}`;

function modelOptions(agent?: Agent, discovery?: DiscoveryState) {
  const options = new Map((discovery?.model_options ?? []).map(option => [option.id, option]));
  for (const value of agent?.models ?? []) {
    const id = value.trim();
    if (id && !options.has(id)) options.set(id, {id});
  }
  return [...options.values()];
}

function renderOptions(options: ModelOption[], current: string, empty?: string) {
  return <>
    {empty && <option value="">{empty}</option>}
    {current && !options.some(option => option.id === current) &&
      <option value={current}>{current}（当前配置）</option>}
    {options.map(({id, label}) =>
      <option key={id} value={id}>{label && label !== id ? `${id} (${label})` : id}</option>)}
  </>;
}

function DiscoveryBadge({state, probe}: {state?: DiscoveryState; probe?: Settings["probes"][string]}) {
  const available = state?.available ?? probe?.available;
  const count = state?.models?.length ?? 0;
  const loading = state?.status === "loading";
  const text = loading ? "正在获取模型…" : state?.status === "ready" && count ? `已获取 ${count} 个模型`
    : available ? "已检测" : available === false ? "未找到" : "待检测";
  return <small className={loading ? "model-settings-loading" : available ? "model-settings-available" : "model-settings-muted"}
    title={state?.path ?? probe?.path ?? undefined} role="status">{text}</small>;
}

async function discoverModelsRequest(params: DiscoveryParams, signal?: AbortSignal): Promise<DiscoveryResponse> {
  const response = await fetch("/api/settings/models/discover", {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(params), signal,
  });
  if (response.ok) return response.json();
  const error = await response.json().catch(() => ({}));
  throw new Error(typeof error.detail === "string" ? error.detail : `获取模型失败（${response.status}）`);
}

async function modelSettingsRequest(options?: RequestInit): Promise<Settings> {
  const response = await fetch("/api/settings/models", options);
  if (response.ok) return response.json();
  const error = await response.json().catch(() => ({}));
  throw new Error(typeof error.detail === "string" ? error.detail : `请求失败（${response.status}）`);
}

export default function ModelSettings({onClose}: {onClose: () => void}) {
  const [data, setData] = useState<Settings>();
  const [storedAgents, setStoredAgents] = useState<Agent[]>([]);
  const [expanded, setExpanded] = useState<number | null>(null);
  const [saving, setSaving] = useState(false);
  const [feedback, setFeedback] = useState<{error: boolean; message: string}>();
  const [discoveries, setDiscoveries] = useState<Record<string, DiscoveryState>>({});
  const [customRoleModel, setCustomRoleModel] = useState<Partial<Record<Role, boolean>>>({});
  const inflightRef = useRef(new Map<string, Promise<DiscoveryResponse>>());
  const pendingRoles = useRef<Partial<Record<Role, {agent: string; key: string}>>>({});
  const panel = useRef<AbortController | null>(null);

  const discover = useCallback((agent: Agent, refresh = false) => {
    const key = discoveryKey(agent);
    const inflight = inflightRef.current;
    const pending = inflight.get(key);
    if (!refresh && pending) return pending;
    const request = discoverModelsRequest({protocol: agent.protocol, executable: agent.executable?.trim() || null,
      refresh}, panel.current?.signal);
    inflight.set(key, request);
    setDiscoveries(prev => ({...prev, [key]: {...prev[key], status: "loading", error: null}}));
    request.then(result => {
      if (inflight.get(key) !== request) return;
      setDiscoveries(prev => ({...prev, [key]: {...result, status: result.error ? "error" : "ready"}}));
      if (result.error || !result.models.length) return;
      const switches = {...pendingRoles.current};
      for (const role of roleKeys) {
        if (switches[role]?.key === key) delete pendingRoles.current[role];
      }
      setData(current => {
        if (!current) return current;
        const recommended = result.default_model || result.models[0];
        const agents = current.agents.map(a => {
          if (discoveryKey(a) !== key) return a;
          const sync = refresh && a.id === agent.id;
          const models = sync ? result.models : [...new Set([...result.models, ...a.models])];
          const replaceDefault = !a.default_model || (sync && !models.includes(a.default_model));
          return {...a, models, default_model: replaceDefault ? recommended : a.default_model};
        });
        const model_roles = {...current.model_roles};
        for (const role of roleKeys) {
          const selected = model_roles[role];
          const intent = switches[role];
          if (intent?.key === key && intent.agent === selected.agent &&
              agents.some(a => a.id === selected.agent && discoveryKey(a) === key) &&
              !result.models.includes(selected.model)) {
            model_roles[role] = {...selected, model: recommended};
          }
        }
        return {...current, agents, model_roles};
      });
    }).catch(error => {
      if (inflight.get(key) === request) setDiscoveries(prev => ({
        ...prev, [key]: {...prev[key], status: "error", error: error instanceof Error ? error.message : "获取模型失败。"},
      }));
    }).finally(() => {
      if (inflight.get(key) === request) inflight.delete(key);
    });
    return request;
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    panel.current = controller;
    modelSettingsRequest({signal: controller.signal})
      .then(result => {
        if (controller.signal.aborted) return;
        setData(result);
        setStoredAgents(result.agents);
        for (const agent of result.agents) if (agent.protocol !== "generic_cli") void discover(agent);
      })
      .catch(error => {
        if (!controller.signal.aborted) setFeedback({error: true, message: error.message});
      });
    return () => {
      inflightRef.current.clear();
      controller.abort();
    };
  }, [discover]);

  useEffect(() => {
    function closeOnEscape(event: KeyboardEvent) {
      if (event.key === "Escape" && !saving) onClose();
    }
    document.addEventListener("keydown", closeOnEscape);
    return () => document.removeEventListener("keydown", closeOnEscape);
  }, [onClose, saving]);

  function updateAgent(index: number, patch: Partial<Agent>) {
    setData(current => {
      if (!current) return current;
      const previous = current.agents[index];
      const agents = current.agents.map((agent, i) => i === index ? {...agent, ...patch} : agent);
      const model_roles = {...current.model_roles};
      if (patch.id !== undefined) {
        for (const role of roleKeys) if (model_roles[role].agent === previous.id) {
          model_roles[role] = {...model_roles[role], agent: patch.id};
        }
      }
      return {...current, agents, model_roles};
    });
    setFeedback(undefined);
  }

  function bind(role: Role, patch: Partial<Settings["model_roles"][Role]>) {
    delete pendingRoles.current[role];
    setData(current => current && ({
      ...current, model_roles: {...current.model_roles, [role]: {...current.model_roles[role], ...patch}},
    }));
    setFeedback(undefined);
  }

  function switchAgent(role: Role, id: string) {
    const agent = data?.agents.find(item => item.id === id);
    const state = agent && discoveries[discoveryKey(agent)];
    const ready = state?.status === "ready" && state.models?.length;
    const model = ready && agent && !state.models?.includes(agent.default_model)
      ? state.default_model || state.models?.[0] : agent?.default_model || agent?.models[0];
    bind(role, {agent: id, model: model || ""});
    setCustomRoleModel(prev => ({...prev, [role]: false}));
    if (agent) {
      pendingRoles.current[role] = {agent: id, key: discoveryKey(agent)};
      void discover(agent);
    }
  }

  function addAgent() {
    if (!data) return;
    let index = data.agents.length + 1;
    while (data.agents.some(agent => agent.id === `cli-${index}`)) index += 1;
    setData({...data, agents: [...data.agents, {
      id: `cli-${index}`, name: "自定义 CLI", protocol: "generic_cli", executable: "",
      default_model: "", models: [], timeout: 180, roles: roleKeys.filter(role => role !== "image"),
      args: [], args_template: [],
    }]});
    setExpanded(data.agents.length);
    setFeedback(undefined);
  }

  function deleteAgent(index: number) {
    if (!data) return;
    const id = data.agents[index].id;
    if (presets.has(id) || roleKeys.some(role => data.model_roles[role].agent === id)) return;
    setData({...data, agents: data.agents.filter((_, i) => i !== index)});
    setExpanded(null);
    setFeedback(undefined);
  }

  function probeFor(agent: Agent | undefined) {
    if (!agent) return undefined;
    const saved = storedAgents.find(item => item.id === agent.id);
    return saved?.executable === agent.executable && saved?.protocol === agent.protocol
      ? data?.probes?.[agent.id] : undefined;
  }

  async function save(event: React.FormEvent) {
    event.preventDefault();
    if (!data || saving) return;
    setSaving(true);
    setFeedback(undefined);
    try {
      const agents = data.agents.map(agent => ({
        ...agent, models: agent.models.map(model => model.trim()).filter(Boolean),
      }));
      const result = await modelSettingsRequest({
        method: "PUT", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({agents, model_roles: data.model_roles}),
      });
      setData(current => current && current !== data ? {...current, probes: result.probes} : result);
      setStoredAgents(result.agents);
      setFeedback({error: false, message: "模型设置已保存。"});
    } catch (error) {
      setFeedback({error: true, message: error instanceof Error ? error.message : "保存失败。"});
    } finally {
      setSaving(false);
    }
  }

  return <div className="model-settings-overlay" onClick={event => {
    if (event.currentTarget === event.target && !saving) onClose();
  }}>
    <form className="model-settings" role="dialog" aria-modal="true" aria-labelledby="model-settings-heading"
      onSubmit={save}>
      <header>
        <h2 id="model-settings-heading">模型设置</h2>
        <button type="button" className="model-settings-icon" onClick={onClose} disabled={saving}
          aria-label="关闭模型设置"><X size={20}/></button>
      </header>
      <div className="model-settings-body">
        {!data && !feedback && <p role="status">正在读取模型设置…</p>}
        {data && <fieldset disabled={saving}>
          <section>
            <h3>模型分工</h3>
            <div className="model-settings-roles">
              {roleKeys.map(role => {
                const selected = data.model_roles[role];
                const agent = data.agents.find(item => item.id === selected.agent && item.roles.includes(role));
                const probe = probeFor(agent);
                const state = agent && discoveries[discoveryKey(agent)];
                const options = modelOptions(agent, state);
                const custom = customRoleModel[role];
                const needsImageTemplate = role === "image" && agent && agent.protocol !== "codex" &&
                  !agent.args_template.some(arg => arg.includes("{output_path}"));
                return <div className="model-settings-role" key={role}>
                  <div className="model-settings-role-title">
                    <strong>{roles[role]}</strong>
                    {agent && <DiscoveryBadge state={state} probe={probe}/>}
                  </div>
                  <p className="model-settings-muted model-settings-wide">{roleHints[role]}</p>
                  <label>Agent<select value={agent?.id ?? ""} required onChange={event => switchAgent(role, event.target.value)}>
                    <option value="">选择 Agent</option>
                    {data.agents.filter(item => item.roles.includes(role)).map((item, index) =>
                      <option key={index} value={item.id}>{item.name || item.id}</option>)}
                  </select></label>
                  <div className="model-settings-model-field">
                    <div className="model-settings-field-title">
                      <label htmlFor={`model-${role}`}>模型</label>
                      {agent && agent.protocol !== "generic_cli" && <button type="button" disabled={state?.status === "loading"}
                        onClick={() => void discover(agent, true)}><RefreshCw size={12}/>
                        {state?.status === "loading" ? "获取中…" : "刷新"}</button>}
                      {options.length > 0 && <button type="button" onClick={() => {
                        delete pendingRoles.current[role];
                        setCustomRoleModel(prev => ({...prev, [role]: !custom}));
                      }}>{custom ? "列表选择" : "自定义"}</button>}
                    </div>
                    {options.length > 0 && !custom ?
                      <select id={`model-${role}`} value={selected.model} onChange={event => bind(role, {model: event.target.value})}>
                        {renderOptions(options, selected.model, selected.model ? undefined :
                          agent?.default_model ? `默认（${agent.default_model}）` : "使用 CLI 默认模型")}
                      </select> :
                      <input id={`model-${role}`} placeholder={agent?.default_model || "使用 CLI 默认模型"}
                        value={selected.model} onChange={event => {
                          setCustomRoleModel(prev => ({...prev, [role]: true}));
                          bind(role, {model: event.target.value});
                        }}/>}
                  </div>
                  {state?.status === "error" && state.error && state.available !== false &&
                    <p className="model-settings-error model-settings-wide" role="status">{state.error}</p>}
                  {needsImageTemplate && <p className="model-settings-muted model-settings-wide">
                    使用此 Agent 生图需要配置包含 <code>{"{output_path}"}</code> 的参数模板。
                  </p>}
                </div>;
              })}
            </div>
          </section>
          <section>
            <div className="model-settings-section">
              <h3>本机 CLI Agent</h3>
              <button type="button" onClick={addAgent}><Plus size={16}/> 添加 Agent</button>
            </div>
            {data.agents.map((agent, index) => {
              const probe = probeFor(agent);
              const state = discoveries[discoveryKey(agent)];
              const options = modelOptions(agent, state);
              const path = state?.available === false ? null : state?.path ?? probe?.path;
              const preset = presets.has(agent.id) && data.agents.findIndex(item => item.id === agent.id) === index;
              const bound = roleKeys.some(role => data.model_roles[role].agent === agent.id);
              return <article className="model-settings-agent" key={index}>
                <button type="button" className="model-settings-agent-summary" aria-expanded={expanded === index}
                  onClick={() => {
                    setExpanded(expanded === index ? null : index);
                    if (expanded !== index && agent.protocol !== "generic_cli") void discover(agent);
                  }}>
                  <strong>{agent.name || agent.id || "CLI Agent"}</strong>
                  <span>{protocols[agent.protocol]}</span>
                  <DiscoveryBadge state={state} probe={probe}/>
                </button>
                {expanded === index && <div className="model-settings-agent-editor">
                  {path && <p className="model-settings-path">{path}</p>}
                  <div className="model-settings-fields">
                    <label>显示名称<input value={agent.name} required
                      onChange={event => updateAgent(index, {name: event.target.value})}/></label>
                    <label>Agent ID<input value={agent.id} required readOnly={preset} pattern="[a-z][a-z0-9_\-]{0,47}"
                      onChange={event => updateAgent(index, {id: event.target.value})}/></label>
                    <label>CLI 协议<select value={agent.protocol} disabled={preset}
                      onChange={event => {
                        const protocol = event.target.value as Protocol;
                        updateAgent(index, {protocol});
                        if (protocol !== "generic_cli") void discover({...agent, protocol});
                      }}>
                      {protocolKeys.map(key => <option key={key} value={key}>{protocols[key]}</option>)}
                    </select></label>
                    <label>超时（秒）<input type="number" min={1} max={3600} required value={agent.timeout || ""}
                      onChange={event => updateAgent(index, {timeout: Number(event.target.value)})}/></label>
                    <label className="model-settings-wide">可执行文件<input value={agent.executable ?? ""}
                      placeholder={agent.protocol === "generic_cli" ? "可执行文件路径或 PATH 命令名" : "留空以自动探测"}
                      required={agent.protocol === "generic_cli"}
                      onFocus={event => {event.currentTarget.dataset.original = event.currentTarget.value;}}
                      onBlur={event => {
                        if (event.currentTarget.dataset.original !== event.currentTarget.value) void discover(agent);
                      }}
                      onChange={event => updateAgent(index, {executable: event.target.value || null})}/></label>
                    {agent.protocol !== "generic_cli" && <div className="model-settings-discover model-settings-wide">
                      <button type="button" disabled={state?.status === "loading"} onClick={() => void discover(agent, true)}>
                        <RefreshCw size={14}/>{state?.status === "loading" ? "正在获取模型…" : "重新获取可用模型"}
                      </button>
                      {state?.error && <p className="model-settings-error" role="status">{state.error}</p>}
                    </div>}
                    <label>默认模型{options.length > 0 ?
                      <select value={agent.default_model} onChange={event => updateAgent(index, {default_model: event.target.value})}>
                        {renderOptions(options, agent.default_model, "使用 CLI 默认模型")}
                      </select> : <input value={agent.default_model}
                        onChange={event => updateAgent(index, {default_model: event.target.value})}/>}</label>
                    <label>候选模型（每行一个）<textarea value={agent.models.join("\n")} rows={2}
                      onChange={event => updateAgent(index, {models: lines(event.target.value)})}/></label>
                    <div className="model-settings-wide model-settings-checks" role="group" aria-label="支持角色">
                      <span>支持角色</span>
                      {roleKeys.map(role => <label key={role}>
                        <input type="checkbox" checked={agent.roles.includes(role)} onChange={event => {
                          updateAgent(index, {roles: event.target.checked ? [...agent.roles, role] :
                            agent.roles.filter(item => item !== role)});
                        }}/>{roles[role]}
                      </label>)}
                    </div>
                    <label>额外参数（每行一项）<textarea value={agent.args.join("\n")} rows={3}
                      onChange={event => updateAgent(index, {args: lines(event.target.value)})}/></label>
                    <label>参数模板（每行一项）<textarea value={agent.args_template.join("\n")} rows={3}
                      onChange={event => updateAgent(index, {args_template: lines(event.target.value)})}/></label>
                    <p className="model-settings-muted model-settings-wide">
                      通用 CLI 模板可用 <code>{"{model}"}</code>、<code>{"{schema_path}"}</code>、
                      <code>{"{output_path}"}</code>、<code>{"{prompt_file}"}</code> 和 <code>{"{image_path}"}</code>。
                    </p>
                  </div>
                  {!preset && <button type="button" className="model-settings-delete" disabled={bound}
                    title={bound ? "解除模型分工中的角色绑定后可删除" : undefined} onClick={() => deleteAgent(index)}>
                    <Trash2 size={15}/> 删除 Agent
                  </button>}
                </div>}
              </article>;
            })}
          </section>
        </fieldset>}
      </div>
      <footer>
        <span className={feedback?.error ? "model-settings-error" : "model-settings-available"}
          role={feedback?.error ? "alert" : "status"}>{feedback?.message}</span>
        <button type="button" onClick={onClose} disabled={saving}>关闭</button>
        <button type="submit" className="model-settings-primary" disabled={!data || saving}>
          {saving ? "正在保存…" : "保存设置"}
        </button>
      </footer>
    </form>
  </div>;
}
