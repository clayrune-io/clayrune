// Lift one of the already eligible rows. The remaining rows retain their
// activity order, and equal timestamps retain their existing precedence.
export function pinNewestLeadChat(rows, leadKey, characterKey) {
  if (!leadKey) return rows;
  let newest = -1;
  for (const [index, row] of rows.entries()) {
    if (characterKey(row) === leadKey && (newest < 0 || (row.mtime || 0) > (rows[newest].mtime || 0))) {
      newest = index;
    }
  }
  if (newest <= 0) return rows;
  return [rows[newest], ...rows.slice(0, newest), ...rows.slice(newest + 1)];
}

export function railCharacterFromRef(key, characters) {
  const separator = key.indexOf(':');
  const scope = key.slice(0, separator);
  const name = key.slice(separator + 1);
  return characters.find(c => (c.scope || 'global') === scope && c.name === name)
    || { name, display_name: name, scope, deleted: true };
}
