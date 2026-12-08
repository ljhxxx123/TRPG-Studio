export function partyArchive<T extends {id: string}>(party: T[], npcs: T[], accompanyingIds: string[]) {
  const accompanying = new Set(accompanyingIds);
  const people = new Map(npcs.map(person => [person.id.toLowerCase(), person]));
  const companions: T[] = [];
  for (const [index, member] of party.entries()) {
    const key = member.id.toLowerCase();
    if (index === 0 || accompanying.has(member.id)) {
      people.delete(key);
      if (index > 0) companions.push(member);
    } else {
      people.set(key, {...people.get(key), ...member});
    }
  }
  return {companions, people: [...people.values()]};
}
