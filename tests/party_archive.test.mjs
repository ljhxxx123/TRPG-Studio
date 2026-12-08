import assert from "node:assert/strict";
import test from "node:test";
import {partyArchive} from "../web/partyArchive.ts";

test("departed members keep one complete dossier and return to the companion list on reunion", () => {
  const leader = {id: "leader", name: "主角"};
  const guard = {id: "guard", name: "雇员", status: "留守", location: "货栈", hp: 12};
  const guest = {id: "guest", name: "访客"};
  const npcs = [leader, guest, {id: "GUARD", notes: "旧约定", location: "旧址"}];
  const party = [leader, guard, {id: "scout", name: "斥候", status: "分头行动"}];
  const away = partyArchive(party, npcs, []);
  assert.deepEqual(away.companions, []);
  assert.deepEqual(away.people, [guest, {...guard, notes: "旧约定"}, party[2]]);
  const reunited = partyArchive(party, npcs, ["guard"]);
  assert.deepEqual(reunited.companions, [guard]);
  assert.deepEqual(reunited.people, [guest, party[2]]);
  assert.equal(npcs[2].location, "旧址");
});
