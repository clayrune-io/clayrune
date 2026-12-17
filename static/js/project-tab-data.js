export function loadProjectTabData(projectId, tab) {
  if (tab === 'backlog') return refreshProjectBacklog(projectId);
  if (tab === 'social') return refreshProjectSocialQueue(projectId);
  return undefined;
}
