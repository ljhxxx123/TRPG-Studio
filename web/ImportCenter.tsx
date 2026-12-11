import {useEffect, useState} from "react";
import {BookOpen, Check, FileInput, LibraryBig, ScrollText, Users, X} from "lucide-react";
import "./library.css";

type Kind = "campaigns" | "rulesets" | "characters";
type Entry = {id: string; name: string; description?: string; system?: string; role?: string; class_id?: string; level?: number;
  spell_count?: number; feat_count?: number};
type Campaign = {id: string; name: string; ruleset_id: string};
type Catalog = Record<Kind, Entry[]>;
type Fields = Record<string, string>;
const sections = {
  campaigns: {label: "模组与战役", noun: "战役", icon: ScrollText, action: "切换战役"},
  rulesets: {label: "规则集", noun: "规则集", icon: BookOpen, action: "应用规则"},
  characters: {label: "角色卡", noun: "角色卡", icon: Users, action: "加入队伍"},
};
const labels: Record<string, string> = {
  id: "资料 ID", name: "名称", system: "规则系统", description: "简介", rules_contract: "裁决约束",
  narration_guidance: "叙事指引", reference_text: "规则参考正文", location: "开场地点", time: "时间", weather: "天气",
  opening: "开场描述", class_id: "职业", level: "等级", hp: "当前 HP", max_hp: "最大 HP", ac: "护甲等级", speed: "速度",
  quests: "初始任务（每行一条）", npcRows: "初始 NPC（每行填写 姓名 | 职责）",
  clueRows: "初始线索（每行填写 标题 | 正文）", worldRows: "世界书条目（每行填写 标题 | 正文）",
  style: "默认叙事预设", background: "角色背景", skills: "熟练技能（用顿号分隔）",
  spells: "法术书（每行填写 法术名 | 环阶）",
  featRows: "已拥有的专长（每行填写 名称 | 效果，效果可省略）",
};
const examples: Record<Kind, object> = {
  campaigns: {id: "mist-harbor", name: "雾港来信", description: "一封未署名的信将队伍引向灯塔。", ruleset_id: "dnd5e_2014",
    progression_mode: "milestone", scene: {location: "外港 · 灯塔", time: "秋季第 1 日 · 17:30", weather: "海雾", description: "码头的铃响了两声。"},
    party: [], npcs: [{id: "keeper", name: "守灯人", role: "守夜人"}], quests: ["找到信的主人"],
    world: [{title: "旧灯塔", text: "落潮时才能步行抵达。"}], presets: {harbor: "以人物对话呈现雾港的秘密。"}},
  rulesets: {id: "harbor-rules", name: "雾港房规", system: "D&D 5e（2024）", description: "雾港调查团使用的房规。",
    rules_contract: "只有失败会带来后果时才要求检定。", narration_guidance: "通过可观察的细节呈现线索。",
    progression_mode: "milestone", reference_text: "相同线索经两个独立来源印证后，队伍可获得新的调查方向。",
    feats: [{name: "观潮者", aliases: ["Tidewatcher"], summary: "感知 +1，能判断本港下一次潮汐的方向。", prerequisite: "曾在海港生活", ability_options: ["WIS"]}],
    spells: [{name: "辨潮术", aliases: ["Read the Tide"], level: 1, school: "预言", classes: ["bard", "druid", "wizard"],
      ritual: true, casting_time: "1 动作", range: "自身", summary: "预知此处下一次涨潮或落潮的时间。"}]},
  characters: {id: "lin", name: "林舟", class_id: "wizard", level: 2, hp: 12, max_hp: 12, ac: 12, speed: 30,
    attributes: {STR: 8, DEX: 14, CON: 12, INT: 16, WIS: 12, CHA: 10}, skill_proficiencies: ["奥秘", "调查"],
    spellbook: [{name: "护盾术", level: 1}], prepared_spells: ["护盾术"], feats: ["观潮者"], background: "前灯塔学徒。"},
};

async function request(path: string, body?: unknown) {
  const res = await fetch(path, body === undefined ? {cache: "no-store"} : {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body),
  });
  const data = await res.json();
  if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "提交失败，请检查资料格式。");
  return data;
}

function Editor({kind, catalog, campaign, reload}: {
  kind: Kind; catalog: Catalog; campaign: Campaign; reload: () => Promise<void>;
}) {
  const [fields, setFields] = useState<Fields>({});
  const [members, setMembers] = useState<string[]>([]);
  const [source, setSource] = useState<"form" | "file">("form");
  const [format, setFormat] = useState("json");
  const [filename, setFilename] = useState("");
  const [text, setText] = useState("");
  const [extra, setExtra] = useState("");
  const [preview, setPreview] = useState("");
  const [message, setMessage] = useState("");
  const [failed, setFailed] = useState(false);
  const [working, setWorking] = useState(false);
  const [destination, setDestination] = useState("library");
  const set = (key: string, value: string) => setFields(previous => ({...previous, [key]: value}));
  function field(key: string, multiline = false, numeric = false) {
    const props = {value: fields[key] ?? "", onChange: (event: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => set(key, event.target.value)};
    return <label key={key} className={multiline ? "full" : ""}>{labels[key] ?? key}
      {multiline ? <textarea rows={3} {...props}/> : <input type={numeric ? "number" : "text"} {...props}/>}
    </label>;
  }
  function formData() {
    const advanced = extra.trim() ? JSON.parse(extra) : {};
    if (!advanced || typeof advanced !== "object" || Array.isArray(advanced)) throw new Error("扩展字段须为 JSON 对象。");
    const result: Record<string, unknown> = {...advanced, ...Object.fromEntries(Object.entries(fields).filter(([, value]) => value.trim() !== ""))};
    const lines = (value: string) => value.split(/\r?\n/).map(line => line.trim()).filter(Boolean);
    function pairs(value: string) {
      return lines(value).map(line => {
        const separator = line.search(/[|｜]/);
        return separator < 0 ? [line, ""] : [line.slice(0,separator).trim(), line.slice(separator + 1).trim()];
      });
    }
    if (kind === "campaigns") {
      result.scene = {...advanced.scene};
      for (const key of ["location", "time", "weather", "opening"]) {
        if (fields[key]) (result.scene as Fields)[key === "opening" ? "description" : key] = fields[key];
        delete result[key];
      }
      result.character_ids = members;
      result.ruleset_id = fields.ruleset_id ?? "dnd5e_2014";
      if (fields.quests) result.quests = lines(fields.quests);
      if (fields.npcRows) result.npcs = pairs(fields.npcRows).map(([name, role]) => ({name, role}));
      if (fields.clueRows) result.clues = pairs(fields.clueRows).map(([title, text]) => ({title, text}));
      if (fields.worldRows) {
        const entries = pairs(fields.worldRows);
        result.world = entries.map(([title, text]) => ({title, text}));
        result.worldbook = {...advanced.worldbook, ...Object.fromEntries(entries)};
      }
      if (fields.style) {result.presets = {...advanced.presets, default: fields.style}; result.default_preset = "default";}
      for (const key of ["npcRows","clueRows","worldRows","style"]) delete result[key];
    }
    if (kind === "rulesets") {
      for (const [key, field, label] of [["catalogSpells", "spells", "法术"], ["catalogFeats", "feats", "专长"]]) {
        if (!fields[key]?.trim()) continue;
        const entries = JSON.parse(fields[key]);
        if (!Array.isArray(entries)) throw new Error(label + "目录须为 JSON 数组。");
        result[field] = entries;
        delete result[key];
      }
    }
    if (kind === "characters") {
      for (const key of ["level", "hp", "max_hp", "ac", "speed"]) if (fields[key]) result[key] = Number(fields[key]);
      const attributes = {...advanced.attributes};
      for (const key of ["STR","DEX","CON","INT","WIS","CHA"]) {
        if (fields[key]) attributes[key] = Number(fields[key]);
        delete result[key];
      }
      result.attributes = attributes;
      if (fields.skills) result.skill_proficiencies = fields.skills.split(/[、,，]/).map(value => value.trim()).filter(Boolean);
      if (fields.spells) result.spellbook = pairs(fields.spells).map(([name, ring]) => ({name, level: Number(ring || 1)}));
      delete result.skills;
      if (fields.spells) delete result.spells;
      if (fields.featRows?.trim()) result.feats = pairs(fields.featRows).map(([name, summary]) => summary ? {name, summary} : name);
      delete result.featRows;
    }
    return result;
  }
  function sample() {
    setSource("file"); setFormat("json"); setFilename(""); setText(JSON.stringify(examples[kind], null, 2)); setMessage("");
  }
  async function act(save: boolean) {
    setWorking(true); setMessage(""); setFailed(false);
    try {
      if (!save) {
        const payload = source === "form" ? {data: formData()} : {filename: filename || "import." + format, text};
        const parsed = await request(`/api/library/${kind}/preview`, payload);
        setPreview(JSON.stringify(parsed, null, 2));
      } else {
        const data = JSON.parse(preview);
        const join = kind === "characters" && destination === "party";
        await (join ? request("/api/campaigns/party", {character: data, campaign_id: campaign.id}) : request("/api/library/" + kind, data));
        setMessage(join ? `已将「${data.name}」加入${campaign.name}。` : `已保存「${data.name}」。`);
        setPreview(""); await reload();
      }
    } catch (error) {
      setFailed(true); setMessage(error instanceof SyntaxError ? "JSON 格式有误，请检查引号、逗号和括号。" : String(error instanceof Error ? error.message : error));
    } finally {setWorking(false);}
  }
  return <section className="import-editor">
    <h3><FileInput size={17}/>{preview ? "核对解析结果" : "导入" + sections[kind].noun}</h3>
    {preview ? <>
      <label>可在此修改任意字段，再确认导入<textarea className="json-source" rows={13} value={preview} onChange={event => setPreview(event.target.value || " ")}/></label>
      {kind === "characters" && <label>保存位置<select value={destination} onChange={event => setDestination(event.target.value)}>
        <option value="library">角色卡库（供其他战役复用）</option><option value="party">直接加入当前战役 · {campaign.name}</option>
      </select></label>}
      <div className="library-actions"><button disabled={working} onClick={() => setPreview("")}>返回编辑</button>
        <button className="primary" disabled={working} onClick={() => void act(true)}>{working ? "正在保存…" : "确认导入"}</button></div>
    </> : <>
      <div className="input-method">
        <button aria-pressed={source === "form"} onClick={() => setSource("form")}>表单创建</button>
        <button aria-pressed={source === "file"} onClick={() => setSource("file")}>文件 / 粘贴</button>
        <button className="sample" onClick={sample}>填入示例模板</button>
      </div>
      {source === "file" ? <>
        <label>上传资料<input type="file" accept={kind === "rulesets" ? ".json,.yaml,.yml,.md,.txt" : ".json,.yaml,.yml,.md"}
          onChange={async event => {
            const file = event.target.files?.[0];
            if (!file) return;
            if (file.size > 2000000) {setFailed(true); setMessage("文件需小于 2 MB。"); return;}
            try {
              const content = await file.text(); setText(content); setFilename(file.name); setFormat(file.name.split(".").at(-1)?.toLowerCase() ?? "json"); setMessage("");
            } catch {setFailed(true); setMessage("无法读取此文件。");}
          }}/></label>
        <label>文本格式<select value={format} onChange={event => {setFilename(""); setFormat(event.target.value);}}>
          {["json","yaml","yml","md", ...(kind === "rulesets" ? ["txt"] : [])].map(ext => <option key={ext}>{ext}</option>)}
        </select></label>
        <label>文件正文或粘贴文本<textarea className="json-source" value={text} onChange={event => setText(event.target.value)} rows={9}/></label>
      </> : <div className="library-fields">
        {field("name")}{field("id")}{field("description", true)}
        {kind === "rulesets" && <>{field("system")}{field("rules_contract", true)}{field("narration_guidance", true)}{field("reference_text", true)}
          <label className="full">法术目录（可选，JSON 数组）<textarea className="json-source" rows={5}
            placeholder={'[{"name":"辨潮术","level":1,"classes":["druid"],"ritual":true}]'}
            value={fields.catalogSpells ?? ""} onChange={event => set("catalogSpells", event.target.value)}/></label>
          <label className="full">专长目录（可选，JSON 数组）<textarea className="json-source" rows={5}
            placeholder={'[{"name":"观潮者","summary":"感知 +1，能判断潮汐方向。","ability_options":["WIS"]}]'}
            value={fields.catalogFeats ?? ""} onChange={event => set("catalogFeats", event.target.value)}/></label></>}
        {kind === "campaigns" && <label>绑定规则集<select value={fields.ruleset_id ?? "dnd5e_2014"} onChange={event => set("ruleset_id", event.target.value)}>
          {catalog.rulesets.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>}
        {kind !== "characters" && <label>升级模式<select value={fields.progression_mode ?? ""} onChange={event => set("progression_mode", event.target.value)}>
          <option value="">{kind === "campaigns" ? "沿用规则集" : "默认（里程碑）"}</option><option value="milestone">里程碑</option><option value="xp">经验值</option>
        </select></label>}
        {kind === "campaigns" && <>{field("location")}{field("time")}{field("weather")}{field("opening", true)}
          <fieldset className="full"><legend>从角色卡库选择初始队伍</legend>
            {catalog.characters.length ? catalog.characters.map(item => <label className="check" key={item.id}><input type="checkbox" checked={members.includes(item.id)}
              onChange={event => setMembers(event.target.checked ? [...members, item.id] : members.filter(id => id !== item.id))}/>{item.name}</label>) : <small>角色卡库暂无角色，可在「角色卡」页签导入。</small>}
          </fieldset>
          <details className="full"><summary>NPC、任务、线索、世界书与叙事预设</summary>
            {["npcRows","quests","clueRows","worldRows","style"].map(key => field(key, true))}
          </details></>}
        {kind === "characters" && <>{field("class_id")}{["level","hp","max_hp","ac","speed"].map(key => field(key, false, true))}
          <details className="full"><summary>六维属性、技能、法术、专长与背景</summary>
            <div className="library-fields">{["STR","DEX","CON","INT","WIS","CHA"].map(key => field(key,false,true))}</div>
            {field("skills")}{field("spells",true)}{field("featRows",true)}{field("background",true)}
          </details></>}
        {kind !== "rulesets" && <details className="full"><summary>其他结构化字段</summary>
          <label>扩展字段（JSON 对象）<textarea className="json-source" value={extra} onChange={event => setExtra(event.target.value)} rows={5}
            placeholder={kind === "characters" ? '{"attributes":{"INT":16},"background":"学者"}' : '{"npcs":[],"quests":[],"world":[],"presets":{"default":"奇幻冒险"}}'}/></label>
        </details>}
      </div>}
      <button className="primary" disabled={working} onClick={() => void act(false)}>{working ? "正在解析…" : "预览并校验"}</button>
    </>}
    {message && <p role={failed ? "alert" : "status"} className={failed ? "library-error" : "library-success"}>{message}</p>}
  </section>;
}

export default function ImportCenter({campaign, party, onClose}: {campaign: Campaign; party: string[]; onClose: () => void}) {
  const [kind, setKind] = useState<Kind>("campaigns");
  const [catalog, setCatalog] = useState<Catalog>({campaigns: [], rulesets: [], characters: []});
  const [notice, setNotice] = useState("");
  const [working, setWorking] = useState(false);
  async function reload() {setCatalog(await request("/api/library"));}
  useEffect(() => {void reload().catch(error => setNotice(error.message));}, [campaign.id]);
  async function apply(item: Entry) {
    setWorking(true); setNotice("");
    const route = {campaigns: "switch", rulesets: "ruleset", characters: "party"}[kind];
    try {
      await request("/api/campaigns/" + route, {id: item.id, campaign_id: campaign.id});
      setNotice(`已${sections[kind].action} · ${item.name}`); await reload();
    } catch (error) {setNotice(error instanceof Error ? error.message : String(error));}
    finally {setWorking(false);}
  }
  return <div className="modal-scrim" onMouseDown={event => {if (event.target === event.currentTarget) onClose();}}>
    <section className="modal library-modal" role="dialog" aria-modal="true" aria-labelledby="library-title">
      <button autoFocus className="close icon-button" aria-label="关闭资料库" onClick={onClose}><X size={19}/></button>
      <h2 id="library-title"><LibraryBig size={22}/> 模组与导入</h2>
      <div className="library-tabs" role="tablist" aria-label="资料类型">{(Object.keys(sections) as Kind[]).map(id => {
        const {icon: Icon, label} = sections[id];
        return <button key={id} role="tab" aria-selected={id === kind} onClick={() => {setKind(id); setNotice("");}}><Icon size={16}/>{label}</button>;
      })}</div>
      <div className="library-columns" role="tabpanel"><section className="library-list"><h3>已有{sections[kind].noun}</h3>
        {catalog[kind].map(item => {
          const active = kind === "characters" ? party.includes(item.id) : item.id === (kind === "campaigns" ? campaign.id : campaign.ruleset_id);
          return <article key={item.id}><strong>{item.name}</strong><small>{item.system || item.role || item.class_id || item.id}</small>
            {kind === "rulesets" && <small>{item.spell_count ?? 0} 条法术 · {item.feat_count ?? 0} 项专长</small>}
            {item.description && <p>{item.description}</p>}
            {active ? <span className="active-item"><Check size={13}/>{kind === "characters" ? "已在队伍" : "当前使用"}</span>
              : <button disabled={working} onClick={() => void apply(item)}>{sections[kind].action}</button>}
          </article>;
        })}
        {!catalog[kind].length && <p className="hint">资料库中暂无{sections[kind].noun}。</p>}
        {notice && <p role="status">{notice}</p>}
      </section><Editor key={kind + campaign.id} kind={kind} catalog={catalog} campaign={campaign} reload={reload}/></div>
    </section>
  </div>;
}
