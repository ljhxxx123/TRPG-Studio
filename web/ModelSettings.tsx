import React, {useEffect, useState} from "react";
import {Plus, Trash2, X} from "lucide-react";
import "./model-settings.css";

const roles = {decision: "决策模型", narration: "叙事模型", image: "生图模型"} as const;
type Role = keyof typeof roles;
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

  useEffect(() => {
    const controller = new AbortController();
    modelSettingsRequest({signal: controller.signal})
      .then(result => {
        setData(result);
        setStoredAgents(result.agents);
      })
      .catch(error => {
        if (!controller.signal.aborted) setFeedback({error: true, message: error.message});
      });
    return () => controller.abort();
  }, []);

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
    setData(current => current && ({
      ...current, model_roles: {...current.model_roles, [role]: {...current.model_roles[role], ...patch}},
    }));
    setFeedback(undefined);
  }

  function addAgent() {
    if (!data) return;
    let index = data.agents.length + 1;
    while (data.agents.some(agent => agent.id === `cli-${index}`)) index += 1;
    setData({...data, agents: [...data.agents, {
      id: `cli-${index}`, name: "自定义 CLI", protocol: "generic_cli", executable: "",
      default_model: "", models: [], timeout: 180, roles: ["decision", "narration"],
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
      setData(result);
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
                const needsImageTemplate = role === "image" && agent && agent.protocol !== "codex" &&
                  !agent.args_template.some(arg => arg.includes("{output_path}"));
                return <div className="model-settings-role" key={role}>
                  <div className="model-settings-role-title">
                    <strong>{roles[role]}</strong>
                    {agent && <small className={probe?.available ? "model-settings-available" : "model-settings-muted"}>
                      {probe ? (probe.available ? "已检测" : "未找到") : "保存后检测"}
                    </small>}
                  </div>
                  <label>Agent<select value={agent?.id ?? ""} required onChange={event => {
                    const id = event.target.value;
                    bind(role, {agent: id, model: data.agents.find(item => item.id === id)?.default_model ?? ""});
                  }}>
                    <option value="">选择 Agent</option>
                    {data.agents.filter(item => item.roles.includes(role)).map((item, index) =>
                      <option key={index} value={item.id}>{item.name || item.id}</option>)}
                  </select></label>
                  <label>模型<input list={`model-options-${role}`} placeholder={agent?.default_model || "使用 CLI 默认模型"}
                    value={selected.model} onChange={event => bind(role, {model: event.target.value})}/>
                    <datalist id={`model-options-${role}`}>
                      {agent?.models.filter(Boolean).map((model, index) => <option key={index} value={model}/>)}
                    </datalist>
                  </label>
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
              const preset = presets.has(agent.id) && data.agents.findIndex(item => item.id === agent.id) === index;
              const bound = roleKeys.some(role => data.model_roles[role].agent === agent.id);
              return <article className="model-settings-agent" key={index}>
                <button type="button" className="model-settings-agent-summary" aria-expanded={expanded === index}
                  onClick={() => setExpanded(expanded === index ? null : index)}>
                  <strong>{agent.name || agent.id || "CLI Agent"}</strong>
                  <span>{protocols[agent.protocol]}</span>
                  <span className={probe?.available ? "model-settings-available" : "model-settings-muted"}
                    title={probe?.path ?? ""}>
                    {probe ? (probe.available ? "已检测" : "未找到") : "保存后检测"}
                  </span>
                </button>
                {expanded === index && <div className="model-settings-agent-editor">
                  {probe?.path && <p className="model-settings-path">{probe.path}</p>}
                  <div className="model-settings-fields">
                    <label>显示名称<input value={agent.name} required
                      onChange={event => updateAgent(index, {name: event.target.value})}/></label>
                    <label>Agent ID<input value={agent.id} required readOnly={preset} pattern="[a-z][a-z0-9_\-]{0,47}"
                      onChange={event => updateAgent(index, {id: event.target.value})}/></label>
                    <label>CLI 协议<select value={agent.protocol} disabled={preset}
                      onChange={event => updateAgent(index, {protocol: event.target.value as Protocol})}>
                      {protocolKeys.map(key => <option key={key} value={key}>{protocols[key]}</option>)}
                    </select></label>
                    <label>超时（秒）<input type="number" min={1} max={3600} required value={agent.timeout || ""}
                      onChange={event => updateAgent(index, {timeout: Number(event.target.value)})}/></label>
                    <label className="model-settings-wide">可执行文件<input value={agent.executable ?? ""}
                      placeholder={agent.protocol === "generic_cli" ? "可执行文件路径或 PATH 命令名" : "留空以自动探测"}
                      required={agent.protocol === "generic_cli"}
                      onChange={event => updateAgent(index, {executable: event.target.value || null})}/></label>
                    <label>默认模型<input value={agent.default_model}
                      onChange={event => updateAgent(index, {default_model: event.target.value})}/></label>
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
