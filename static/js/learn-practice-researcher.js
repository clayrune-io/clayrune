// The same fixed practice agent appears on the Bench and in persona pickers.
export const RESEARCHER = {
  scope: 'project', name: 'researcher', agent_name: 'Nora', avatar: 'fig:scholar',
  description: 'Researches questions and brings back sources. A practice agent.',
};
export const RESEARCHER_REF = RESEARCHER.scope + ':' + RESEARCHER.name;

// Older practice runs can still have this ref in their local records.
export const currentPracticeRef = (ref) => ref === 'project:guide' ? RESEARCHER_REF : ref;
