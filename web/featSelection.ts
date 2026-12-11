import type {Ability} from "./Progression";

export type LearnedFeat = string | {name: string; summary?: string; aliases?: string[]; ability?: Ability};
export type CatalogFeat = {
  name: string; summary: string; aliases?: string[]; prerequisite?: string; ability_options?: Ability[]; owned?: boolean;
};
export type FeatDraft = {kind: "catalog"; name: string; sourceId?: string; ability?: Ability}
  | {kind: "custom"; name: string; summary: string};
export type FeatSubmission = {name: string; summary: string} | {name: string; from_catalog: true; ruleset_id?: string; ability?: Ability};

export function filterFeats(options: CatalogFeat[], query: string) {
  const search = query.trim().toLowerCase();
  return options.filter(feat => [feat.name, ...(feat.aliases ?? []), feat.prerequisite, feat.summary]
    .join(" ").toLowerCase().includes(search));
}

export function featSelection(options: CatalogFeat[], sourceId: string | undefined, draft: FeatDraft | undefined,
  scores: Partial<Record<Ability, number>>, learned: LearnedFeat[] = []) {
  const catalogMode = options.length > 0 && draft?.kind !== "custom";
  const entry = draft?.kind === "catalog" && draft.sourceId === sourceId
    ? options.find(feat => feat.name === draft.name) : undefined;
  const eligible = entry?.ability_options?.filter(code => (scores[code] ?? 10) < 20) ?? [];
  let submission: FeatSubmission | undefined;
  let ability: Ability | undefined;
  let duplicate = false;
  if (draft?.kind === "custom") {
    const name = draft.name.trim(), summary = draft.summary.trim();
    const matches = (alias: string) => alias.trim().toLowerCase() === name.toLowerCase();
    duplicate = options.some(feat => feat.owned && [feat.name, ...(feat.aliases ?? [])].some(matches))
      || learned.some(feat => (typeof feat === "string" ? [feat] : [feat.name, ...(feat.aliases ?? [])]).some(matches));
    if (name && summary && !duplicate) submission = {name, summary};
  } else if (entry && !entry.owned) {
    ability = draft?.ability && eligible.includes(draft.ability) ? draft.ability : eligible.length === 1 ? eligible[0] : undefined;
    if (!entry.ability_options?.length || ability) {
      submission = {from_catalog: true, ruleset_id: sourceId, name: entry.name, ...(ability && {ability})};
    }
  }
  return {catalogMode, entry, eligible, ability, duplicate, submission};
}
