// MC-1321. Existing launcher IDs are the IDs here too. A new root requires
// replacing an approved root and recording the decision in APP_LAYOUT_DESIGN.
// `phone` is a dashboard shortcut for a surface already in the desktop header.
export const destinations = [
  { id: 'dashboard', parent: null, section: 'main', label: 'Home', aliases: ['Dashboard'], icon: 'dashboard', opener: 'sidebarNav', args: ['dashboard'] },
  { id: 'inbox', parent: null, section: 'main', label: 'Inbox', aliases: ['Notifications'], icon: 'inbox', opener: 'openInboxSurface', phoneOpener: 'openInbox', modal: '__inbox' },
  { id: 'floor', parent: null, section: 'main', label: 'Agents', aliases: ['Floor', 'Bench'], icon: 'floor', opener: 'openFloor', modal: '__floor' },
  { id: 'work', parent: null, section: 'workspace', label: 'Work', aliases: [], icon: 'backlog', opener: 'openSideMenuDirectory', args: ['work'], modal: '__side_menu_work' },
  { id: 'social', parent: null, section: 'workspace', label: 'The Desk', aliases: ['Social', 'Publishing'], icon: 'globe', opener: 'openDesk', modal: '__desk' },
  { id: 'tools', parent: null, section: 'workspace', label: 'Tools', aliases: [], icon: 'skills', opener: 'openSideMenuDirectory', args: ['tools'], modal: '__side_menu_tools' },
  { id: 'settings', parent: null, section: 'bottom', label: 'Settings', aliases: ['You', 'Preferences'], icon: 'settings', opener: 'openSettings', modal: '__settings' },
  { id: 'learn', parent: null, section: 'shortcut', label: 'Learn', aliases: ['Learn with Claydo'], icon: 'learn', opener: 'openLearn', modal: '__learn' },

  { id: 'backlog', parent: 'work', section: 'Plan', label: 'Tasks', aliases: ['Backlog'], icon: 'backlog', opener: 'openAllBacklog', modal: '__all_backlog', hint: 'See the backlog across projects' },
  { id: 'scheduler', parent: 'work', section: 'Plan', label: 'Schedules', aliases: ['Automation', 'Open Scheduler', 'Scheduled Tasks', 'Work on a timer'], icon: 'automation', opener: 'openScheduler', modal: '__scheduler', hint: 'Set times for agents to work' },
  { id: 'calendar', parent: 'work', section: 'Plan', label: 'Run calendar', aliases: ['Calendar', 'Scheduled runs'], icon: 'calendar', opener: 'openSchedulerCalendar', modal: '__calendar', hint: 'See upcoming agent runs' },
  { id: 'history', parent: 'work', section: 'Monitor', label: 'Run history', aliases: ['History'], icon: 'history', opener: 'openHistory', modal: '__history', hint: 'Find earlier runs and transcripts' },
  { id: 'processes', parent: 'work', section: 'Monitor', label: 'Processes', aliases: ['Process Manager'], icon: 'processes', opener: 'openProcessManager', modal: '__processes', hint: 'See programs started by Clayrune' },
  { id: 'usage-report', parent: 'work', section: 'Monitor', label: 'Usage report', aliases: ['Usage breakdown'], icon: 'usage', opener: 'openUsageReport', modal: '__usage_report', hint: 'Compare use by project or agent' },

  { id: 'skills', parent: 'tools', section: 'Agent tools', label: 'Skills', aliases: ['Skills & MCP', 'Extensions'], icon: 'skills', opener: 'openAllSkills', modal: '__extensions', hint: 'Teach an agent a repeatable task' },
  { id: 'mcp', parent: 'tools', section: 'Agent tools', label: 'Connected tools', aliases: ['MCP', 'MCP servers'], icon: 'mcp', opener: 'openAllMCP', modal: '__extensions', hint: 'Manage MCP servers' },
  { id: 'personas', parent: 'tools', section: 'Agent tools', label: 'Personas', aliases: ['Agent personas'], icon: 'personas', opener: 'openAllPersonas', modal: '__extensions', hint: 'Choose how agents work and respond' },
  { id: 'shared-rules', parent: 'tools', section: 'Instructions', label: 'Shared rules', aliases: ['SHARED_RULES'], icon: 'rules', opener: 'openSharedRulesEditor', modal: '__shared_rules', hint: 'Set instructions for every project' },
  { id: 'secrets', parent: 'tools', section: 'Access', label: 'Passwords & keys', aliases: ['Vault', 'Secrets'], icon: 'secrets', opener: 'openSecretsVault', modal: '__secrets', hint: 'Manage saved logins in the Vault', gate: 'vault' },
  { id: 'media', parent: 'tools', section: 'Project files', label: 'Media', aliases: ['Media gallery'], icon: 'media', opener: 'openMediaSurface', args: [null], modal: '__media', hint: 'Find images, diagrams and videos' },

  { id: 'incognito', parent: 'dashboard', label: 'Incognito chat', aliases: ['Open Incognito', 'Scratch chat'], icon: 'incognito', opener: 'openIncognito' },
  { id: 'new', parent: 'dashboard', label: 'New project', aliases: ['Create project'], icon: 'plus', opener: 'openNewProjectForm', modal: '__new_project' },
  { id: 'import', parent: 'dashboard', label: 'Bring in projects', aliases: ['Import existing projects'], icon: 'download', opener: 'openClaudeImport', modal: '__claude_import', visibility: 'phone' },
  { id: 'usage', parent: 'dashboard', label: 'Usage & limits', aliases: ['System status', 'Subscription usage'], icon: 'usage', opener: 'openSystemUsage', modal: '__usage', visibility: 'phone' },
  { id: 'hivemind', parent: 'floor', label: 'Agent teams', aliases: ['Hivemind'], icon: 'hivemind', opener: 'openAllHiveminds', modal: '__all_hivemind' },
  { id: 'agent-defaults', parent: 'floor', label: 'Agent defaults', aliases: ['Floor defaults'], icon: 'settings', opener: 'openFloorPreferences', modal: '__floor_preferences' },
  { id: 'backup', parent: 'settings', label: 'Backup & restore', aliases: ['Backup', 'Restore', 'Import project archive'], icon: 'backup', opener: 'openBackupSurface', modal: '__backup', hint: 'Save a copy or import an archive', gate: 'archive confirmation' },
  { id: 'power', parent: 'settings', section: 'System', label: 'Power', aliases: ['Restart', 'Shut down'], icon: 'power', opener: 'openPowerDialog', modal: '__restart_confirm', gate: 'power confirmation' },
  { id: 'feedback', parent: 'settings', section: 'Help', label: 'Send feedback', aliases: ['Contact Clayrune'], icon: 'feedback', opener: 'openFeedbackModal', modal: '__feedback' },
];
