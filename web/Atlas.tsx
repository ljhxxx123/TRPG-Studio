import {useId, useState, type ReactNode} from "react";
import {Compass, Expand, MapPin, Paintbrush, PanelRightClose, Shield, Users} from "lucide-react";

export type MapKind = "world" | "local";
type Faction = "self" | "ally" | "enemy" | "neutral";
type MapSheet = {map_key: string; title: string; image_url: string | null; source: "bundled" | "generated" | "placeholder"; alignment_pending?: boolean};
type Pin = {id: string; name: string; ward: string; x: number | null; y: number | null; current: boolean; summary: string; npc_names: string[]};
type Token = {id: string; name: string; faction: Faction; x: number | null; y: number | null; label: string; hp?: number; max_hp?: number; captive: boolean};
export type AtlasView = {
  world: MapSheet & {pins: Pin[]; party_pin_id: string; party_x: number | null; party_y: number | null};
  local: MapSheet & {ward: string; tokens: Token[]; accompanying_ids: string[]};
};
const factions = {self: "自军", ally: "友军", enemy: "敌军", neutral: "中立"};
const sources = {bundled: "模组原图", generated: "AI 绘测", placeholder: "待绘制"};

function SurveyGrid({world}: {world: boolean}) {
  const id = useId();
  return <svg className="survey-grid" viewBox="0 0 600 400" preserveAspectRatio="none" aria-hidden="true">
    <defs>
      <pattern id={id} width="24" height="24" patternUnits="userSpaceOnUse">
        <path d="M24 0H0V24" fill="none" stroke="#e2cc96" strokeOpacity=".22" strokeWidth="1"/>
        <path d="M10 12h4m-2-2v4" stroke="#d6bb83" strokeOpacity=".14"/>
      </pattern>
    </defs>
    {world && <g fill="none" strokeLinejoin="round">
      <path d="M0 0H113L102 32 124 74 110 117 146 155 141 189 165 208 141 245 152 268 211 285 215 312 273 325 277 355 342 379 352 400H0Z"
        fill="#253f45" stroke="#b6a276" strokeWidth="3"/>
      <path d="m91 0-5 33 20 43-11 47 32 36-4 35 23 17-22 30 10 37 61 24 7 24 54 18 8 26 57 30M72 26l-5 31 17 30-9 34m36 111-8 25 9 27"
        stroke="#759495" opacity=".55" strokeWidth="2"/>
      <path d="m167 0 29 59 62 54-10 46 53 65 51 31 36 61 85 84M348 0l-41 68-49 45-84 41m411-99-112 33-63 68-109 68-135 20m426 49-110-31-94 54-124 26"
        stroke="#b49b6e" opacity=".36" strokeWidth="4"/>
    </g>}
    <rect width="600" height="400" fill={`url(#${id})`}/>
    <g transform="translate(33 36)" stroke="#d5c191" opacity=".75">
      <circle r="14" fill="none"/><path d="M0-24 5-4 19 0 5 4 0 22-5 4-18 0-5-4Z" fill="none"/>
      <path d="M0-24V0L-5-4Z M0 22V0L5 4Z" fill="#d5c191"/>
    </g>
  </svg>;
}

type Props = {
  map: AtlasView; kind: MapKind; selectKind: (k: MapKind) => void; expanded?: boolean;
  portrait: (id: string, name: string) => ReactNode; openActor: (actor: Token) => void;
  enlarge: () => void; close: () => void; redraw: (hint: string) => boolean; available: boolean;
  align?: () => void; leader?: {id: string; name: string};
};

export function Atlas({map, kind, selectKind, expanded, portrait, openActor, enlarge, close, redraw, available, align, leader}: Props) {
  const [selected, selectPin] = useState("");
  const [editingKey, edit] = useState("");
  const [hint, setHint] = useState("");
  const [failedImage, setFailedImage] = useState("");
  const [loadedImage, setLoadedImage] = useState("");
  const sheet = map[kind];
  const pin = map.world.pins.find(p => p.id === selected) ?? map.world.pins.find(p => p.current);
  const world = kind === "world";
  const unplaced = (world ? map.world.pins : map.local.tokens).some(marker => marker.x == null);
  const showMarkers = !sheet.image_url || sheet.image_url === loadedImage;
  const point = (x: number, y: number) => ({left: x + "%", top: y + "%"});
  const describe = (t: Token) => [t.name, factions[t.faction], t.label, t.captive && "已俘",
    t.hp != null && `HP ${t.hp}${t.max_hp == null ? "" : "/" + t.max_hp}`].filter(Boolean).join(" · ");
  return <div className="atlas">
    <div className="atlas-heading"><Compass size={22}/><h2 id={expanded ? "dialog-title" : undefined}>{sheet.title}</h2>
      {!expanded && <button className="icon-button" onClick={close} title="折叠地图" aria-label="折叠地图"><PanelRightClose size={16}/></button>}
    </div>
    <div className="atlas-tabs" aria-label="地图视图">
      {(["world", "local"] as const).map(k => <button key={k} aria-pressed={k === kind}
        onClick={() => selectKind(k)}>{k === "world" ? "战役大地图" : "当前地点"}</button>)}
    </div>
    <div className={`map-canvas ${world ? "world-canvas" : "local-canvas"}`}>
      <SurveyGrid world={world}/>
      {sheet.image_url && sheet.image_url !== failedImage && <img className="atlas-base" src={sheet.image_url}
        alt="" onLoad={() => setLoadedImage(sheet.image_url!)} onError={() => setFailedImage(sheet.image_url!)}/>}
      {showMarkers && (world ? <>
        {map.world.pins.map(p => p.x != null && p.y != null && <button key={p.id} className={`atlas-pin ${p.current ? "here" : ""}`}
          style={point(p.x, p.y)} title={p.name + " · " + p.ward} aria-label={p.name} aria-pressed={pin?.id === p.id}
          onMouseEnter={() => selectPin(p.id)} onFocus={() => selectPin(p.id)} onClick={() => selectPin(p.id)}>
          <i/><span>{p.name}</span>
        </button>)}
        {map.world.party_x != null && map.world.party_y != null && <button className="atlas-party" style={point(map.world.party_x, map.world.party_y)}
          aria-label="主角团当前位置" title="主角团当前位置" onMouseEnter={() => selectPin(map.world.party_pin_id)}
          onFocus={() => selectPin(map.world.party_pin_id)} onClick={() => selectPin(map.world.party_pin_id)}>
          {leader ? portrait(leader.id, leader.name) : <Users size={16}/>}</button>}
      </> : map.local.tokens.map(t => t.x != null && t.y != null && <button key={t.id} className={`atlas-token faction-${t.faction}`}
        style={point(t.x, t.y)} title={describe(t)} aria-label={describe(t)} onClick={() => openActor(t)}>
        {portrait(t.id, t.name)}<span className="token-name">{t.name.split("·")[0]}</span>
        {t.captive && <small className="captive">俘</small>}
      </button>))}
    </div>
    {sheet.image_url && unplaced && <p className="map-alignment" role="status">
      {sheet.alignment_pending ? "位置待校准" : "部分位置无法从底图确定"}
    </p>}
    {world && sheet.source === "generated" && !unplaced && <p className="map-alignment">地点按图上地标估算</p>}
    {world && unplaced && <select aria-label="查看已知地点" value={pin?.id ?? ""} onChange={e => selectPin(e.target.value)}>
      {map.world.pins.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}
    </select>}
    {world && pin ? <div className="atlas-detail" aria-live="polite">
      <div><MapPin size={14}/><strong>{pin.name}</strong><small>{pin.ward}</small></div>
      <p>{pin.summary}</p>{pin.npc_names.length > 0 && <p>已知人物 · {pin.npc_names.join("、")}</p>}
    </div> : <><div className="atlas-legend">{Object.entries(factions).map(([id, name]) =>
      <span key={id} className={`faction-${id}`}><i/>{name}</span>)}</div>
      <div className="atlas-roster"><div className="roster-title"><Users size={14}/>在场人物<span>{map.local.tokens.length}</span></div>
        {map.local.tokens.map(t => <button className={`roster-row faction-${t.faction}`} key={t.id}
          onClick={e => {if (!e.detail || window.getSelection()?.isCollapsed !== false) openActor(t);}}>
          <i/><span>{t.name}</span>{t.captive && <Shield size={11} aria-label="已俘"/>}<small>{t.label}</small></button>)}</div>
    </>}
    <footer className="atlas-tools"><small>{sources[sheet.source]}</small>
      {!expanded && <button onClick={enlarge}><Expand size={13}/>放大查看</button>}
      {sheet.image_url && unplaced && align && <button onClick={align}>校准标记</button>}
      <button aria-expanded={editingKey === sheet.map_key} onClick={() => {edit(editingKey === sheet.map_key ? "" : sheet.map_key); setHint("");}}>
        <Paintbrush size={13}/>重绘地图</button></footer>
    {editingKey === sheet.map_key && <form className="atlas-redraw" onSubmit={e => {
      e.preventDefault(); if (redraw(hint)) edit("");
    }}><label>补充描述（可选）<textarea maxLength={600} value={hint} onChange={e => setHint(e.target.value)}/></label>
      {available ? <button className="primary">生成地图</button> : <p>当前仅可查看本地地图。</p>}</form>}
  </div>;
}
