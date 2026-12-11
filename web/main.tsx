import {useEffect, useRef, useState} from "react";
import {createRoot} from "react-dom/client";
import {
  ArrowDownToLine, ArrowUp, BookOpen, ChevronDown, CircleHelp, Clock3, CloudFog, Compass, Dices,
  Heart, ImagePlus, Landmark, LibraryBig, Map as MapIcon, MapPin, Moon, Package, RotateCcw, ScrollText, Settings2, Shield, Users, Waves, X,
} from "lucide-react";
import {Atlas, type AtlasView, type MapKind} from "./Atlas";
import {partyArchive} from "./partyArchive";
import type {LearnedFeat} from "./featSelection";
import AppControls from "./AppControls";
import ImportCenter from "./ImportCenter";
import ModelSettings from "./ModelSettings";
import {
  abilityNames, canLevelUp, LevelUpForm, PreparationForm, ProgressionButton, spellSlots, XpTrack,
  type Ability, type CharacterCommand, type CharacterRequest, type Progression, type ProgressionProjection, type ProgressionView, type SpellSlots,
} from "./Progression";
import "./style.css";

type Roll = {label?: string; formula: string; total: number; detail?: string; critical?: string};
type Bubble = {bubble_id?: string; speaker_id: string; name: string; text: string};
type TurnTiming = {end_time?: string; elapsed_seconds: number; reason?: string};
type Turn = {id: number; request_id?: string; mode: string; text: string; rolls: Roll[]; bubbles: Bubble[]; timing?: TurnTiming};
type AbilityValues = Partial<Record<Ability, number>>;
type ProfileText = string | string[];
type SpellInfo = {level?: number | string; casting_time?: string; range?: string; ritual?: boolean; summary?: string};
type Spell = string | ({name: string} & SpellInfo);
type Actor = SpellSlots & {
  id: string; name: string; role?: string; status?: string; hp?: number; max_hp?: number; ac?: number;
  spell_slots_lv1?: number; max_spell_slots_lv1?: number; inspiration?: number; max_inspiration?: number;
  gold?: number; silver?: number; action_surge?: number; max_action_surge?: number;
  second_wind?: number; max_second_wind?: number; arcane_recovery?: number; max_arcane_recovery?: number;
  indomitable?: number; max_indomitable?: number; superiority_dice?: number; max_superiority_dice?: number;
  superiority_die?: string; channel_divinity?: number; max_channel_divinity?: number;
  wild_shape?: number; max_wild_shape?: number; lay_on_hands?: number; max_lay_on_hands?: number;
  cleansing_touch?: number; max_cleansing_touch?: number;
  inspiration_die?: string; description?: string; attitude?: string; location?: string; appearance?: string; notes?: string;
  former_ids?: string[];
  level?: number; temp_hp?: number; speed?: number; hit_dice?: number; max_hit_dice?: number; hit_die_type?: string;
  spell_slots_lv2?: number; max_spell_slots_lv2?: number; casting_ability?: Ability;
  saving_proficiencies?: Ability[]; skill_proficiencies?: string[];
  senses?: ProfileText; languages?: ProfileText; background?: ProfileText; belongings?: ProfileText; assets?: ProfileText;
  personal_goal?: ProfileText; hooks?: ProfileText; cantrips?: Spell[]; spells?: Spell[]; rituals?: Spell[];
  class_id?: string; subclass?: string; spellcasting_type?: string; spellbook?: Spell[]; available_spells?: Spell[]; prepared_spells?: string[];
  spell_details?: Record<string, SpellInfo | string>;
  attributes?: AbilityValues; ability_modifiers?: AbilityValues; ability_check_bonuses?: AbilityValues;
  saving_throw_bonuses?: AbilityValues; skill_bonuses?: Record<string, number>;
  proficiency_bonus?: number; initiative_bonus?: number; spell_attack?: number; spell_dc?: number;
  conditional_bonuses?: Record<string, number>; passive_scores?: Record<string, number>;
  weapon_attacks?: Record<string, {attack_bonus: number; damage: string; damage_type: string; notes?: string}>;
  check_conditions?: Record<string, string>; tool_proficiencies?: Record<string, string>; feature_notes?: Record<string, string>;
  feats?: LearnedFeat[];
};
type Scene = {
  location: string; time: string; weather: string; description: string; in_combat: boolean;
  round?: number; prisoners?: Actor[]; enemies?: Actor[]; evidence?: string[];
  initiative?: Array<{name?: string; id?: string; initiative?: number; score?: number; status?: string}>;
  current_actor?: string; combat_next_actor?: string; next_actor?: string;
};
type Assets = {background: string | null; avatars: Record<string, string>; avatar_originals?: Record<string, string>; status?: string};
type Action = {text: string; mode: string; request_id: string};
type Pending = Action & {id: number; phase: string; error?: string; rolls?: Roll[]; bubbles?: Bubble[]; regenerate?: boolean};
type Payload = {
  campaign: {id: string; name: string; ruleset_id: string};
  state: {party: Actor[]; scene: Scene; npcs: Actor[]; inventory: string[];
    quests: string[]; clues?: Array<{title: string; text: string}>;
    factions?: Array<{name: string; attitude?: string; description: string}>; world: Array<{title: string; text: string}>};
  turns: Turn[]; pending: Pending | null; queued?: Action | null;
  presets: Array<string | {id: string; name?: string}> | Record<string, string>;
  canon_modes?: string[]; canon_mode?: string;
  director_modes?: string[]; director_mode?: string;
  preset: string; mode: string; assets: Assets; auto_images: boolean; map: AtlasView;
  progression?: Record<string, ProgressionProjection>;
};
type Incoming = {
  type: string; state?: Payload["state"]; phase?: string; message?: string; bubble_id?: string;
  speaker_id?: string; name?: string; speaker_name?: string; delta?: string; rolls?: Roll[];
  url?: string; avatar_url?: string; original_url?: string; request_id?: string; text?: string;
  map_kind?: MapKind; map_key?: string; character_id?: string;
} & Partial<Payload>;
type ToolPanel = "roll" | "images" | "character" | "rewind" | "atlas" | "library" | "models" | null;
const canonModeLabels: Record<string, string> = {strict: "严格模组派", sandbox: "沙盒扩写派"};
const directorModeLabels: Record<string, string> = {
  smooth: "顺畅推进",
  proactive: "强导演事件",
};

const presetLabels: Record<string, string> = {
  harbor_morning: "港口晨声", quiet_observation: "静观细察",
};
const tabs = [
  {id: "quests", label: "线索", Icon: ScrollText}, {id: "inventory", label: "背包", Icon: Package},
  {id: "npcs", label: "人物", Icon: Users}, {id: "world", label: "世界", Icon: BookOpen},
] as const;
type Tab = typeof tabs[number]["id"];

function portraitUrl(id: string, assets: Assets, original = false) {
  const key = id.toLowerCase();
  const url = (original && (assets.avatar_originals?.[id] || assets.avatar_originals?.[key]))
    || assets.avatars[id] || assets.avatars[key];
  if (!url) return;
  try {
    const resolved = new URL(url, window.location.href);
    if (["http:", "https:"].includes(resolved.protocol)) return resolved.href;
  } catch { /* Use the character's initial for an invalid image address. */ }
}

function Avatar({id, name, assets, onClick}: {id: string; name: string; assets: Assets; onClick?: () => void}) {
  const key = id.toLowerCase();
  const portrait = portraitUrl(id, assets);
  const [unavailable, setUnavailable] = useState<string>();
  const contents = portrait && portrait !== unavailable ? <img src={portrait} alt={name} onError={() => setUnavailable(portrait)}/>
    : key === "dm" ? <Compass size={22} /> : name[0];
  return onClick ? <button type="button" className={`avatar avatar-${key}`} title={`查看${name}的角色详情`} aria-label={`查看${name}的角色详情`}
    onClick={event => {event.preventDefault(); event.stopPropagation(); onClick();}}>{contents}</button>
    : <span className={`avatar avatar-${key}`} aria-hidden="true">{contents}</span>;
}

function Rolls({rolls}: {rolls: Roll[]}) {
  if (!rolls.length) return null;
  return <div className="rolls">{rolls.map((roll, index) =>
    <details key={index} className={roll.critical ? `critical ${roll.critical}` : ""}>
      <summary><Dices size={15}/><span>{roll.label || "掷骰"} <code>{roll.formula}</code></span><strong>{roll.total}</strong></summary>
      {roll.detail && <p>{typeof roll.detail === "string" ? roll.detail : JSON.stringify(roll.detail)}</p>}
    </details>)}</div>;
}

function TurnClock({timing}: {timing: TurnTiming}) {
  const total = timing.elapsed_seconds;
  const units = [
    [Math.floor(total / 86400), "天"],
    [Math.floor(total / 3600) % 24, "小时"],
    [Math.floor(total / 60) % 60, "分钟"],
    [total % 60, "秒"],
  ] as const;
  const duration = units.filter(([value]) => value > 0).map(([value, unit]) => `${value} ${unit}`).join(" ") || "0 秒";
  const label = <span className="turn-clock-label"><Clock3 size={14} aria-hidden="true"/>
    {timing.end_time && <span>结束于 {timing.end_time}</span>}
    <span>耗时 {duration}</span>
  </span>;
  return timing.reason ? <details className="turn-clock">
    <summary>{label}<ChevronDown size={13} aria-hidden="true"/></summary>
    <p>计时依据：{timing.reason}</p>
  </details> : <div className="turn-clock">{label}</div>;
}

function Resource({label, current, max}: {label: string; current?: number; max?: number}) {
  if (current === undefined || max === undefined) return null;
  return <div className="resource"><span>{label}</span><span className="dots" aria-hidden="true">
    {Array.from({length: Math.min(12, max)}, (_, i) => <i className={i < current ? "filled" : ""} key={i}/>)}
    </span><b>{current}/{max}</b></div>;
}

const abilities = Object.keys(abilityNames) as Ability[];

function signed(value: number | undefined) {
  return value == null ? "—" : value >= 0 ? `+${value}` : String(value);
}

function hasCheckStats(person: Actor) {
  return !!person.feats?.length || [person.proficiency_bonus, person.initiative_bonus, person.spell_attack, person.spell_dc].some(value => value != null)
    || [person.attributes, person.ability_modifiers, person.ability_check_bonuses, person.saving_throw_bonuses,
      person.skill_bonuses, person.conditional_bonuses, person.passive_scores, person.weapon_attacks,
      person.check_conditions].some(group => group && Object.keys(group).length > 0);
}

function CheckStats({person}: {person: Actor}) {
  const combatStats = [
    ["熟练加值", person.proficiency_bonus, true], ["先攻", person.initiative_bonus, true],
    ["法术攻击", person.spell_attack, true], ["法术豁免 DC", person.spell_dc, false],
  ] as const;
  const abilityRows = abilities.filter(key => [person.attributes, person.ability_modifiers,
    person.ability_check_bonuses, person.saving_throw_bonuses].some(group => group?.[key] != null));
  const skillGroups = [
    ["技能检定", person.skill_bonuses, true], ["条件检定", person.conditional_bonuses, true],
  ] as const;
  const feats = Object.fromEntries((person.feats ?? []).map(feat => {
    const name = typeof feat === "string" ? feat : feat.name;
    const summary = (typeof feat !== "string" && feat.summary) || person.feature_notes?.[name] || "";
    const increase = typeof feat !== "string" && feat.ability ? `已选：${abilityNames[feat.ability]} +1` : "";
    return [name, [summary, increase].filter(Boolean).join(" ")];
  }));
  const features = Object.fromEntries(Object.entries(person.feature_notes ?? {}).filter(([name]) => !Object.hasOwn(feats, name)));
  const notes = [["检定条件", person.check_conditions], ["种族、背景与职业特性", features], ["专长", feats]] as const;
  const weapons = Object.entries(person.weapon_attacks ?? {});

  return <section className="check-sheet" aria-label="检定加值">
    <h3>检定与战斗速查</h3>
    <dl className="check-values">
      {combatStats.map(([label, value, bonus]) => value != null && <div key={label}><dt>{label}</dt><dd>{bonus ? signed(value) : value}</dd></div>)}
      {Object.entries(person.passive_scores ?? {}).map(([name, value]) => <div key={name}><dt>被动{name}</dt><dd>{value}</dd></div>)}
    </dl>
    {abilityRows.length > 0 && <table className="ability-checks">
      <caption>属性检定与豁免</caption>
      <thead><tr><th scope="col">属性</th><th scope="col">属性值</th><th scope="col">调整值</th><th scope="col">检定</th><th scope="col">豁免</th></tr></thead>
      <tbody>{abilityRows.map(key => <tr key={key}>
        <th scope="row">{abilityNames[key]}</th>
        <td>{person.attributes?.[key] ?? "—"}</td><td>{signed(person.ability_modifiers?.[key])}</td>
        <td>{signed(person.ability_check_bonuses?.[key])}</td><td>{signed(person.saving_throw_bonuses?.[key])}
          {person.saving_proficiencies?.includes(key) && <small className="trained">熟练</small>}</td>
      </tr>)}</tbody>
    </table>}
    {skillGroups.map(([label, group, bonus]) => {
      const values = Object.entries(group ?? {});
      return values.length > 0 && <section key={label}><h3>{label}</h3>
        <dl className="check-values">{values.map(([name, value]) => <div key={name}><dt>{name}
          {group === person.skill_bonuses && person.skill_proficiencies?.includes(name) && <small className="trained">熟练</small>}</dt><dd>{bonus ? signed(value) : value}</dd></div>)}</dl>
      </section>;
    })}
    {weapons.length > 0 && <section>
      <h3>武器攻击</h3>
      <dl className="check-notes">{weapons.map(([name, weapon]) => <div key={name}>
        <dt>{name}</dt><dd>命中 {signed(weapon.attack_bonus)} · {weapon.damage} {weapon.damage_type}{weapon.notes && <span>{weapon.notes}</span>}</dd>
      </div>)}</dl>
    </section>}
    {notes.map(([label, group]) => {
      const entries = Object.entries(group ?? {});
      return entries.length > 0 && <section key={label}>
        <h3>{label}</h3>
        <dl className="check-notes">{entries.map(([name, note]) => <div key={name}><dt>{name}</dt><dd>{note}</dd></div>)}</dl>
      </section>;
    })}
  </section>;
}

function resolveActor(selected: Actor, state: Payload["state"]): Actor {
  const key = selected.id.toLowerCase();
  const find = (people?: Actor[]) => people?.find(person =>
    person.id.toLowerCase() === key
    || person.former_ids?.some(fid => fid.toLowerCase() === key)
    || Boolean(person.name && selected.name && person.name === selected.name));
  const party = find(state.party), npc = find(state.npcs);
  const prisoner = find(state.scene.prisoners), enemy = find(state.scene.enemies);
  if (selected.id === "dm") return {...selected, role: "地下城主",
    description: "地下城主描绘场景、扮演遇见的人物，并根据行动与骰点裁定冒险的进展。"};
  // Prefer the party's identity and dossier, but take live encounter values from the scene.
  const identity = party ? {id: party.id, name: party.name}
    : (npc || prisoner || enemy ? {id: selected.id, name: selected.name} : selected);
  const actor = {...identity, ...enemy, ...prisoner, ...npc, ...party};
  const encounter = enemy ?? prisoner;
  if (encounter) {
    for (const key of ["hp", "max_hp", "ac", "temp_hp"] as const) {
      const value = enemy?.[key] ?? prisoner?.[key];
      if (value != null) actor[key] = value;
    }
    actor.status = enemy?.status ?? prisoner?.status ?? actor.status;
    actor.notes = [...new Set([actor.notes, enemy?.notes, prisoner?.notes].filter(Boolean))].join("\n");
    actor.location = encounter.location ?? state.scene.location;
    actor.role ??= enemy ? "现场敌人" : "现场俘虏";
    if (prisoner && !enemy) actor.attitude = "已俘";
  }
  return actor;
}

const dossierTabs = {overview: "概览与档案", checks: "检定与战斗", spells: "法术与能力", portrait: "外观与头像"} as const;
type DossierTab = keyof typeof dossierTabs;

function actorResourceRows(person: Actor, slotsOnly = false) {
  const fields = [
    ...spellSlots(person).filter(({current, max}) => current || max).map(({level, current, max}) => [`${level} 环法术位`, current, max] as const),
    ...(!slotsOnly ? [
      ["诗人激励", person.inspiration, person.max_inspiration], ["回气", person.second_wind, person.max_second_wind],
      ["动作如潮", person.action_surge, person.max_action_surge], ["奥术回想", person.arcane_recovery, person.max_arcane_recovery],
      ["不屈", person.indomitable, person.max_indomitable], [person.superiority_die ? `卓越骰 ${person.superiority_die}` : "卓越骰", person.superiority_dice, person.max_superiority_dice],
      ["引导神力", person.channel_divinity, person.max_channel_divinity], ["荒野形态", person.wild_shape, person.max_wild_shape],
      ["圣疗池", person.lay_on_hands, person.max_lay_on_hands], ["净化之触", person.cleansing_touch, person.max_cleansing_touch],
    ] as const : []),
  ] as const;
  return fields.filter(([, current, max]) => current || max);
}

function DossierResources({person, slotsOnly = false}: {person: Actor; slotsOnly?: boolean}) {
  const rows = actorResourceRows(person, slotsOnly);
  const die = !slotsOnly && person.inspiration_die;
  if (!rows.length && !die) return null;
  return <section className="dossier-block"><h3>{slotsOnly ? "剩余法术位" : "职业与战斗资源"}</h3><div className="dossier-resources">
    {rows.map(([label, current, max]) => current != null && max != null
      ? <Resource key={label} label={label} current={current} max={max}/>
      : <div className="resource" key={label}>{label}<b>{current ?? "—"}/{max ?? "—"}</b></div>)}
    {die && <div className="resource">激励骰 <strong>{die}</strong></div>}
  </div></section>;
}

function ProfileSection({title, value}: {title: string; value?: ProfileText}) {
  if (!value?.length) return null;
  return <section className="dossier-block"><h3>{title}</h3>{typeof value === "string" ? <p>{value}</p>
    : <ul>{value.map((line, i) => <li key={i}>{line}</li>)}</ul>}</section>;
}

function Overview({person, inventory}: {person: Actor; inventory?: string[]}) {
  const facts = [
    ["背景", person.background], ["感官", person.senses], ["语言", person.languages],
    ["工具与乐器", Object.entries(person.tool_proficiencies ?? {}).map(([name, level]) => `${name}（${level}）`)],
  ] as const;
  return <>
    <DossierResources person={person}/>
    {(person.appearance || person.description) && <section className="dossier-block"><h3>{person.id === "dm" ? "战役主持" : "外貌与性格"}</h3>
      {person.appearance && <p>{person.appearance}</p>}{person.description && <p>{person.description}</p>}</section>}
    <ProfileSection title="动态备注与既有约定" value={person.notes}/>
    {inventory !== undefined && <ProfileSection title="随身背包" value={inventory.length ? inventory : "背包为空。"}/>}
    <ProfileSection title="随身关键物品" value={person.belongings}/>
    <ProfileSection title="资产与财务约定" value={person.assets}/>
    {facts.some(([, value]) => value?.length) && <section className="dossier-block"><h3>感官、语言与背景</h3>
      <dl className="profile-facts">{facts.map(([label, value]) => value?.length ? <div key={label}><dt>{label}</dt>
        <dd>{Array.isArray(value) ? value.join("、") : value}</dd></div> : null)}</dl></section>}
    <ProfileSection title="个人支线" value={person.personal_goal}/><ProfileSection title="公开目标" value={person.hooks}/>
    {!person.description && !person.appearance && !person.notes && <ProfileSection title="人物记录"
      value={person.status || person.role || "目前仅记录了这位角色的姓名。"}/>}
  </>;
}

function readSpell(item: Spell, details: Actor["spell_details"]) {
  const raw = typeof item === "string" ? item : item.name;
  const name = raw.replace(/[（(]仪式[）)]$/, "").trim();
  const entry = details?.[raw] ?? details?.[name];
  return {ritual: raw !== name, ...(typeof entry === "string" ? {summary: entry} : entry),
    ...(typeof item === "string" ? {} : item), name};
}

function SpellSheet({person, progression, onPrepare}: {person: Actor; progression?: Progression; onPrepare: () => void}) {
  const read = (items?: Spell[]) => (items ?? []).map(item => readSpell(item, person.spell_details));
  const known = read(person.spells);
  const spellbook = read(person.spellbook);
  const options = read(progression?.preparation_options);
  const roster = new Map([...known, ...read(person.rituals), ...spellbook, ...options].map(spell => [spell.name, spell]));
  const prepare = progression?.preparation_limit != null;
  const prepared = new Set(person.prepared_spells ?? known.map(spell => spell.name));
  const rituals = new Map([...known.filter(spell => spell.ritual), ...read(person.rituals), ...spellbook.filter(spell => spell.ritual)]
    .map(spell => [spell.name, spell]));
  const preparedSpells = [...prepared].map(name => roster.get(name) ?? readSpell(name, person.spell_details));
  const groups = [["戏法", read(person.cantrips)], [prepare ? "已准备法术" : "已知 / 常备法术",
    prepare ? preparedSpells : known.filter(spell => !rituals.has(spell.name))],
    ["仪式法术", [...rituals.values()]], ["法术书 · 未准备", spellbook.filter(spell => !prepared.has(spell.name))]] as const;
  return <>
    {prepare && <div className="spell-preparation-toolbar"><ProgressionButton kind="prepare" open={onPrepare}/>
      <span>已准备 {prepared.size} / {progression?.preparation_limit ?? "—"}</span></div>}
    <dl className="check-values">
      {person.casting_ability && <div><dt>施法属性</dt><dd>{abilityNames[person.casting_ability] ?? person.casting_ability}</dd></div>}
      {person.spell_dc != null && <div><dt>法术豁免 DC</dt><dd>{person.spell_dc}</dd></div>}
      {person.spell_attack != null && <div><dt>法术攻击</dt><dd>{signed(person.spell_attack)}</dd></div>}
    </dl>
    <DossierResources person={person} slotsOnly/>
    {groups.map(([title, spells]) => spells.length > 0 && <section className="dossier-block" key={title}><h3>{title}</h3>
      {title === "仪式法术" && progression?.spellcasting_mode === "spellbook" && <p className="hint">法术书中的仪式法术无需准备即可作为仪式施放。</p>}
      <dl className="check-notes">{spells.map((spell, i) => <div key={i}><dt>{spell.name}</dt>
        <dd><small>{[spell.level != null ? `${spell.level} 环` : "", spell.ritual && "仪式", spell.casting_time, spell.range].filter(Boolean).join(" · ")}</small>
          {spell.summary && <span>{spell.summary}</span>}</dd></div>)}</dl></section>)}
  </>;
}

function DossierHeader({person, assets, progression, unavailable, onLevelUp}: {
  person: Actor; assets: Assets; progression?: ProgressionProjection; unavailable?: string; onLevelUp: () => void;
}) {
  const url = portraitUrl(person.id, assets, true);
  const attitude = person.attitude ?? "";
  const tone = /已俘|被俘/.test(attitude) ? "captive" : /敌对|仇恨/.test(attitude) ? "hostile"
    : /友善|友好|信任|盟友/.test(attitude) ? "friendly" : "neutral";
  const coins = [person.gold != null && `${person.gold} gp`, person.silver != null && `${person.silver} sp`].filter(Boolean);
  const dice = person.hit_dice != null || person.max_hit_dice != null ? `${person.hit_dice ?? "—"} / ${person.max_hit_dice ?? "—"}` : "";
  const subtitle = [person.role, person.level != null && !person.role?.includes(`${person.level} 级`) && `${person.level} 级`, person.subclass].filter(Boolean).join(" · ");
  const ready = canLevelUp(progression);
  const milestone = progression?.xp_mode === "milestone";
  const pending = progression?.pending_level_ups;
  const reason = ready ? unavailable : (!progression?.xp_only && progression?.reason)
    || (progression?.next_level == null ? "角色已达到最高等级。" : "尚未达到升级条件。");
  const milestoneDetails = ready && milestone && [
    pending != null && pending > 0 && `待升级 ${pending} 次`, progression.milestone_reason,
  ].filter(Boolean).join(" · ");
  return <header className="dossier-header">
    <div className="dossier-identity">{url ? <a className="avatar" href={url} target="_blank" rel="noreferrer" aria-label={`查看${person.name}头像原图`}>
      <img src={url} alt={person.name}/></a> : <Avatar id={person.id} name={person.name} assets={assets}/>}
      <div><h2 id="dialog-title">{person.name}</h2>{subtitle && <p>{subtitle}</p>}
        <div className="dossier-badges">{attitude && <span className={tone}>{attitude}</span>}
          {person.location && <span><MapPin size={12}/>{person.location}</span>}{person.status && <span>{person.status}</span>}</div>
      </div></div>
    {progression && !progression.xp_only && <div className="dossier-progression-entry">
      <ProgressionButton kind="level" open={onLevelUp} disabled={!ready || !!unavailable} describedBy="dossier-level-status"/>
      <div id="dossier-level-status" aria-live="polite">
        {milestoneDetails && <small className="xp-mode xp-ready">{milestoneDetails}</small>}
        {reason && <small className="xp-mode">{reason}</small>}
      </div>
    </div>}
    <dl className="vitals">
      {(person.hp != null || person.max_hp != null || !!person.temp_hp) && <div><dt>生命值 HP</dt><dd>{person.hp ?? "—"} / {person.max_hp ?? "—"}
        {!!person.temp_hp && person.temp_hp > 0 && <small> +{person.temp_hp} 临时</small>}</dd>
        {person.hp != null && !!person.max_hp && <div className="health-track"><i style={{width: `${Math.min(100, Math.max(0, person.hp / person.max_hp * 100))}%`}}/></div>}</div>}
      {person.ac != null && <div><dt>护甲 AC</dt><dd>{person.ac}</dd></div>}
      {person.speed != null && <div><dt>速度</dt><dd>{person.speed} 尺</dd></div>}
      {(dice || person.hit_die_type) && <div><dt>生命骰 {person.hit_die_type}</dt><dd>{dice || person.hit_die_type}</dd></div>}
      {progression && <div><dt>{milestone ? "成长" : "经验值"}</dt><dd><XpTrack info={progression} showMilestoneReason={false}/></dd></div>}
      {coins.length > 0 && <div><dt>随身钱币</dt><dd>{coins.join(" · ")}</dd></div>}
    </dl></header>;
}

function CharacterDossier({person, assets, inventory, initialTab, mediaUnavailable, redraw, progression, unavailable, submit, request, clearRequest}: {
  person: Actor; assets: Assets; inventory?: string[]; initialTab: DossierTab; mediaUnavailable?: string;
  redraw: (hint: string) => void;
  progression?: ProgressionProjection; unavailable?: string; submit: (command: CharacterCommand) => void;
  request?: CharacterRequest; clearRequest: () => void;
}) {
  const [selected, select] = useState(initialTab);
  const [hint, setHint] = useState("");
  const [subview, setSubview] = useState<ProgressionView | null>(null);
  const openVersion = useRef<number | undefined>(undefined);
  const restoreFocus = useRef(false);
  const rules = progression?.xp_only ? undefined : progression;
  const choices: DossierTab[] = ["overview"];
  if (hasCheckStats(person)) choices.push("checks");
  if ([person.cantrips, person.spells, person.rituals, person.spellbook].some(group => group?.length)
    || rules?.spellcasting_mode === "spellbook" || rules?.spellcasting_mode === "prepared") choices.push("spells");
  choices.push("portrait");
  const active = choices.includes(selected) ? selected : "overview";
  const url = portraitUrl(person.id, assets, true);
  function open(view: ProgressionView) {
    clearRequest();
    openVersion.current = person.level;
    setSubview(view);
  }
  function back() {
    restoreFocus.current = true;
    setSubview(null);
  }
  const currentRequest = request?.type === (subview === "level" ? "level_up_character" : "update_prepared_spells") ? request : undefined;
  useEffect(() => {
    if (subview && currentRequest?.status === "saved") back();
  }, [subview, currentRequest]);
  useEffect(() => {
    if (!subview && restoreFocus.current) {
      restoreFocus.current = false;
      document.getElementById(`tab-${active}`)?.focus();
    }
  }, [subview, active]);
  if (subview && rules) {
    const spellNames = (items: Spell[] = []) => items.map(item => readSpell(item, person.spell_details).name);
    const formPerson = {...person, knownSpells: [...new Set(spellNames(person.spells))],
      existingSpellNames: [...spellNames(person.spells), ...spellNames(person.cantrips), ...spellNames(person.spellbook), ...spellNames(person.rituals)]};
    const blocked = unavailable ?? (openVersion.current !== person.level ? "角色等级已更新。请返回后重新打开。" : undefined);
    const props = {person: formPerson, info: rules, request: currentRequest, unavailable: blocked, submit, back};
    return subview === "level" ? <LevelUpForm {...props} resourceValues={person}/> : <PreparationForm {...props}/>;
  }
  return <>
    <DossierHeader person={person} assets={assets} progression={progression} unavailable={unavailable} onLevelUp={() => open("level")}/>
    <div className="dossier-tabs" role="tablist" aria-label="角色档案">
      {choices.map((id, i) => <button key={id} id={`tab-${id}`} role="tab" tabIndex={active === id ? 0 : -1}
        aria-selected={id === active} aria-controls="dossier-content" onClick={() => select(id)}
        onKeyDown={event => {
          const next = {ArrowRight: (i + 1) % choices.length, ArrowLeft: (i - 1 + choices.length) % choices.length,
            Home: 0, End: choices.length - 1}[event.key];
          if (next == null) return;
          event.preventDefault(); select(choices[next]); document.getElementById(`tab-${choices[next]}`)?.focus();
        }}>{dossierTabs[id]}</button>)}
    </div>
    <div key={active} id="dossier-content" role="tabpanel" aria-labelledby={`tab-${active}`} tabIndex={0} className="dossier-content">
      {request?.status === "saved" && <p className="progression-saved" role="status">{request.type === "level_up_character" ? "角色升级已保存。" : "法术准备已保存。"}</p>}
      {active === "overview" && <Overview person={person} inventory={inventory}/>}
      {active === "checks" && <CheckStats person={person}/>}
      {active === "spells" && <SpellSheet person={person} progression={rules} onPrepare={() => open("prepare")}/>}
      {active === "portrait" && <div className="portrait-tools">
        {url ? <a href={url} target="_blank" rel="noreferrer"><img src={url} alt={person.name}/><span>查看头像原图 ↗</span></a>
          : <p>尚无角色肖像。</p>}
        {person.appearance && <p>{person.appearance}</p>}
        <label htmlFor="avatar-hint">重绘补充描述（可选）</label>
          <input id="avatar-hint" value={hint} maxLength={600} disabled={!!mediaUnavailable} onChange={event => setHint(event.target.value)}/>
          {mediaUnavailable && <p className="hint">{mediaUnavailable}</p>}
          <button className="primary" disabled={!!mediaUnavailable} onClick={() => redraw(hint)}>重绘头像</button>
      </div>}
    </div>
  </>;
}

function Background({url}: {url: string | null}) {
  const [layers, setLayers] = useState<[string | null, string | null]>([null, url]);
  const [front, setFront] = useState(1);
  const current = useRef({layers, front});
  useEffect(() => {
    const prev = current.current;
    if (prev.layers[prev.front] === url) return;
    let canceled = false;
    const swap = () => {
      if (canceled) return;
      const next = 1 - prev.front;
      const layerPair: [string | null, string | null] = [...prev.layers];
      layerPair[next] = url;
      current.current = {layers: layerPair, front: next};
      setLayers(layerPair);
      setFront(next);
    };
    if (url) {
      const image = new Image();
      image.onload = swap;
      image.src = url;
    } else swap();
    return () => { canceled = true; };
  }, [url]);
  return <div className="backdrop" aria-hidden="true">{layers.map((layer, index) =>
    <div key={index} className={`background-layer ${index === front ? "front" : ""}`}
      style={layer ? {backgroundImage: `url("${layer}")`} : undefined}/>)}</div>;
}

function App() {
  const [data, setData] = useState<Payload | null>(null);
  const [connection, setConnection] = useState<"connecting" | "online" | "offline">("connecting");
  const [phase, setPhase] = useState("idle");
  const [phaseNote, setPhaseNote] = useState("");
  const [error, setError] = useState("");
  const [draft, setDraft] = useState("");
  const [mode, setMode] = useState("ic");
  const [tab, setTab] = useState<Tab>("quests");
  const [stream, setStream] = useState<Bubble[]>([]);
  const [rolls, setRolls] = useState<Roll[]>([]);
  const [manual, setManual] = useState<Roll[]>([]);
  const [outgoing, setOutgoing] = useState<Action | null>(null);
  const unconfirmed = useRef<Action | null>(null);
  const [characterRequest, setCharacterRequest] = useState<CharacterRequest>();
  const pendingCharacter = useRef<CharacterRequest | undefined>(undefined);
  const [mediaNote, setMediaNote] = useState("");
  const [formula, setFormula] = useState("1d20");
  const [panel, setPanel] = useState<ToolPanel>(null);
  const [original, setOriginal] = useState<string>();
  const [selectedActor, setSelectedActor] = useState<Actor | null>(null);
  const [entryTab, setEntryTab] = useState<DossierTab>("overview");
  const dialog = useRef<HTMLElement>(null);
  const dossierTrigger = useRef<HTMLElement | null>(null);
  const [rewindId, setRewindId] = useState(0);
  const [recruitingId, setRecruitingId] = useState<string | null>(null);
  const [customHint, setCustomHint] = useState("");
  const [railOpen, setRailOpen] = useState(false);
  const [mapKind, setMapKind] = useState<MapKind>("local");
  const [collapsed, setCollapsed] = useState(false);
  const [drawer, setDrawer] = useState(false);
  const [wide, setWide] = useState(() => matchMedia("(min-width: 1240px)").matches);
  useEffect(() => {
    const size = matchMedia("(min-width: 1240px)");
    const resize = () => {setWide(size.matches); setDrawer(false);};
    size.addEventListener("change", resize);
    return () => size.removeEventListener("change", resize);
  }, []);
  const socket = useRef<WebSocket | null>(null);
  const scroll = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let ended = false;
    let timer: number;
    let currentId = "";
    const accept = (next: Payload) => {
      if (currentId && currentId !== next.campaign.id) {
        unconfirmed.current = null;
        pendingCharacter.current = undefined;
        setOutgoing(null); setCharacterRequest(undefined); setSelectedActor(null);
        setPanel(previous => previous === "library" || previous === "models" ? previous : null);
        setDraft(""); setOriginal(undefined); setManual([]); setMediaNote(""); setError("");
      }
      currentId = next.campaign.id;
      setData(next);
      setPhase(next.pending?.phase === "failed" ? "idle" : next.pending?.phase ?? "idle");
      setStream(next.pending?.bubbles ?? []);
      setRolls(next.pending?.rolls ?? []);
      const sent = unconfirmed.current;
      if (sent && (next.pending?.request_id === sent.request_id || next.queued?.request_id === sent.request_id
        || next.turns.some(turn => turn.request_id === sent.request_id))) {
        unconfirmed.current = null;
        setOutgoing(null);
      }
    };
    async function connect() {
      let campaignId: string;
      try {
        const response = await fetch("/api/state", {cache: "no-store"});
        if (!response.ok) throw new Error("读取战役失败");
        const next: Payload = await response.json();
        if (ended) return;
        accept(next);
        campaignId = next.campaign.id;
      } catch {
        if (!ended) {
          setError("暂时无法读取战役。连接恢复后将重新载入。");
          timer = window.setTimeout(connect, 1600);
        }
        return;
      }
      const protocol = location.protocol === "https:" ? "wss" : "ws";
      const ws = new WebSocket(`${protocol}://${location.host}/ws/${encodeURIComponent(campaignId)}`);
      socket.current = ws;
      let firstSnapshot = true;
      ws.onopen = () => {setConnection("online"); setError("");};
      ws.onclose = () => {
        if (ended) return;
        setConnection("offline");
        setPhase("idle");
        if (pendingCharacter.current) {
          setCharacterRequest({...pendingCharacter.current, status: "error", message: "连接中断。重连后请查看角色档案，确认是否已保存。"});
          pendingCharacter.current = undefined;
        }
        timer = window.setTimeout(connect, 1600);
      };
      ws.onmessage = ({data: raw}) => {
        const event: Incoming = JSON.parse(raw);
        switch (event.type) {
          case "init_state":
            if (event.state && event.turns) {
              if (event.campaign?.id !== campaignId) setConnection("connecting");
              accept(event as Payload);
              if (event.campaign?.id === campaignId && firstSnapshot && unconfirmed.current) ws.send(JSON.stringify({type: "player_action", ...unconfirmed.current}));
              firstSnapshot = false;
            }
            break;
          case "phase_status":
            setPhase(event.phase ?? "idle");
            setPhaseNote(event.message ?? "");
            if (event.phase === "prep" || event.phase === "narrating") setError("");
            break;
          case "state_patch":
            setData(previous => previous && ({...previous, state: event.state ?? previous.state, map: event.map ?? previous.map,
              progression: event.progression ?? previous.progression}));
            break;
          case "map_ready": {
            const {map_kind: kind, map_key: key, url} = event;
            if (kind && url) setData(previous => {
              const sheet = previous?.map[kind];
              if (!previous || !sheet || sheet.map_key !== key || sheet.image_url === url) return previous;
              return {...previous, map: {...previous.map, [kind]: {...sheet, image_url: url, source: "generated"}}};
            });
            break;
          }
          case "turn_saved":
            if (event.state && event.turns) accept(event as Payload);
            break;
          case "character_updated": {
            const sent = pendingCharacter.current;
            if (sent && sent.id === event.request_id && sent.actor === event.character_id) {
              pendingCharacter.current = undefined;
              setCharacterRequest({...sent, status: "saved"});
            }
            break;
          }
          case "dice_results": setRolls(event.rolls ?? []); break;
          case "manual_roll_result": setManual(event.rolls ?? []); break;
          case "bubble_start":
            if (event.speaker_id && event.bubble_id) {
              const speaker_id = event.speaker_id;
              setStream(previous => [...previous, {bubble_id: event.bubble_id, speaker_id,
                name: event.name ?? event.speaker_name ?? speaker_id, text: ""}]);
            }
            break;
          case "bubble_delta":
            setStream(previous => previous.map(bubble => bubble.bubble_id === event.bubble_id
              ? {...bubble, text: bubble.text + (event.delta ?? "")} : bubble));
            break;
          case "background_ready":
            if (event.url) setData(previous => previous && ({...previous, assets: {...previous.assets, background: event.url!}}));
            break;
          case "avatar_ready": {
            const url = event.url ?? event.avatar_url;
            const id = event.speaker_id;
            if (id && url) setData(previous => previous && ({...previous,
              assets: {...previous.assets, avatars: {...previous.assets.avatars, [id]: url},
                avatar_originals: {...previous.assets.avatar_originals, [id]: event.original_url ?? url}}}));
            break;
          }
          case "media_status":
            setMediaNote(event.message ?? "");
            break;
          case "error": {
            const message = event.message ?? "操作失败，请重试。";
            const update = pendingCharacter.current;
            if (update && update.id === event.request_id) {
              pendingCharacter.current = undefined;
              setCharacterRequest({...update, status: "error", message});
              break;
            }
            setError(message);
            const sent = unconfirmed.current;
            if (sent) {
              setDraft(current => current ? `${sent.text}\n${current}` : sent.text);
              unconfirmed.current = null;
              setOutgoing(null);
            }
            break;
          }
        }
      };
    }
    void connect();
    return () => {ended = true; window.clearTimeout(timer); socket.current?.close();};
  }, []);

  useEffect(() => {
    if (scroll.current && (stream.length || outgoing || (data?.turns.length ?? 0) > 1)) {
      scroll.current.scrollTop = scroll.current.scrollHeight;
    }
  }, [stream.length, data?.turns.length, outgoing]);

  useEffect(() => {
    const close = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      if (original) setOriginal(undefined); else if (panel) setPanel(null); else setDrawer(false);
    };
    window.addEventListener("keydown", close);
    return () => window.removeEventListener("keydown", close);
  }, [panel, original]);

  function send(message: Record<string, unknown>) {
    if (socket.current?.readyState !== WebSocket.OPEN) {
      setError("实时连接尚未恢复，请稍候再试。");
      return false;
    }
    socket.current.send(JSON.stringify(message));
    return true;
  }
  const busy = phase !== "idle" || Boolean(outgoing);
  const characterUnavailable = connection !== "online" ? "实时连接恢复后即可保存。"
    : busy || data?.pending || data?.queued ? "请等待当前行动与待处理存档结束。"
    : characterRequest?.status === "pending" ? "正在保存角色变更。" : undefined;
  const canSubmit = !outgoing && !data?.queued && (phase === "saving" || (phase === "idle" && !data?.pending));
  function submitCharacter(command: CharacterCommand) {
    if (characterUnavailable || pendingCharacter.current) return;
    const request_id = globalThis.crypto?.randomUUID?.() ?? `character-${Date.now()}-${Math.random().toString(36).slice(2)}`;
    const request: CharacterRequest = {id: request_id, actor: command.character_id, type: command.type, status: "pending"};
    if (send({...command, request_id})) {
      pendingCharacter.current = request;
      setCharacterRequest(request);
    } else setCharacterRequest({...request, status: "error", message: "实时连接尚未恢复，请稍候再试。"});
  }
  function sendDraft() {
    if (!canSubmit || !draft.trim()) return;
    const request_id = globalThis.crypto?.randomUUID?.() ?? `turn-${Date.now()}-${Math.random().toString(36).slice(2)}`;
    const action = {text: draft.trim(), mode, request_id};
    if (send({type: "player_action", ...action})) {
      unconfirmed.current = action; setOutgoing(action); setDraft(""); setError("");
    }
  }
  useEffect(() => {
    if (panel !== "character") return;
    dialog.current?.querySelector<HTMLElement>('[aria-selected="true"]')?.focus();
    return () => dossierTrigger.current?.focus();
  }, [panel]);

  function openActor(person: Actor, firstTab: DossierTab = "overview") {
    dossierTrigger.current = document.activeElement as HTMLElement;
    setSelectedActor(person);
    setEntryTab(firstTab);
    setPanel("character");
  }
  function openRewind(id: number) {setRewindId(id); setPanel("rewind");}
  async function recruitCompanion(npcId: string) {
    if (!data || busy || pending || queued || recruitingId) return;
    setRecruitingId(npcId);
    setError("");
    try {
      const response = await fetch("/api/campaigns/party", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({npc_id: npcId, campaign_id: data.campaign.id}),
      });
      if (!response.ok) {
        const payload = await response.json().catch(() => null);
        throw new Error(payload?.detail || "加入同行失败，请稍后重试。");
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setRecruitingId(null);
    }
  }

  if (!data) return <main className="loading"><Compass size={40}/><h1>TRPG Studio</h1><p>{error || "正在载入战役档案…"}</p></main>;
  const {state: {party, scene, inventory, quests, npcs, world, clues, factions}, assets, turns, pending, queued} = data;
  const actor = selectedActor && resolveActor(selectedActor, data.state);
  const mediaUnavailable = connection !== "online" ? "实时连接恢复后可重绘头像。"
    : data.mode === "mock" || assets.status === "offline" ? "离线模式下可查看已缓存的头像。"
    : assets.status === "disabled" ? "图像服务已停用。" : undefined;
  const encounterActors = [...(scene.prisoners ?? []), ...(scene.enemies ?? []).filter(
    enemy => !scene.prisoners?.some(prisoner => prisoner.id === enemy.id))];
  const leader = party[0];
  const playerProgression = leader && data.progression?.[leader.id];
  const openingTurn = turns.find(turn => turn.id === 0);
  const opening = openingTurn ? "" : scene.description;
  const replacingTurnId = pending?.regenerate ? pending.id : undefined;
  const presets = Array.isArray(data.presets) ? data.presets : Object.keys(data.presets ?? {});
  const phaseLabel = Object.hasOwn({prep: 1, narrating: 1, ooc: 1, saving: 1, repair: 1}, phase)
    ? ({prep: "情报填表中", narrating: pending?.mode === "ooc" ? "场外回答中" : "叙事中", ooc: "场外回答中", saving: "同步存档中", repair: "修正存档中"} as Record<string, string>)[phase]
    : outgoing ? "正在提交行动" : pending ? "存档等待恢复" : "等待行动";
  const {companions, people} = partyArchive(party, npcs, data.map.local.accompanying_ids);
  const partyMemberIds = new Set(party.flatMap(member => [member.id.toLowerCase(), ...(member.former_ids ?? []).map(fid => fid.toLowerCase())]));
  const atlas = (expanded = false) => <Atlas map={data.map} kind={mapKind} selectKind={setMapKind} expanded={expanded}
    portrait={(id, name) => <Avatar id={id} name={name} assets={assets}/>} openActor={openActor} leader={leader}
    enlarge={() => setPanel("atlas")} close={() => wide ? setCollapsed(true) : setDrawer(false)}
    align={data.mode === "real" ? () => {send({type: "align_map", map_kind: mapKind});} : undefined}
    available={!mediaUnavailable} redraw={hint => send({type: "regenerate_map", map_kind: mapKind, custom_hint: hint})}/>;

  function bubbleView(bubble: Bubble, key: string | number) {
    const id = bubble.speaker_id.toLowerCase();
    return <article key={key} className={`bubble ${id === "dm" ? "narrator" : id === leader?.id ? "player" : "speaker"}`}>
      <Avatar id={id} name={bubble.name} assets={assets} onClick={() => openActor({id, name: bubble.name})}/>
      <div className="bubble-body"><h3>{bubble.name}</h3><p>{bubble.text || "…"}</p></div>
    </article>;
  }

  function turnView(turn: Turn) {
    return <section className="turn" key={turn.id}>
      {turn.text && bubbleView({speaker_id: leader?.id ?? "player", name: (leader?.name ?? "玩家") + (turn.mode === "ooc" ? " · 场外" : ""), text: turn.text}, "player")}
      <Rolls rolls={turn.rolls ?? []}/>
      {(turn.bubbles ?? []).map((bubble, index) => bubbleView(bubble, index))}
      {turn.mode === "ic" && turn.timing && <TurnClock timing={turn.timing}/>}
      {turn.id > 0 && <div className="turn-actions">
        {turn.mode === "ic" && turn.id === turns.at(-1)?.id && <button disabled={busy || Boolean(pending)} onClick={() => {
          send({type: "regenerate_narrative", turn_id: turn.id});
        }}><RotateCcw size={13}/>重写叙事</button>}
        <button disabled={busy} onClick={() => openRewind(turn.id)}>回档至此</button>
      </div>}
    </section>;
  }

  return <>
    <Background url={assets.background}/>
    <div className="shell" inert={!!panel}>
      <header className="topbar">
        <div className="brand"><div className="sigil"><Compass size={25}/></div><div><strong title={data.campaign.name}>{data.campaign.name}</strong><span>TRPG STUDIO</span></div></div>
        <div className="header-location"><MapPin size={15}/>{scene.location}</div>
        <div className="header-tools">
          <button className="icon-button mobile-rail" onClick={() => {setRailOpen(!railOpen); setDrawer(false);}} aria-label="切换队伍与档案" aria-expanded={railOpen}><Users size={17}/></button>
          <span className={`service ${connection}`} title={connection === "online" ? "实时连接已建立" : "实时连接恢复中"}>
            <i/>{connection === "online" ? (data.mode === "real" ? "真实 CLI" : "离线模拟") : "重连中"}
          </span>
          <button className="studio-tool" title="模组与导入" aria-label="模组与导入" onClick={() => setPanel("library")}><LibraryBig size={17}/><span>模组与导入</span></button>
          <button className="studio-tool" title="模型设置" aria-label="模型设置" onClick={() => setPanel("models")}><Settings2 size={17}/><span>模型设置</span></button>
          <button className="icon-button" title="图像设置" aria-label="图像设置" onClick={() => {setCustomHint(""); setPanel("images");}}><ImagePlus size={18}/></button>
          <a className="icon-button export" title="导出 Markdown" aria-label="导出 Markdown" href="/api/export" download><ArrowDownToLine size={18}/></a>
          {data.map && (!wide || collapsed) && <button className="icon-button" aria-label="展开地图" title="展开地图"
            aria-expanded={wide ? !collapsed : drawer} onClick={() => {if (wide) setCollapsed(false); else setDrawer(!drawer); setRailOpen(false);}}><MapIcon size={18}/></button>}
          <AppControls hasPendingWork={busy || !!pending || !!queued || characterRequest?.status === "pending"}
            hasDraft={!!draft.trim()}/>
        </div>
      </header>

      <main className={`layout ${wide && !collapsed && data.map ? "with-atlas" : ""}`}>
        <aside className={`rail ${railOpen ? "rail-visible" : ""}`}>
          {scene.in_combat && <section className="card initiative"><h2><Shield size={15}/>先攻顺序</h2><ol>
            {scene.initiative?.map((entry, index) => {
              const activeActor = scene.current_actor ?? scene.combat_next_actor ?? scene.next_actor;
              const isCurrent = Boolean(activeActor && (entry.id === activeActor || entry.name === activeActor));
              return <li key={index} className={isCurrent ? "current" : ""}>
                <b>{entry.initiative ?? entry.score ?? "—"}</b> {entry.name ?? entry.id} <small>{entry.status}</small>
              </li>;
            })}
          </ol></section>}
          {leader && <section className="card pc">
            <div className="pc-heading"><Avatar id={leader.id} name={leader.name} assets={assets} onClick={() => openActor(leader)}/>
              <div><h2>{leader.name}</h2><small>{leader.role}</small></div></div>
            <div className="health"><span><Heart size={14}/>生命值</span><b>{leader.hp}<small> / {leader.max_hp}</small></b></div>
            <div className="health-track"><i style={{width: `${(leader.hp ?? 0) / Math.max(1, leader.max_hp ?? 1) * 100}%`}}/></div>
            {playerProgression && (playerProgression.xp != null || !playerProgression.xp_only) &&
              <div className="pc-xp"><XpTrack info={playerProgression}/></div>}
            <div className="stats"><span><Shield size={13}/>护甲等级 <b>{leader.ac}</b></span><span><Landmark size={13}/><b>{leader.gold} gp · {leader.silver} sp</b></span></div>
            {actorResourceRows(leader).map(([label, current, max]) =>
              current != null && max != null ? <Resource key={label} label={label} current={current} max={max}/> : null)}
            {hasCheckStats(leader) && <button type="button" className="check-sheet-button" onClick={() => openActor(leader, "checks")}><Dices size={14}/>检定加值</button>}
          </section>}
          <section className="card companion-list">
            <h2><Users size={15}/>同行者</h2>
            {!companions.length && <small>暂无同行者</small>}
            {companions.map(person => <details key={person.id}>
              <summary><Avatar id={person.id} name={person.name} assets={assets} onClick={() => openActor(person)}/><span>{person.name}
                {canLevelUp(data.progression?.[person.id]) && <small className="companion-level-ready xp-ready">可升级</small>}</span>
                <small>{person.hp != null ? `${person.hp}/${person.max_hp}${person.temp_hp ? ` (+${person.temp_hp})` : ""}` : person.status}</small><ChevronDown size={13}/></summary>
              <div className="companion-detail"><p>{[person.role, person.level ? `${person.level} 级` : "", person.ac ? `AC ${person.ac}` : ""].filter(Boolean).join(" · ")}</p>
                {person.status && <p>{person.status}</p>}
                {person.attitude && <p>态度：{person.attitude}</p>}
                {person.notes && <p className="clue-text">{person.notes}</p>}
                {actorResourceRows(person).map(([label, current, max]) =>
                  current != null && max != null ? <Resource key={label} label={label} current={current} max={max}/> : null)}
                {person.inspiration_die && <p>持有激励骰 {person.inspiration_die}</p>}
                {hasCheckStats(person) && <button type="button" className="check-sheet-button" aria-label={`查看${person.name}的检定加值`} onClick={() => openActor(person, "checks")}><Dices size={14}/>检定加值</button>}
                <button onClick={() => openActor(person)}>角色详情</button>
              </div>
            </details>)}
          </section>

          <section className="card archives">
            <div className="tabs" role="tablist" aria-label="战役档案">
              {tabs.map(({id, label, Icon}) => <button key={id} type="button" role="tab" aria-selected={tab === id}
                aria-controls="archive-contents" onClick={() => setTab(id)}><Icon size={14}/>{label}</button>)}
            </div>
            <div className="archive-content" id="archive-contents" role="tabpanel">
              {tab === "quests" && <>
                <ul>{quests.map((quest, index) => <li key={index}>{quest}</li>)}</ul>
                {clues?.map(({title, text}) => <details key={title}><summary>{title}<ChevronDown size={13}/></summary><p className="clue-text">{text}</p></details>)}
              </>}
              {tab === "inventory" && <ul>{inventory.map((item, index) => <li key={index}>{item}</li>)}</ul>}
              {tab === "npcs" && people.map(person => <details key={person.id}><summary><Avatar id={person.id} name={person.name} assets={assets} onClick={() => openActor(person)}/>
                <span>{person.name}{(person.status || person.location) && <small className="archive-location">
                  {[person.status, person.location].filter(Boolean).join(" · ")}</small>}</span><ChevronDown size={13}/></summary>
                {(person.role || person.attitude) && <p>{[person.role, person.attitude].filter(Boolean).join(" · ")}</p>}
                {person.description && <p>{person.description}</p>}
                {person.appearance && <p>{person.appearance}</p>}
                {person.notes && <p className="clue-text">{person.notes}</p>}
                <button onClick={() => openActor(person)}>角色详情</button>
                {!partyMemberIds.has(person.id.toLowerCase()) && <button type="button"
                  disabled={busy || Boolean(pending) || Boolean(queued) || recruitingId === person.id}
                  onClick={() => void recruitCompanion(person.id)}>
                  {recruitingId === person.id ? "加入中…" : "加入同行"}
                </button>}</details>)}
              {tab === "world" && <>
                {world.map(({title, text}) => <details key={title}><summary>{title}<ChevronDown size={13}/></summary><p className="clue-text">{text}</p></details>)}
                {factions?.map(({name, attitude, description}) => <details key={name}><summary>{name}<ChevronDown size={13}/></summary>
                  {attitude && <p>{attitude}</p>}<p className="clue-text">{description}</p></details>)}
              </>}
            </div>
          </section>
        </aside>

        <div className="stage">
          <section className="scene-banner">
            <p className="eyebrow"><Waves size={16}/> {data.campaign.name} {scene.location.includes(" · ") && <><i/>{scene.location.split(" · ")[0]}</>}</p>
            <h1>{scene.location.split(" · ").at(-1)}</h1>
            <div className="scene-meta"><span><Moon size={14}/>{scene.time}</span>
              {typeof scene.weather === "string" && scene.weather.trim() && <span><CloudFog size={15}/>{scene.weather}</span>}
            </div>
            <div className="scene-divider"><i/><Compass size={15}/><i/></div>
          </section>
          <section className="journal" ref={scroll} aria-label="剧情记录">
            {openingTurn && turnView(openingTurn)}
            {opening && bubbleView({speaker_id: "dm", name: "地下城主", text: opening}, "opening")}
            {encounterActors.length > 0 && <details className="prisoners">
              <summary><Shield size={15}/><span>现场记录</span><small>{[scene.prisoners?.length && `${scene.prisoners.length} 名俘虏`,
                scene.enemies?.length && `${scene.enemies.length} 名敌人`].filter(Boolean).join(" · ")}</small><ChevronDown size={14}/></summary>
              <div className="prisoner-grid">{encounterActors.map(person => <button key={person.id}
                onClick={e => {if (!e.detail || window.getSelection()?.isCollapsed !== false) openActor(person);}}>
                <b>{person.name}</b>{person.hp != null && <small>{person.hp}{person.max_hp != null && `/${person.max_hp}`} HP</small>}
                {person.status && <span>{person.status}</span>}</button>)}</div>
              {scene.evidence?.length ? <ul>{scene.evidence.map(item => <li key={item}>{item}</li>)}</ul> : null}
            </details>}
            {turns.filter(turn => turn.id > 0 && turn.id !== replacingTurnId).map(turnView)}
            {turns.length > 1 && <div className="turn-actions"><button disabled={busy} onClick={() => openRewind(0)}>回到战役开场</button></div>}
            {queued && <div className="queued-action" role="status">下一行动已排队 · {queued.text}</div>}
            {(pending?.text || outgoing?.text) && bubbleView({speaker_id: leader?.id ?? "player", name: (leader?.name ?? "玩家") + ((pending?.mode ?? outgoing?.mode) === "ooc" ? " · 场外" : ""), text: pending?.text ?? outgoing?.text ?? ""}, "outgoing")}
            <Rolls rolls={rolls}/>
            {stream.map((bubble, index) => bubbleView(bubble, bubble.bubble_id ?? index))}
          </section>

          <section className="composer">
            {(error || pending?.error || (pending && !busy)) && <div className="recovery" role="status">
              <span>{error || pending?.error || "有一个尚未完成的回合。"}</span>
              {pending && !busy && <button onClick={() => {
                if (send({type: "retry_turn", request_id: pending.request_id})) setError("");
              }}>继续此回合</button>}
              {pending?.phase === "failed" && !busy && <button onClick={() => openRewind(turns.at(-1)?.id ?? 0)}>放弃未完成回合</button>}
              {error && <button aria-label="关闭提示" onClick={() => setError("")}><X size={15}/></button>}
            </div>}
            {mediaNote && <div className="recovery media-note" role="status"><span>{mediaNote}</span>
              <button aria-label="关闭图像提示" onClick={() => setMediaNote("")}><X size={15}/></button></div>}
            <div className="composer-toolbar">
              <div className="modes" aria-label="消息模式">
                <button className={mode === "ic" ? "selected" : ""} onClick={() => setMode("ic")}>IC 扮演</button>
                <button className={mode === "ooc" ? "selected" : ""} onClick={() => setMode("ooc")}>OOC 场外</button>
              </div>
              <div className="composer-tools">
                <button className="tool-button" aria-label="手动掷骰" title="手动掷骰" onClick={() => setPanel("roll")}><Dices size={16}/></button>
                <select aria-label="叙事预设" value={data.preset} onChange={event => {
                  if (send({type: "switch_preset", preset: event.target.value})) setData({...data, preset: event.target.value});
                }}>{presets.map(item => {
                  const id = typeof item === "string" ? item : item.id;
                  return <option key={id} value={id}>{presetLabels[id] || (typeof item === "object" ? item.name : id) || id}</option>;
                })}</select>
                <select aria-label="推进模式" value={data.director_mode ?? "smooth"}
                  title="顺畅推进：一步完成当前意图，跳过琐碎确认。强导演事件：平淡期主动引入城中事件与派系风声。"
                  onChange={event => {
                    const director_mode = event.target.value;
                    if (send({type: "switch_director_mode", director_mode})) setData({...data, director_mode});
                  }}>
                  {(data.director_modes ?? Object.keys(directorModeLabels)).map(id =>
                    <option key={id} value={id}>{directorModeLabels[id] ?? id}</option>)}
                </select>
                <select aria-label="考据模式" value={data.canon_mode ?? "strict"}
                  onChange={event => {
                    const canon_mode = event.target.value;
                    if (send({type: "switch_canon_mode", canon_mode})) setData({...data, canon_mode});
                  }}>
                  {(data.canon_modes ?? Object.keys(canonModeLabels)).map(id =>
                    <option key={id} value={id}>{canonModeLabels[id] ?? id}</option>)}
                </select>
              </div>
            </div>
            <form className="action-input" onSubmit={event => {event.preventDefault(); sendDraft();}}>
              <textarea value={draft} onChange={event => setDraft(event.target.value)} rows={2}
                placeholder={mode === "ic" ? `${leader?.name ?? "你"}接下来做什么？` : "询问规则、查阅档案…"} aria-label="玩家行动"
                onKeyDown={event => {
                  if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {event.preventDefault(); sendDraft();}
                }}/>
              <button type="submit" disabled={!draft.trim() || !canSubmit || connection !== "online"} title="发送行动" aria-label="发送行动"><ArrowUp size={19}/></button>
            </form>
            <div className="composer-footer"><span className={busy ? "working" : ""} title={phaseNote}><i/>{phaseLabel}</span><span>Enter 发送 · Shift + Enter 换行</span></div>
          </section>
        </div>
        {!wide && drawer && <button className="atlas-shade" aria-label="关闭地图抽屉" onClick={() => setDrawer(false)}/>}
        {data.map && ((wide && !collapsed) || (!wide && drawer)) && <aside className={`map-rail ${wide ? "" : "map-drawer"}`} aria-label="战役地图">
          {atlas()}</aside>}
      </main>
    </div>
    {panel === "library" && <ImportCenter campaign={data.campaign} party={party.map(actor => actor.id)} onClose={() => setPanel(null)}/>}
    {panel === "models" && <ModelSettings onClose={() => setPanel(null)}/>}
    {panel && panel !== "library" && panel !== "models" && <div className="modal-scrim" inert={!!original} onMouseDown={event => {if (event.target === event.currentTarget) setPanel(null);}}>
      <section ref={dialog} onClick={event => {
        const link = (event.target as HTMLElement).closest<HTMLAnchorElement>('a[target="_blank"]');
        if (link) {event.preventDefault(); setOriginal(link.href);}
      }} className={panel === "character" ? "modal dossier" : panel === "atlas" ? "modal atlas-modal" : "modal"} role="dialog" aria-modal="true" aria-labelledby="dialog-title">
        <button className="close icon-button" aria-label="关闭" onClick={() => setPanel(null)}><X size={19}/></button>
        {panel === "atlas" && atlas(true)}
        {panel === "roll" && <><h2 id="dialog-title"><Dices size={20}/> 手动掷骰</h2>
          <form onSubmit={event => {event.preventDefault(); if (formula.trim()) send({type: "manual_roll", formula: formula.trim()});}}>
            <label htmlFor="dice-formula">骰式</label><input id="dice-formula" autoFocus value={formula} onChange={event => setFormula(event.target.value)} placeholder="1d20+5"/>
            <p className="hint">可使用 1d20+5、adv+5、dis+1 或 5d8。</p><button className="primary">掷骰</button>
          </form><Rolls rolls={manual}/></>}
        {panel === "images" && <><h2 id="dialog-title"><ImagePlus size={20}/> 场景图像</h2>
          <label className="check"><input type="checkbox" checked={data.auto_images} onChange={event => {
            const enabled = event.target.checked;
            if (send({type: "set_auto_images", enabled})) setData({...data, auto_images: enabled});
          }}/>自动生成场景、角色与地图图像</label>
          {assets.status === "offline" && <p className="hint">图像服务离线，仍可查看已缓存的图像。</p>}
          {assets.background && <a className="original" href={assets.background} target="_blank" rel="noreferrer">查看背景原图</a>}
          <label htmlFor="bg-hint">重绘补充描述（可选）</label>
          <input id="bg-hint" value={customHint} onChange={event => setCustomHint(event.target.value)}/>
          <button className="primary" onClick={() => {if (send({type: "regenerate_background", custom_hint: customHint})) setPanel(null);}}>重绘当前背景</button>
        </>}
        {panel === "character" && actor && <CharacterDossier key={actor.id} person={actor} assets={assets}
          inventory={actor.id === leader?.id ? inventory : undefined} initialTab={entryTab} mediaUnavailable={mediaUnavailable}
          progression={data.progression?.[actor.id]} unavailable={characterUnavailable} submit={submitCharacter}
          request={characterRequest?.actor === actor.id ? characterRequest : undefined}
          clearRequest={() => {if (!pendingCharacter.current) setCharacterRequest(undefined);}}
          redraw={hint => {if (send({type: "regenerate_avatar", speaker_id: actor.id, custom_hint: hint})) setPanel(null);}}/>}
        {panel === "rewind" && <><h2 id="dialog-title"><CircleHelp size={20}/> 确认回档</h2>
          <p>{rewindId ? `保留至第 ${rewindId} 回合，并撤销其后的剧情与角色状态。` : "回到战役开场，并撤销之后的所有回合。"}</p>
          <button className="primary" onClick={() => {if (send({type: "rewind_turn", target_turn_id: rewindId})) setPanel(null);}}>确认回档</button>
        </>}
      </section>
    </div>}
    {original && <div className="modal-scrim original-view" role="dialog" aria-modal="true" aria-label="查看原图" onClick={() => setOriginal(undefined)}>
      <button autoFocus type="button" className="close icon-button" aria-label="关闭原图" onClick={() => setOriginal(undefined)}><X size={20}/></button>
      <img src={original} alt="原始图像" onClick={event => event.stopPropagation()}/>
    </div>}
  </>;
}

createRoot(document.getElementById("root")!).render(<App/>);
