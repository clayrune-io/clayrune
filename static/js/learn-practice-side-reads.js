// Empty project chrome in Learn. Match the live read contracts so the browser,
// quick replies and test-run poll can initialize without a real project.
export function practiceSideRead(path, params) {
  if (path === '/browser/status') return { sessions: [] };
  if (path === '/quick-replies') return { global: [], project: [], hidden: [] };
  if (path !== '/test-runs') return null;
  if (params.get('view') !== 'poll') return { runs: [] };

  // Practice has no runs, so this revision never changes.
  const revision = 'learn-empty';
  const page = { runs: [], flows: [], revision, page_size: 0 };
  return params.get('since') === revision ? { ...page, delta: true, removed_flows: [] } : page;
}
