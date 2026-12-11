import assert from "node:assert/strict";
import test from "node:test";
import {featSelection, filterFeats} from "../web/featSelection.ts";

const tide = {name: "潮声", aliases: ["Tide", "听潮"], prerequisite: "熟悉海港", summary: "听见浪花。",
  ability_options: ["CON", "WIS"]};
const known = {name: "警觉", aliases: ["Alert"], summary: "先攻加值", owned: true};
const options = [tide, known];
const draft = {kind: "catalog", name: tide.name, sourceId: "harbor"};
const choose = (value, scores = {}) => featSelection(options, "harbor", value, scores);

test("searches Chinese and English names, aliases, prerequisites and summaries", () => {
  for (const query of [" 潮声 ", "TIDE", "听潮", "海港", "浪花"]) assert.deepEqual(filterFeats(options, query), [tide]);
  assert.deepEqual(filterFeats(options, "not present"), []);
  assert.deepEqual(filterFeats(options, ""), options);
});

test("catalog mode requires a current, unowned selection and falls back for empty rulebooks", () => {
  assert.equal(choose().catalogMode, true);
  assert.equal(choose().submission, undefined);
  assert.equal(choose({...draft, name: known.name}).submission, undefined);
  assert.equal(choose({...draft, sourceId: "obsolete"}).submission, undefined);
  assert.equal(featSelection([], "empty", draft, {}).catalogMode, false);
});

test("only eligible +1 choices enter the preview and the catalog submission", () => {
  assert.deepEqual(choose(draft).eligible, ["CON", "WIS"]);
  assert.equal(choose(draft).submission, undefined);
  const selection = choose({...draft, ability: "CON"}, {CON: 13});
  assert.equal(selection.ability, "CON");
  assert.deepEqual(selection.submission, {from_catalog: true, ruleset_id: "harbor", name: "潮声", ability: "CON"});
  const capped = choose({...draft, ability: "CON"}, {CON: 20});
  assert.deepEqual(capped.eligible, ["WIS"]);
  assert.equal(capped.ability, "WIS");
  assert.equal(choose(draft, {CON: 20, WIS: 21}).submission, undefined);
  assert.equal(choose({...draft, ability: "DEX"}).submission, undefined);
});

test("custom edits preserve text, drop catalog bonuses, and reject learned aliases", () => {
  const custom = {kind: "custom", name: " 听潮 ", summary: " 房规 "};
  assert.deepEqual(choose(custom).submission, {name: "听潮", summary: "房规"});
  assert.equal(choose(custom).ability, undefined);
  assert.equal(choose({...custom, name: " ALERT "}).duplicate, true);
  assert.equal(choose({...custom, summary: " "}).submission, undefined);
  for (const learned of [["TIDE"], [{name: "旧名称", aliases: ["tide"]}]]) {
    assert.equal(featSelection([], "empty", {...custom, name: "Tide"}, {}, learned).submission, undefined);
  }
});
