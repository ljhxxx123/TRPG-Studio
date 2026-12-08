import {useEffect, useRef, useState, type ReactNode} from "react";
import {ArrowLeft, ArrowUp, BookOpen, Dices} from "lucide-react";

export type Ability = "STR" | "DEX" | "CON" | "INT" | "WIS" | "CHA";
export const abilityNames: Record<Ability, string> = {STR: "力量", DEX: "敏捷", CON: "体质", INT: "智力", WIS: "感知", CHA: "魅力"};
const abilities = Object.keys(abilityNames) as Ability[];
export type ProgressionSpell = {name: string; level: number; ritual?: boolean; casting_time?: string; range?: string; summary?: string};
export type SpellSlots = Partial<Record<`spell_slots_lv${number}` | `max_spell_slots_lv${number}`, number>>;

type ExperienceProgression = {
  next_level?: number | null; xp_mode: string; xp: number | null;
  current_level_xp?: number; next_level_xp?: number | null;
};
export type Progression = ExperienceProgression & {
  xp_only?: false; can_level_up: boolean; reason?: string;
  fixed_hp: number; rolled_hp: number; hit_die: number | string; con_modifier: number; following_level_xp?: number | null;
  next_proficiency_bonus: number; next_spell_slots?: number[]; next_resources?: Record<string, number | string | boolean>;
  asi: boolean; subclass_options: string[]; features: string[];
  new_cantrip_count: number; new_spell_count: number; max_spell_level: number; can_replace_spell: boolean;
  expertise_count: number; expertise_options: string[];
  preparation_limit?: number | null; preparation_formula?: string; preparation_options?: ProgressionSpell[];
  spellcasting_mode?: "known" | "spellbook" | "prepared" | "none";
  subclass_previews?: Record<string, Pick<Progression, "features" | "new_cantrip_count" | "new_spell_count" | "max_spell_level" | "next_spell_slots" | "next_resources">>;
};
export type ProgressionProjection = Progression | (ExperienceProgression & {xp_only: true; can_level_up: false});

type Person = SpellSlots & {
  id: string; name: string; role?: string; level?: number; hp?: number; max_hp?: number; proficiency_bonus?: number;
  hit_die_type?: string; hit_dice?: number; max_hit_dice?: number; subclass?: string;
  attributes?: Partial<Record<Ability, number>>; knownSpells: string[]; existingSpellNames: string[]; prepared_spells?: string[];
};
type LevelUp = {
  type: "level_up_character"; character_id: string; expected_level: number; hp_mode: "fixed" | "roll";
  ability_increases?: Partial<Record<Ability, number>>; feat?: {name: string; summary: string}; subclass?: string;
  custom_features?: Array<{name: string; summary: string}>; expertise?: string[];
  new_cantrips: ProgressionSpell[]; new_spells: ProgressionSpell[];
  replace_spell?: {old: string; new: ProgressionSpell};
};
type Prepare = {type: "update_prepared_spells"; character_id: string; expected_level: number; prepared_spells: string[]};
export type CharacterCommand = LevelUp | Prepare;
export type CharacterRequest = {id: string; actor: string; type: CharacterCommand["type"]; status: "pending" | "saved" | "error"; message?: string};
export type ProgressionView = "level" | "prepare";

const rings = [1, 2, 3, 4, 5, 6, 7, 8, 9];
export function spellSlots(person: SpellSlots) {
  return rings.map(level => ({level, current: person[`spell_slots_lv${level}`], max: person[`max_spell_slots_lv${level}`]}));
}

export function xpLabel(info: ExperienceProgression) {
  if (info.next_level == null) return info.xp == null ? "已满级" : `已满级 · ${info.xp} XP`;
  return info.xp == null ? "里程碑" : `${info.xp} / ${info.next_level_xp ?? "—"} XP`;
}

export function XpTrack({info}: {info: ProgressionProjection}) {
  const floor = info.current_level_xp ?? 0;
  const span = Math.max(1, (info.next_level_xp ?? floor + 1) - floor);
  const value = Math.min(span, Math.max(0, (info.xp ?? 0) - floor));
  const ready = !info.xp_only && info.next_level != null && info.xp != null && info.next_level_xp != null && info.xp >= info.next_level_xp;
  const label = `${xpLabel(info)}${ready ? " · 可升级" : ""}`;
  return <div className={`xp-summary${ready ? " xp-ready" : ""}`}><span>{label}</span>{info.xp != null && info.next_level_xp != null &&
    <progress aria-label="升级经验进度" aria-valuetext={label} value={value} max={span}/>}</div>;
}

type FormProps = {
  person: Person; info: Progression; request?: CharacterRequest; unavailable?: string;
  submit: (command: CharacterCommand) => void; back: () => void;
};

function FormShell({title, person, back, children}: {title: string; person: Person; back: () => void; children: ReactNode}) {
  const area = useRef<HTMLDivElement>(null);
  const returnButton = useRef<HTMLButtonElement>(null);
  useEffect(() => {returnButton.current?.focus();}, []);
  return <div ref={area} className="progression-view" onKeyDown={event => {
    if (event.key === "Escape") {event.preventDefault(); event.stopPropagation(); back();}
    if (event.key !== "Tab") return;
    const candidates = area.current?.querySelectorAll<HTMLElement>('button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), summary');
    const focusable = candidates && [...candidates].filter(element => element.getClientRects().length);
    if (!focusable?.length) return;
    const first = focusable[0], last = focusable[focusable.length - 1];
    if (event.shiftKey && document.activeElement === first) {event.preventDefault(); last.focus();}
    else if (!event.shiftKey && document.activeElement === last) {event.preventDefault(); first.focus();}
  }}>
    <header className="progression-heading">
      <button className="progression-back" type="button" ref={returnButton} onClick={back}><ArrowLeft size={16}/>返回人物情报</button>
      <h2 id="dialog-title">{title}</h2><p>{[person.name, person.role].filter(Boolean).join(" · ")}</p>
    </header>
    {children}
  </div>;
}

function SubmitBar({label, valid, unavailable, request}: {label: string; valid: boolean; unavailable?: string; request?: CharacterRequest}) {
  const waiting = request?.status === "pending";
  return <footer className="progression-submit">
    {request?.status === "error" && <p className="progression-error" role="alert">{request.message}</p>}
    {unavailable && <p className="hint">{unavailable}</p>}
    <button className="primary" disabled={waiting || !valid || !!unavailable}>{waiting ? "正在保存…" : label}</button>
  </footer>;
}

const resourceNames: Record<string, string> = {
  max_inspiration: "诗人激励次数", inspiration_die: "诗人激励骰", max_action_surge: "动作如潮",
  max_second_wind: "回气", max_arcane_recovery: "奥术回想", max_indomitable: "不屈",
  inspiration_recharge: "诗人激励恢复", song_of_rest_die: "休憩曲骰", second_wind_bonus: "回气生命值加值",
  max_superiority_dice: "卓越骰数量", superiority_die: "卓越骰", maneuver_dc: "战技豁免 DC",
  arcane_recovery_levels: "奥术回想可恢复总环阶", max_channel_divinity: "引导神力", max_wild_shape: "荒野形态",
  wild_shape_unlimited: "荒野形态不限次数", max_lay_on_hands: "圣疗池", max_cleansing_touch: "净化之触",
};

function resourceDisplay(value: unknown) {
  if (value === "short_rest") return "短休";
  if (value === "long_rest") return "长休";
  if (typeof value === "boolean") return value ? "是" : "否";
  return String(value ?? "—");
}

function LevelPreview({person, info, mode, conIncrease, resourceValues}: {
  person: Person; info: Progression; mode: "fixed" | "roll"; conIncrease: number; resourceValues: Record<string, unknown>;
}) {
  const oldLevel = person.level ?? 1;
  const score = person.attributes?.CON ?? 10;
  const oldCon = info.con_modifier;
  const newCon = Math.floor((score + conIncrease - 10) / 2);
  const retroactive = oldLevel * (newCon - oldCon);
  const roll = mode === "fixed" ? info.fixed_hp : info.rolled_hp;
  const hpGain = Math.max(1, roll + newCon) + retroactive;
  const newMaxHp = person.max_hp == null ? undefined : person.max_hp + hpGain;
  const newHp = person.hp == null || newMaxHp == null ? undefined : Math.min(newMaxHp, person.hp + hpGain);
  const die = String(info.hit_die).replace(/^d/i, "");
  const currentDice = person.hit_dice ?? oldLevel;
  const maxDice = person.max_hit_dice ?? oldLevel;
  const nextDice = maxDice + 1;
  const rows: Array<[string, string]> = [
    ["等级", `${oldLevel} → ${info.next_level ?? "—"}`],
    ["熟练加值", `+${person.proficiency_bonus ?? 2} → +${info.next_proficiency_bonus}`],
    ["生命值 HP", `${person.hp ?? "—"}/${person.max_hp ?? "—"} → ${newHp ?? "—"}/${newMaxHp ?? "—"}（上限 +${hpGain}）`],
    [`生命骰 ${person.hit_die_type ?? `d${die}`}`, `${currentDice}/${maxDice} → ${currentDice + 1}/${nextDice}`],
    ["升级方式", info.xp_mode === "xp" ? "经验值" : "里程碑"],
  ];
  if (info.xp != null) rows.push(["经验值", xpLabel(info)]);
  if (info.xp != null && info.next_level_xp != null && info.following_level_xp !== undefined) {
    rows.push(["下一级经验门槛", `${info.next_level_xp} → ${info.following_level_xp ?? "已满级"}`]);
  }
  for (const {level, current, max} of spellSlots(person)) {
    const next = info.next_spell_slots?.[level - 1] ?? max;
    if (!next && !max) continue;
    const remaining = Math.min(next ?? 0, Math.max(0, (current ?? max ?? 0) + (next ?? 0) - (max ?? 0)));
    rows.push([`${level} 环法术位`, `${current ?? max ?? 0}/${max ?? 0} → ${remaining}/${next ?? 0}`]);
  }
  for (const [key, value] of Object.entries(info.next_resources ?? {})) {
    if (key === "hit_dice" || key === "max_hit_dice" || key.startsWith("spell_slots") || key.startsWith("max_spell_slots")) continue;
    rows.push([resourceNames[key] ?? key, `${resourceDisplay(resourceValues[key])} → ${resourceDisplay(value)}`]);
  }
  return <>
    <dl className="progression-grid">{rows.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
    <p className="hint">本级生命值取骰值 {roll} 加体质调整值 {newCon >= 0 ? `+${newCon}` : newCon}（至少 +1）。
      {retroactive !== 0 && `体质调整值 ${oldCon} → ${newCon}，前 ${oldLevel} 级各 +${newCon - oldCon}，追溯 +${retroactive} HP。`}</p>
  </>;
}

const emptySpell = (level: number): ProgressionSpell => ({name: "", level, ritual: false});
const named = (spell: ProgressionSpell) => ({...spell, name: spell.name.trim(), casting_time: spell.casting_time?.trim(),
  range: spell.range?.trim(), summary: spell.summary?.trim()});
function SpellFields({label, spell, max, change}: {label: string; spell: ProgressionSpell; max: number; change: (spell: ProgressionSpell) => void}) {
  return <><div className="learn-spell">
    <label>{label}<input value={spell.name} maxLength={80} onChange={event => change({...spell, name: event.target.value})}/></label>
    {max > 0 && <><label>环位<select value={spell.level} onChange={event => change({...spell, level: Number(event.target.value)})}>
      {rings.slice(0, max).map(level => <option key={level} value={level}>{level} 环</option>)}
    </select></label><label className="ritual-toggle"><input type="checkbox" checked={!!spell.ritual}
      onChange={event => change({...spell, ritual: event.target.checked})}/> 仪式</label></>}
  </div><details className="learn-spell-details"><summary>补充{label}细节</summary><div className="progression-fields">
    <label>施法时间<input value={spell.casting_time ?? ""} maxLength={80} onChange={event => change({...spell, casting_time: event.target.value})}/></label>
    <label>射程<input value={spell.range ?? ""} maxLength={80} onChange={event => change({...spell, range: event.target.value})}/></label>
    <label>简述<textarea rows={2} value={spell.summary ?? ""} maxLength={500} onChange={event => change({...spell, summary: event.target.value})}/></label>
  </div></details></>;
}

function AbilitySelect({label, selected, changed, disabled}: {
  label: string; selected: Ability | ""; changed: (value: Ability | "") => void; disabled: (ability: Ability) => boolean;
}) {
  return <label>{label}<select value={selected} onChange={event => changed(event.target.value as Ability | "")}>
    <option value="">选择属性</option>{abilities.map(ability => <option key={ability} value={ability} disabled={disabled(ability)}>{abilityNames[ability]}</option>)}
  </select></label>;
}

export function LevelUpForm({person, info: baseInfo, submit, request, unavailable, back, resourceValues}: FormProps & {resourceValues: Record<string, unknown>}) {
  const [mode, setMode] = useState<"fixed" | "roll">("fixed");
  const [asiMode, setAsiMode] = useState<"single" | "split" | "feat">("single");
  const [first, setFirst] = useState<Ability | "">("");
  const [second, setSecond] = useState<Ability | "">("");
  const [feat, setFeat] = useState({name: "", summary: ""});
  const [subclass, setSubclass] = useState("");
  const [customFeatures, changeCustomFeatures] = useState<Array<{name: string; summary: string}>>([]);
  const [expertise, setExpertise] = useState<string[]>([]);
  const [cantripDrafts, setCantripDrafts] = useState<Record<number, ProgressionSpell>>({});
  const [spellDrafts, setSpellDrafts] = useState<Record<number, ProgressionSpell>>({});
  const [oldSpell, setOldSpell] = useState("");
  const [replacement, setReplacement] = useState(emptySpell(1));
  const subclassPreview = baseInfo.subclass_previews?.[subclass.trim()];
  const info = {...baseInfo, ...subclassPreview, features: [...baseInfo.features, ...(subclassPreview?.features ?? [])]};
  const cantrips = Array.from({length: info.new_cantrip_count}, (_, index) => cantripDrafts[index] ?? emptySpell(0));
  const spells = Array.from({length: info.new_spell_count}, (_, index) => {
    const draft = spellDrafts[index] ?? emptySpell(1);
    return {...draft, level: Math.min(draft.level, info.max_spell_level)};
  });
  const increase = asiMode === "single" ? 2 : 1;
  const abilityIncreases: Partial<Record<Ability, number>> = {};
  if (info.asi && asiMode !== "feat" && first) abilityIncreases[first] = increase;
  if (info.asi && asiMode === "split" && second && second !== first) abilityIncreases[second] = 1;
  const fits = (ability: Ability, points: number) => (person.attributes?.[ability] ?? 10) + points <= 20;
  const asiValid = !info.asi || (asiMode === "feat" ? !!feat.name.trim() && !!feat.summary.trim()
    : !!first && fits(first, increase) && (asiMode !== "split" || (!!second && second !== first && fits(second, 1))));
  const newCantrips = cantrips.map(named).filter(spell => spell.name);
  const newSpells = spells.map(named).filter(spell => spell.name);
  const learned = [...newCantrips, ...newSpells, ...(oldSpell ? [named(replacement)] : [])];
  const known = new Set(person.existingSpellNames.map(name => name.toLowerCase()));
  const names = learned.map(spell => spell.name.toLowerCase());
  const spellsValid = names.every(name => name && !known.has(name)) && new Set(names).size === names.length;
  const valid = info.can_level_up && person.level != null && asiValid && spellsValid && expertise.length <= (info.expertise_count ?? 0)
    && customFeatures.every(feature => feature.name.trim() || !feature.summary.trim());
  const blocked = unavailable || (!info.can_level_up ? info.reason || "尚未达到升级条件。" : undefined);
  if (info.next_level == null) return <FormShell title="已满级" person={person} back={back}>
    <div className="progression-scroll"><p>{info.reason || "角色已达到最高等级。"}</p></div>
  </FormShell>;
  return <FormShell title={`升级到 ${info.next_level} 级`} person={person} back={back}>
    <form onSubmit={event => {
      event.preventDefault();
      if (!valid || blocked || request?.status === "pending" || person.level == null) return;
      submit({type: "level_up_character", character_id: person.id, expected_level: person.level, hp_mode: mode,
        ability_increases: Object.keys(abilityIncreases).length ? abilityIncreases : undefined,
        feat: info.asi && asiMode === "feat" ? {name: feat.name.trim(), summary: feat.summary.trim()} : undefined,
        subclass: subclass.trim() || undefined,
        custom_features: customFeatures.filter(feature => feature.name.trim()).map(feature => ({name: feature.name.trim(), summary: feature.summary.trim()})),
        expertise: expertise.length ? expertise : undefined, new_cantrips: newCantrips, new_spells: newSpells,
        replace_spell: oldSpell ? {old: oldSpell, new: named(replacement)} : undefined,
      });
    }}>
      <div className="progression-scroll">
        <section className="progression-block"><h3>升级预览</h3>
          <LevelPreview person={person} info={info} mode={mode} conIncrease={abilityIncreases.CON ?? 0} resourceValues={resourceValues}/>
          <div className="progression-choices" aria-label="生命值增长方式">
            <button type="button" aria-pressed={mode === "fixed"} onClick={() => setMode("fixed")}>平均值 {info.fixed_hp}</button>
            <button type="button" aria-pressed={mode === "roll"} onClick={() => setMode("roll")}><Dices size={15}/>掷骰{mode === "roll" ? ` · ${info.rolled_hp}` : ""}</button>
          </div>
        </section>
        {info.asi && <section className="progression-block"><h3>属性值提升或专长</h3>
          <div className="progression-choices" aria-label="成长选择">
            {([["single", "一项 +2"], ["split", "两项各 +1"], ["feat", "选择专长"]] as const).map(([value, label]) =>
              <button type="button" key={value} aria-pressed={asiMode === value} onClick={() => {setAsiMode(value); setFirst(""); setSecond("");}}>{label}</button>)}
          </div>
          {asiMode === "feat" ? <div className="progression-fields">
            <label>专长名称<input value={feat.name} maxLength={80} onChange={event => setFeat({...feat, name: event.target.value})}/></label>
            <label>专长效果<textarea rows={2} value={feat.summary} maxLength={500} onChange={event => setFeat({...feat, summary: event.target.value})}/></label>
          </div> : <div className="progression-fields">
            <AbilitySelect label={`第一项属性 +${increase}`} selected={first} changed={setFirst} disabled={ability => ability === second && asiMode === "split" || !fits(ability, increase)}/>
            {asiMode === "split" && <AbilitySelect label="第二项属性 +1" selected={second} changed={setSecond} disabled={ability => ability === first || !fits(ability, 1)}/>}
          </div>}
        </section>}
        {(info.next_level ?? 0) >= 3 && <section className="progression-block"><h3>职业特性</h3>
          {person.subclass && <p>{person.subclass}</p>}
          {!!info.features?.length && <ul>{info.features.map(feature => <li key={feature}>{feature}</li>)}</ul>}
          {!!info.subclass_options?.length && <><div className="progression-choices" aria-label="子职快捷选择">
            {info.subclass_options.map(option => <button type="button" key={option} aria-pressed={subclass === option} onClick={() => setSubclass(option)}>{option}</button>)}
          </div><label>子职（可自定义或留空）<input value={subclass} maxLength={80} onChange={event => setSubclass(event.target.value)}/></label></>}
          {!!info.expertise_count && <fieldset className="progression-options"><legend>专精 · {expertise.length} / {info.expertise_count}</legend>
            {info.expertise_options.map(option => <label key={option}><input type="checkbox" checked={expertise.includes(option)}
              disabled={!expertise.includes(option) && expertise.length >= info.expertise_count}
              onChange={event => setExpertise(event.target.checked ? [...expertise, option] : expertise.filter(name => name !== option))}/>{option}</label>)}
          </fieldset>}
          {customFeatures.map((feature, index) => <div className="progression-fields" key={index}>
            <label>特性名称<input value={feature.name} maxLength={80} onChange={event => changeCustomFeatures(items => items.map((item, i) => i === index ? {...item, name: event.target.value} : item))}/></label>
            <label>特性效果（可选）<textarea rows={2} value={feature.summary} maxLength={500} onChange={event => changeCustomFeatures(items => items.map((item, i) => i === index ? {...item, summary: event.target.value} : item))}/></label>
            <button type="button" onClick={() => changeCustomFeatures(items => items.filter((_, i) => i !== index))}>移除特性</button>
          </div>)}
          <button type="button" className="progression-add" disabled={customFeatures.length >= 12}
            onClick={() => changeCustomFeatures(items => [...items, {name: "", summary: ""}])}>添加自定义特性</button>
        </section>}
        {(!!cantrips.length || !!spells.length || info.can_replace_spell) && <section className="progression-block"><h3>习得法术</h3>
          {cantrips.map((spell, index) => <SpellFields key={`cantrip-${index}`} label={`新戏法 ${index + 1}`} spell={spell} max={0}
            change={value => setCantripDrafts(items => ({...items, [index]: value}))}/>)}
          {spells.map((spell, index) => <SpellFields key={`spell-${index}`} label={`新法术 ${index + 1}`} spell={spell} max={info.max_spell_level}
            change={value => setSpellDrafts(items => ({...items, [index]: value}))}/>)}
          {info.can_replace_spell && <label>替换已知法术（可选）<select value={oldSpell} onChange={event => setOldSpell(event.target.value)}>
            <option value="">保留已知法术</option>{person.knownSpells.map(name => <option key={name}>{name}</option>)}
          </select></label>}
          {!!oldSpell && <SpellFields label="替换为" spell={replacement} max={info.max_spell_level} change={setReplacement}/>}
          {!spellsValid && <p className="hint">请为替换的法术填写名称，并避免重复已知法术。</p>}
        </section>}
      </div>
      <SubmitBar label="确认升级" valid={valid} request={request} unavailable={blocked}/>
    </form>
  </FormShell>;
}

export function PreparationForm({person, info, request, unavailable, submit, back}: FormProps) {
  const spells = info.preparation_options ?? [];
  const limit = info.preparation_limit ?? 0;
  const allowed = new Set(spells.map(spell => spell.name));
  const baseline = (person.prepared_spells ?? []).filter(name => allowed.has(name));
  const [selected, setSelected] = useState<string[]>(baseline);
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState("all");
  const visible = spells.filter(spell => (filter === "all" || filter === "ritual" && spell.ritual
    || filter === "prepared" && selected.includes(spell.name) || filter === String(spell.level))
    && `${spell.name} ${spell.summary ?? ""}`.toLowerCase().includes(query.trim().toLowerCase()));
  const valid = person.level != null && selected.length <= limit && selected.every(name => allowed.has(name))
    && (selected.length !== baseline.length || selected.some(name => !baseline.includes(name)));
  return <FormShell title="准备法术" person={person} back={back}>
    <form onSubmit={event => {
      event.preventDefault();
      if (valid && !unavailable && request?.status !== "pending" && person.level != null) submit({type: "update_prepared_spells",
        character_id: person.id, expected_level: person.level, prepared_spells: selected});
    }}>
      <div className="progression-scroll">
        <section className="progression-block">
          <h3>已准备 {selected.length} / 上限 {limit}</h3>
          {selected.length >= limit && limit > 0 && <p className="hint" role="status">已达准备上限，取消一个法术后可改选。</p>}
          {info.preparation_formula && <p className="hint">{info.preparation_formula}</p>}
          {info.spellcasting_mode === "spellbook" && <p className="hint">法术书中的仪式法术可直接以仪式施放。勾选后也可照常施放，并计入准备上限。</p>}
          <div className="progression-fields">
            <label>搜索法术<input type="search" value={query} onChange={event => setQuery(event.target.value)}/></label>
            <label>筛选法术<select value={filter} onChange={event => setFilter(event.target.value)}>
              <option value="all">全部法术</option><option value="prepared">已选法术</option><option value="ritual">仪式法术</option>
              {[...new Set(spells.map(spell => spell.level))].sort((a, b) => a - b).map(level => <option key={level} value={level}>{level} 环</option>)}
            </select></label>
          </div>
          <fieldset className="progression-options preparation-list"><legend className="sr-only">可准备的法术</legend>
            {visible.map(spell => {
              const checked = selected.includes(spell.name);
              return <label key={spell.name}><input type="checkbox" checked={checked} disabled={!checked && selected.length >= limit}
                onChange={event => setSelected(event.target.checked ? [...selected, spell.name] : selected.filter(name => name !== spell.name))}/>
                <span><strong>{spell.name}</strong><small>{[`${spell.level} 环`, spell.ritual && "仪式", spell.casting_time, spell.range].filter(Boolean).join(" · ")}</small>
                  {spell.summary && <small>{spell.summary}</small>}</span></label>;
            })}
            {!visible.length && <p>没有符合条件的法术。</p>}
          </fieldset>
        </section>
      </div>
      <SubmitBar label="保存准备法术" valid={valid} unavailable={unavailable} request={request}/>
    </form>
  </FormShell>;
}

export function ProgressionButton({kind, open}: {kind: ProgressionView; open: () => void}) {
  return <button className="progression-entry" type="button" onClick={open}>
    {kind === "level" ? <ArrowUp size={16}/> : <BookOpen size={16}/>}{kind === "level" ? "升级" : "准备法术"}
  </button>;
}
