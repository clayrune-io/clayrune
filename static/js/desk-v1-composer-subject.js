// A blank composer gains a stored subject only when a person sends or prepares a render.
export async function ensureSubject(draft) {
  const store = window.DeskV1Store;
  return window.deskV1QueuePiece(draft.id, async () => {
    const families = store.state().families;
    const existing = families.find((family) => family.id === draft.id);
    if (existing) return (draft.fam = existing);
    if (!draft.projectId) throw new Error('Choose a project for this post first.');
    const family = await store.api('POST', '/api/desk/pieces', {
      id: draft.id, kind: 'post', body: '', campaign_id: draft.campaignId, project_id: draft.projectId,
    });
    families.push(family);
    draft.fam = family;
    return family;
  });
}
