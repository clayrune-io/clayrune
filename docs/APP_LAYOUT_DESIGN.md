# Organizing Clayrune’s screens

**MC-1321 · Design for a decision · 29 December 2026 · baseline `a04e8b0a`**

**Choose A, the labeled sidebar.** Keep the project grid and the phone’s familiar shortcuts. Give each destination one owner. Put schedules beside tasks, passwords beside the tools agents can use, and recovery beside the settings that control it. A narrower menu alone will grow back.

| Compare the same fictional account | Desktop, 1440 px | Phone, 412 px | Local HTML |
|---|---|---|---|
| A · Navigate by task | [Home, Tools, Settings](app-layout/a-desktop.png) | [Menu, Home, Tools, Settings](app-layout/a-phone.png) | [Start at Home](app-layout/index.html#a/home) · [Open the drawer](app-layout/index.html#a/menu) · [Work](app-layout/index.html#a/work) |
| B · Navigate by scope | [Projects, All work, Settings](app-layout/b-desktop.png) | [Projects, All work, Settings](app-layout/b-phone.png) | [Start at Projects](app-layout/index.html#b/home) · [All work](app-layout/index.html#b/all) |

Open [the HTML](app-layout/index.html) locally in a checkout. Follow the links between the study frames. The other controls are pictures of proposed states. Each PNG stacks whole screens vertically, extending scrollable screens to show the last row. The study imports the real `app.css`, logo styling, Warm and Sunset variables, Settings list rows, waiting card, dashboard symbols and Claydo art. No requests to an installation. These are design alternatives, not changes to the app.

### What changes the decision

1. **The menus have drifted apart.** 23 fixed desktop entries, 9 under Advanced. The phone has 17 drawer rows and 5 dashboard shortcuts. Backup, Restore and Import project have no equivalent phone menu route. “Bring in your existing projects” imports folders, a different operation. “You” opens all Settings.
2. **A setting can target an invisible control.** Both widths hid the tab strip and showed Agent Log under the project dots even with the Agent Log visibility flag off. The CSS hides only the retired tab. Both widths also hide the old folder row with its changelog import. Changing labels alone leaves both defects.
3. **People must guess which scope a name means.** “Automation”, “Open Scheduler” and “Scheduled Tasks” reach the same manager. “Calendar” means either agent runs or Desk posts. “Search” finds project names and commands on desktop and text inside all chats on phone. Fixing scope and preserving the distinction between answering, reading updates and inspecting runs matters more than reaching a particular menu count.

## Two complete trees

The IDs below are a crosswalk to the inventory. Each row has **one parent per design**. Ranges are inclusive. Children listed in an inventory row belong to that row, including its conditional actions. Shortcuts open the same owner with scope, selection and return location attached. Group headings inside a page take zero clicks. `Project`, `Settings` and `The Desk` expand as specified below in both trees.

### A · Navigate by task

```text
Home                             G01
  Waiting on you and blockers    H01 H02
  Projects and filters           H03
    New project, folder import   G05 H04
    Project                      P01–P20 C01–C15
  Incognito chat                 G04
  Search chats                   H05
  Commands and window controls   H06 H07
  Status, notices and console    H08 H09 H10
  Ask Claydo                     H11
Inbox                            G02
Agents                           G03  (opens the Floor)
  Agent defaults                 H12
  Agent teams                    G12
Work
  Tasks                          G06
  Schedules, Run calendar        G08 G09
  Run history                    G10
  Processes, Usage report        G20 G16
The Desk                         G07 D01–D18
Tools
  Skills, Connected tools        G13 H13
  Personas, Shared rules         G17 G19
  Passwords & keys, Media        G14 G18
Settings                         G21 + shared Settings tree
```

Seven labels stay fixed. **Learn** is the single pinned help shortcut. Recent projects are data. The desktop sidebar opens labeled at roomy widths, collapses by choice and shows labels on focus as well as hover. Work and Tools each open a directory of six destinations. Agents lands on the Floor with **Agent teams** and **Agent defaults** alongside the Bench. It keeps the board useful for people who just want to see who is working.

On phones, **Menu** opens this same tree. The dashboard dock keeps **Inbox · Search · New project · Claydo · Settings**. New project is explicit. The project row opens Chats. Projects and threads still use a full screen with Back. A directory has a visible parent, and Back from a leaf returns to the open directory before returning home. No permanent dock under a composer. The phone gains the archive route through Settings and the same global Media picker as desktop.

**Cost.** The open rail occupies 238 px in the study. Tasks, schedules, run calendar and history each gain a directory click. Three phone tasks in the comparison gain a tap. An already expanded Advanced section currently saves another click for frequent desktop users. Keep search aliases and direct in-context links. Do not compensate by promoting every popular leaf back to the rail.

### B · Navigate by scope

```text
Projects                         G01
  Waiting on you and blockers    H01 H02
  Project directory and filters  H03
    New project, folder import   G05 H04
    Project                      P01–P20 C01–C15
  Incognito chat                 G04
  Commands and window controls   H06 H07
  Status, notices and console    H08 H09 H10
  Ask Claydo                     H11
All work
  Activity
    Inbox, Agents, Search chats  G02 G03 H05
      Agents > Agent defaults    H12
  Publishing and teams
    The Desk                     G07 D01–D18
    Agent teams, Media           G12 G18
  Planning
    Tasks, Schedules             G06 G08
    Run calendar                 G09
  Reports and programs
    Run history, Processes       G10 G20
    Usage report                 G16
Settings                         G21 + shared Settings tree
  Shared tools
    Skills, Connected tools      G13 H13
    Personas, Shared rules       G17 G19
  This installation
    Passwords & keys             G14
```

Three stable tabs across the top on desktop and at the bottom of the phone’s root screens. No drawer. The project directory offers **Chats**, **Tasks** and **Files** directly on each row. These are shortcuts to the selected project. All work is a full page. Its headings are visible together on desktop and stack on the phone. The header keeps the working count, a direct chat search affordance on phone and Claydo. The project drill-down still owns the whole phone screen.

**Cost.** More space for project content and identical tab order at both widths. Inbox, the Floor and the Desk now compete with nine other destinations on All work. The Settings index grows from nine rows in A to fourteen in B. Reading the room across projects becomes harder. This reopens the July desktop direction and changes the phone dock, tour targets, focus order and Back stack together. Prefer B only if project-first work and removing the phone drawer outweigh direct Inbox access.

### Shared subtrees and scope

```text
Project [named project]
  Chats                          P01 C01–C15
  Tasks                          P02
  Files                          P05
  Project menu
    Publishing queue             P03
    Past runs, Activity, Tests   P04 P07 P08
    Workflows                    P09
    Status and project color     P10 P11
    Project settings
      Profile and folder         P12 P20
      AI providers, Safety       P13 P14
      Engineering, Quick replies P15 P16
      Issue sync, Code sync      P17 P18
      Memory, Rules, Export      P19
      Delete project             P06

Settings
  Personal
    Your profile                 S01
    Appearance                   S11–S14
  Agents
    AI providers                 S02–S06
    Memory                       S07–S10
  This installation
    Devices & access             S15–S21
    Add-ons                      S22
    System                       S23 S24 S26–S29
      Power                      G22
    Backup & restore             G15 S25
  Help                           S30
    Learn, Send feedback         G11 G23
    Setup and tour               F01–F10
```

**Status and notices** belong in the header on both widths. The working count opens the worker list directly, with **Usage & limits** inside. At zero workers replace the count with **Usage & limits**. Preserve the optional desktop usage strip, sign-in notices and session console. The boards show the normal state with one worker.

**The Desk** opens Post calendar (D01). Its other destinations are Queues (D02–D04), New post and item editors (D05–D08), Campaigns (D09–D12), Studio (D13–D14), Connections (D15), Engagement (D16), agent conversation (D17) and window controls (D18). Keep these together inside the Desk. Filters, the drawer, item review and Back continue to operate on the selected calendar, month and campaign.

Project tabs become **Chats · Tasks · Files · Project menu**. Keep the menu button labeled with the project name for screen readers. The menu opens sections with visible headings and the destinations shown above. Project Media, Skills, Connected tools, Personas and Agent teams remain shortcuts into the corresponding global picker prefiltered to that project. A visible scope chip says “All projects” or gives the project name. It must be possible to go back to the same project and chat without clearing filters. A project’s actual task list and editing controls remain distinct from the cross-project overview.

**One editor per value and scope.** Display the inherited source beside a project override. Put global behavior under Agent defaults, vendor defaults under AI providers, a project’s overrides under Project settings, and one-chat choices in the composer or thread. Keep the existing precedence and effective-value calculation. A link such as “Change all agents’ quick replies” goes to its owner, never a second save form. Setup reuses those editors. In both designs Appearance opens directly on theme choices, with links to background, interface and visibility below. The other Settings categories retain their current sections except backup schedule/destination moving together, Help moving out of System and Power becoming the single System action. Keep existing security policy under System with a link from the Vault.

## Eight walks

Numbers are **desktop / phone** from a loaded dashboard, no open window, Advanced collapsed. Count activations, excluding scrolling, typing, hover and automatic transitions. A visible single-choice answer sends on selection. For creation tasks count to an empty usable composer or editor, before entering personal content, authorizing or saving. Theme includes selecting a different tone. Use a known project, visible old chat and an unlocked vault. Use a nonzero working count for agents. These are path lengths, not timings or usability-study results.

| Goal | Current path | A | B |
|---|---|---|---|
| Start a separate chat | Project → New conversation **2/2** | Project → New conversation **2/2** | Chats on project row → New conversation **2/2** |
| Answer a waiting question | Waiting on you → tap a visible answer **1/1** | Same **1/1** | Same **1/1** |
| Open an old chat | Project → saved row **2/2** | Same **2/2** | Chats on row → saved row **2/2** |
| Schedule work | (Phone Menu →) Automation → Add Schedule **2/3** | (Phone Menu →) Work → Schedules → Add schedule **3/4** | All work → Schedules → Add schedule **3/3** |
| Add a skill | Advanced or Menu → Skills & MCP → New Skill **3/3** | (Phone Menu →) Tools → Skills → New skill **3/4** | Settings → Skills → New skill **3/3** |
| Add a password | Advanced or Menu → Vault → Add secret, Login default **3/3** | (Phone Menu →) Tools → Passwords & keys → Add login **3/4** | Settings → Passwords & keys → Add login **3/3** |
| Change theme | Settings or You → Appearance → Theme & display → tone **4/4** | Settings → Appearance → tone **3/3** | Same **3/3** |
| See who is working | Working count → list **1/1** | Same **1/1** | Same **1/1** |
| **One of each, equal weights** | **18/19** | **18/21** | **18/18** |

If the desktop opens on an empty composer, starting there costs one. Choosing an explicit new chat is repeatable even if another thread is selected. Opening an old chat by a phrase with no known project is a different task. Today the phone offers Search → result (2), while desktop Ctrl/Cmd+K cannot search transcripts. Both designs add a labeled **Search chats** option to desktop commands, using the same scoped results and privacy exclusions. For a longer question, Answer here → choose → Submit takes at least three. A stale or absent card opens the source chat. No automatic approval. With zero workers the phone hides the count, so use Menu → Floor today, Menu → Agents in A, All work → Agents in B. For operating-system programs use Processes. A also keeps Inbox at **1/1** against B’s **2/2**, outside the eight-task sample.

**Why A despite B’s shorter phone total?** No frequency data justifies treating a password addition as frequent as reading Inbox. A preserves fast, visible access to people and messages, keeps setup shorter and fits the July desktop decision. To challenge that choice, give people both boards in alternating order. Ask them to find an archive import, an agent schedule, the post calendar and the setting for all agents’ replies without search. Record first choice, wrong turns and whether they can explain the scope before saving. Reconsider B if people repeatedly look for shared tools under Settings or skip the drawer.


## Current inventory and evidence

The reference point is the actual front end at the commit above. A local Chromium fixture served the checkout’s index, modules and styles from memory at `http://layout.test:5271/`, using the smoke static loader, two fictional project records, a waiting question, one worker, a saved conversation, a seeded thread, an empty Desk workspace and synthetic settings. Widths 1440 and 412, height 915. All unhandled requests were refused. No private installation data, credentials or live actions. Baseline captures stay out of version control. The four linked boards are separate fictional proposals.

- **Both**, **wide**, **phone** mean the named control or landing state was visible at both widths or the specified width, corroborated in code. **Code** means source only. **Shell** means the surrounding window rendered but some data failed to load. Unless explicitly identified, downstream actions, conditional rows and saves are code-only. No screen-only entries remain unidentified. Seeded screens verify the renderer, not a successful transaction.
- Read **desktop / phone** as activations from the dashboard to the named entry, with the same assumptions as the walks. `–` means no visible route found there. `+` after a count means additional choices depend on the item, provider or state. No cost for a heading or automatically visible section. A route to a dialog excludes pressing its destructive button. A single row can describe a family of controls shown together.
- **Rail** is the left sidebar. **Adv** is its collapsed Advanced group. **Menu** on the phone is the top-left button. **Dock** is the dashboard bar. **P** is the project opened from a tile or row (1). **Dots** is its menu (2). **More** below means Dots → Advanced (3). **Desk** starts at 1/2. **S** is Settings or You (1). Location keys are repository-relative at this revision. **I** = [static/index.html](../static/index.html), **CSS** = [static/css/app.css](../static/css/app.css). Other names are modules in [static/js](../static/js/) with `.js` implied. **R** = render-core, **C** = conversation, **M** = mobile, **Sdr** = settings-drill. In Desk rows prefix module names with `desk-v1-`.

### Global navigation

All 23 sidebar items in source order. [Dispatcher](../static/index.html#L1807) and [phone drawer](../static/index.html#L932). Advanced and recent projects are not counted as fixed destinations. The phone drawer’s **Usage & limits** row corresponds to the desktop status pill (H08).

| ID and purpose | Desktop today | Phone today | D/P | Evidence and location |
|---|---|---|---|---|
| G01 Dashboard, return to projects | Rail, minimizes open windows | Menu → Dashboard, closes project windows | 0/0 already here, return 1/2 | Both I576,939,1807 |
| G02 Inbox, read notifications, search updates, mark read, open chat | Rail, Conversation or Sender grouping | Dock Inbox, single list | 1/1 | Both I580,885 M751,801,916,998,1041 |
| G03 Floor, see people working and open a chat, name figures, hire or edit on Bench, inspect quiet projects | Rail | Menu → Floor | 1/2 | Both I584,942 floor:34,199,618,793,888 |
| G04 Incognito, start a separate scratch chat | Rail | Menu → Incognito | 1/2 | Both entry I588,987,1765. Separate from C06 |
| G05 New Project, name, ID, domain, main agent, optional folder | Rail or grid toolbar | Dock New | 1/1 | Both I592,772,891 project-forms:512–587 |
| G06 Backlog, find tasks across projects by status, priority and ticket | Rail | Menu → Backlog | 1/2 | Both I598,951 cross-backlog:33 |
| G07 The Desk, manage public work | Rail | Menu → The Desk | 1/2 | Both I602,954 desk-v1-shell:411 |
| G08 Automation, timetable, pause all, stewards and steward roles, run now, edit, enable, delete, inspect runs | Rail | Menu → Automation | 1/2, Add Schedule 2/3 | Both including editor I606,960 scheduler:60,117,275,306,513,713 steward:15 steward-role-editor:74 |
| G09 Calendar, inspect agent runs by day, three days, week or month, Manage, detail, run, edit or schedule by slot | Rail or G08 → Calendar | Menu → Calendar or G08 → Calendar | 1/2 direct | Both I610,963 schedule-calendar:622–765,793,962 |
| G10 History, all/manual/scheduled/team runs over 24 hours, 7 or 30 days | Rail | Menu → History | 1/2 | Both I614,966,1820 |
| G11 Learn, practice with Claydo in the sandbox | Rail | Menu → Learn | 1/2, lesson Start +1 | Both I618,969 learn-lessons/registry:1 |
| G12 Hivemind, team runs, start, filter, inspect workers and history | Adv → Hivemind | Menu → Hivemind | 2/2 | Both I627,957 cross-hivemind:22,28 hivemind:211,471 |
| G13 Skills & MCP, manage playbooks by scope, search, archive and import from text, folder, Git or catalog | Adv → Skills & MCP | Menu → Skills & MCP | 2/2, New Skill 3/3 | Both including editor I631,945 skills-panel:46–88,1196–1611 |
| G14 Vault, add a login/key/token, manage scope and unattended use, lock, passphrase, audit, authenticator and browser accounts | Adv → Vault | Menu → Vault | 2/2, Add secret 3/3 | Both editor, browser account data unavailable I635,948 secrets-panel:71–106,196,695,733–930 |
| G15 Backup & Restore, create or cancel backup, restore installation, preview project archive, resolve folder and schedule conflicts, apply | Adv → Backup → Backup / Restore / Import project | No drawer or Settings link to these tabs | 2 or 3/– | Wide I639 backup-panel:41–64,314,580,694–890. S25 is scheduling only |
| G16 Usage report, compare consumption and spend by project, agent, trigger, model or vendor | Adv → Usage report | Menu → Usage report | 2/2 | Shell both, data unavailable I643,983 system-status:1188 |
| G17 Personas, reusable instructions by scope | Adv → Personas | Menu → Skills & MCP → Personas | 2/3 | Wide landing, both tab I647 skills-panel:68,98 |
| G18 Media, pick a project and browse diagrams, images or video | Adv → Media | P → Dots → Media | 2/3 | Wide landing, both project entry I651 R727 media:28,90 |
| G19 Shared Rules, edit baseline instructions | Adv → Shared Rules | Menu → Shared Rules | 2/2 | Both editor, content unverified I655,972 |
| G20 Processes, tracked programs, refresh, stop or clean up orphans | Adv → Processes | Menu → Processes | 2/2 | Both, empty list I659,975 process-manager:64,110,123 |
| G21 Settings, search options and edit preferences | Rail | Dock You | 1/1 | Both I666,897 Sdr219,427 |
| G22 Power, restart or shut down the server | Rail or S → System → Server → Restart / shut down | You → System → Server → Restart / shut down | 1/4 | Wide entry, phone code I670 Sdr771 update-power:426 |
| G23 Send feedback, contact the product team | Rail footer | Menu footer | 1/2 | Both entry I679,992 |

### Dashboard, global shortcuts and secondary surfaces

There is **no global More sheet** in this build. The five dock items are G02, H05, G05, H11 and G21. The drawer is separate. The project dots, chat row dots, mobile conversation options and the Desk post actions menu each have their own job. See I884–899, M1167–1186,1315–1345.

| ID and purpose | Desktop / phone path from home | D/P | Evidence and location |
|---|---|---|---|
| H01 Waiting on you, questions, plans, stuck work, software approvals, browser sign-in and expired login | Above project tiles / above conversation-style rows. Tap chip, Review or Unblock. Go to corresponding session or owner | 0/0 visible, act 1/1 | Both chips M633–694 feed:26 answer-in-place:160–198,298 |
| H02 Beacon, inspect blockers, refresh summary, open project | Desktop strip hidden / blocked-count badge when present | –/1 | Code I725,750 CSS6448 beacon:139,252,341 |
| H03 Projects, open, reorder, filter and change presentation | Grid/List, filters, domain, density, recent projects / status pills including Needs you, Unread and Working, then row | 0/0 visible, project 1/1 | Both I753–778 R395 M524–543,692. Wide-only toolbar |
| H04 Import existing folders from Claude Code or Codex | New Project → Bring in your existing projects / New → same link | 2/2 | Both link project-forms:536 claude-import:228 |
| H05 Cross-project transcript search, open saved result | No equivalent in command palette / Dock Search → result | –/1, result 2 | Phone result I888 M1077–1126 |
| H06 Command palette, project names, creation, Incognito, Scheduler, Settings, rules, processes, minimize all, tour, Learn and view commands | Header search or Ctrl/Cmd+K / no touch equivalent | 1/– | Wide I695,2579 modal-manager:1023–1082. Toggle Feed still listed, CSS6520 hides it |
| H07 Window arrangement, tile, drag, resize, minimize, restore, maximize or close | Header tiling, window controls, tray / Back or close | 1/– for tiling, project controls 2/2 | Both project chrome I709,822 R692–710 M1215–1245 |
| H08 Usage & limits, service health and allowance | Header status pill, optional bottom usage strip / Menu → Usage & limits | 1/2 | Both entry I705,810,980 system-status:1130. Separate from G16 |
| H09 Working count and agent console, inspect worker list, session output and stop | Bottom count, console when history exists / top count above zero, no console | 1/1 count, console 1/– | Both count, wide console I793 working-now:14,46,194 agent-console:27–99 CSS2450 |
| H10 Sign-in and service notices, refresh, live indicator, update prompts | Conditional dashboard banner, authenticate, recheck or dismiss / shared banner where displayed | 0/0 when present, controls 1/1 | Code I718–735 provider-auth:87. Hidden schedule strip retained as a G08 shortcut only, schedule-banner:23 CSS6448 |
| H11 Ask Claydo, get help | Floating button / Dock Claydo | 1/1 | Both entry I840,894 claydo:260 |
| H12 Floor defaults, default name/face, turns, permissions, unattended browser, test progress/verdict/retention, brief replies, emoji, quick replies | Floor → Floor defaults / Menu → Floor → Floor defaults | 2/3 | Both entry floor-preferences:5–22,47–57 |
| H13 MCP servers, manage connected tools by scope | G13 → MCP / same | 3/3 | Both tab skills-panel:65–68 |

### Settings in full

[Category definitions](../static/js/settings-drill.js#L23), [drill logic](../static/js/settings-drill.js#L130) and [moved-setting links](../static/js/settings-ownership.js#L71). Start with **S** on either device. The search field is present at 1/1. It can hand off to profile, Floor defaults, providers, scheduler and security. Every category opens in 2/2. At both widths I saw the profile, all six categories, the section lists below and the Theme controls. Other individual values are from markup and source. Provider, account, device and permission state can change the contents.

| ID | S → category → section, both widths | What is there | D/P | Source |
|---|---|---|---|---|
| S01 | Profile card | Name, time zone | 2/2 | Sdr431 floor-preferences:18 |
| S02 | Providers → Connections | Vendor install, sign-in, status, updates, default provider, model, effort, role-specific background models, credits where supported | 3/3, expand vendor +1 | Sdr449 provider-settings:34 engine-preferences:138–181 |
| S03 | Providers → Advanced | Desk research, dispatch, edit actions, model tier and engine fallback order, task routing, streaming, remote control and channels under CLI integration | 3/3, disclosure +1 | settings-ownership:43–70 Sdr406 |
| S04 | Providers → Unattended retry waits | Retry limit, usage wait and recheck interval, fresh prompt on resume | 3/3 | Sdr453 |
| S05 | Providers → Plan stall guard | Re-prompt a stalled planner | 3/3 | Sdr454 |
| S06 | Providers → Per-character rollover limits | When each agent starts fresh context | 3/3 | Sdr455 |
| S07 | Memory → Auto-condense | Enable and set size threshold | 3/3 | Sdr461 |
| S08 | Memory → Tuning | Choose the condensing executor | 3/3 | Sdr473 |
| S09 | Memory → Retrieval | Snippet count, linked notes, notes at close, declined ideas | 3/3 | Sdr482–504 |
| S10 | Memory → Learning | Exploration readback and quantity | 3/3 | Sdr508 |
| S11 | Appearance → Theme & display | Tone, accent, density, writing style, windows/pages, replies, usage strip | 3/3, choose tone 4/4 | Sdr526–579 |
| S12 | Appearance → Background | Default, solid, gallery or image, dim, crop and frame | 3/3 | Sdr581–634 |
| S13 | Appearance → Interface | Live activity and Enter key behavior | 3/3 | Sdr636 settings-ownership:36 |
| S14 | Appearance → Feature visibility | Tokens, tool lines, GitHub badges, Agent Log, Memory & Rules | 3/3 | Sdr649 I1108–1130 CSS8847–53 |
| S15 | Connectivity → Network access | Set or change dashboard passcode and manage local access | 3/3 | Sdr666 settings-sections:49–82 |
| S16 | Connectivity → Remote Access | Availability, provider, link, pause, resume, disconnect, name sessions, clean up unnamed sessions and sign out where supported. Fixture showed Coming soon | 3/3 | settings-sections:240–377,1068,1159–1267 |
| S17 | Connectivity → Push Notifications | Enable on supported devices, test, control notification previews, remove subscriptions | 3/3 | settings-sections:480–602,666 |
| S18 | Connectivity → Pair Mobile App | Connect a phone, manage paired devices | 3/3 | Sdr672 mobile-pairing:11 |
| S19 | Connectivity → Passkeys | Manage sign-in keys on supported devices | 3/3 | Sdr674 |
| S20 | Connectivity → Agent mail | Inspect status, enroll an owner mailbox, verify and enable where eligible | 3/3 | Sdr676 agent-mail-status:24 agent-mail-setup:49–76 |
| S21 | Connectivity → Agent mail deployment | Set service origin and root public key with passcode confirmation where supported | 3/3 | Sdr677 agent-mail-deployment:22–51 |
| S22 | Add-ons | Review requests, install, use existing software, decline or remove with human approval. Single section opens directly | 2/2 | Shell both Sdr680–687 addons-panel:104–136,221 |
| S23 | System → Runtime and availability | Keep awake, sticky settings, separate copies for extra agents | 3/3 | Sdr689 settings-ownership:13 |
| S24 | System → Paths & Server | Project base, automatic workspace, rules path, port, delegation payload warning | 3/3 | Sdr693–714 |
| S25 | System → Paths & Server | Backup destination, schedule, retention, status | 3/3 | Sdr715–740,873 |
| S26 | System → Security | Unattended sandbox, Vault idle lock and restart behavior, mask secrets in browser reads | 3/3 | Sdr742–767 settings-ownership:29 |
| S27 | System → Server | Power link G22, background job limit and software update | 3/3 | Sdr769–794 |
| S28 | System → Update check | Daily install count and update notification choice | 3/3 | Sdr796 settings-update-ping:1 |
| S29 | System → Installed App | Install state, service worker, manifest, last update, force update and reinstall | 3/3 | Sdr798 settings-sections:749 |
| S30 | System → Help | Tour and first-run setup again. Desktop ? also opens tour or setup | 3/3, launch 4/4 | Sdr801–810 I720 first-run:1127 |


### Project window, project menu and chat

Both widths showed the project menu, its expanded Advanced group, the three conversation views and a seeded thread. At 1440 the desktop uses the same menu as the phone. The legacy tab bar exists in the DOM but is hidden by CSS2489,2533. The menu is built separately at R710–900 and switched by agent-console:511–520. A project name is editable in the header. The visible Edit Profile dialog contains the folder control. The old path row is hidden on both widths.

| ID | Current entry and purpose | Desktop / phone path | D/P | Evidence and location |
|---|---|---|---|---|
| P01 | Agent, open this project’s chats | P on both, or Dots → Agent from another tab | 1/1, return via menu 3/3 from home | Both R710,1031 C961 |
| P02 | Backlog, search, sort, add, accept proposals, edit, prioritize, link, attach, manage notes, send, complete, undo or delete | Dots → Backlog on both | 3/3 | Both entry R446–513,714,950–1007 |
| P03 | Social, see pending, decided or all items for this project. Link to the Desk | Dots → Social on both | 3/3 | Both entry R717,1008–1030 |
| P04 | Agent Log, find or continue past work, read delivery recovery, page or retry | Dots → Agent Log on both | 3/3 | Both entry R720 agent-log:31,56,109–176 |
| P05 | Documents, search plans and documents, toggle All agent files, open, download or follow source chat | Dots → Documents on both | 3/3 | Both entry R724,1037 documents-view:75–130 |
| P06 | Delete Project, destructive confirmation | Dots → Delete Project on both | 3/3 | Both entry R895–900 |
| P07 | Activity, search project event timeline | Dots → Activity on both | 3/3 | Both entry R730,1055 |
| P08 | Test runs, inspect current and recent scripts when reporting is available | Dots → Test runs on both | 3/3 when available | Code R732,940 project-test-runs:81–93,157. Absent in fixture |
| P09 | Workflows, open saved flows, edit steps on canvas, run, inspect and approve steps | Dots → Workflows on both | 3/3, builder +1 | Both entry R733,1070 workflow-builder:5–23 workflow-run-panel:152 |
| P10 | Change Status, active, waiting, blocked or parked | Dots → Change Status on both | 3/3, set +1 | Both entry R736–753 |
| P11 | Appearance, project color, domain, create or recolor domain | Dots → Appearance on both | 3/3 | Both entry R754–795 |
| P12 | Edit Profile, emoji, folder, default agent type, backlog prefix, description, generate summary, lead check-in interval, hours and channel | Dots → Edit Profile on both | 3/3, Browse +1 | Both entry modal-manager:768–838 lead-checkin-settings:6 |
| P13 | Providers, project default, model and effort overrides, inheritance, process lifetime | Dots → Providers on both | 3/3 | Both entry modal-manager:939 engine-preferences:138,259 |
| P14 | Safety, review and cold review, verification commands and timeout, separate copy, target branch and shared paths | Dots → Safety on both | 3/3 | Both entry project-safety-settings:91–118 |
| P15 | Engineering practices, choose checks for agent changes | Dots → Engineering practices on both | 3/3 | Both entry R800–808 dev-harness-panel:42 |
| P16 | Quick replies, add local replies or hide global ones | Dots → Quick replies on both | 3/3 | Both entry R807–812 quick-replies:187 |
| P17 | GitHub Sync, connect repository, sync issues, disconnect | More → GitHub Sync on both | 4/4 | Both entry R814–846 |
| P18 | Code Sync, enable, sync, inspect incoming code, disable | More → Code Sync on both | 4/4 | Both entry R847–871 |
| P19 | Memory (working state, positions and notes), Rules (project instructions), Export (project archive) | More → respective item on both | 4/4 each | Both entries R872–894 agent-console:256,319,450 backup-panel:1084. Explicitly hiding Memory also hides Rules |
| P20 | Rename in header, choose folder, import from changelog | P → name field, or P12 → folder. Legacy Import has no visible route at either tested width | 2/2 name, 3/3 folder, –/– Import | Both name and absence R901–919 CSS2482,2529 project-forms:253. Preserve Import under Profile |

**Project links to global owners.** Dots → Media 3/3 (G18). More → Skills, MCP servers, Personas or Hiveminds 4/4 each (G13, H13, G17, G12). All five entries seen at both widths. R727,879–894. On especially wide panels the Surfaces cards also link to tasks, documents, workflows, activity, log and media at 2/– (code, C914–954). A duplicative entry is a useful shortcut if it carries the project scope.

| ID | Current chat control and purpose | Desktop / phone from P | D/P total | Evidence and location |
|---|---|---|---|---|
| C01 | Chats and search, open a saved or live thread, show hidden rows | Rail / list, choose row | 1/1 list, 2/2 thread | Both C1039–59,1923–45,2767–2811,3705 |
| C02 | Topics, build or refresh a digest and reopen a conversation. Full board can mark done, archive, reopen and propose backlog closures | Topics on both, board button in desktop rail | 2/2, board 3/– | Both entry, board code C1935,3223,3332–3430 |
| C03 | Channel, find people who worked here, expand their chats, start another or remove from project | Channel → person on both | 2/2, person 3/3 | Both entry C1045,2984–3115 |
| C04 | Row controls, hide or restore row, memory menu to forget or retain, pin or close where session tabs appear | Row × or … on both, session controls where shown | 2/2 row action | Both row C1094,2154,2720–48 conversation-forget:167,194 |
| C05 | New conversation, choose agent, create persona or use starter, including Brainstorm | New conversation above rail / bottom of list | 2/2, choose +1 | Both entry, wide composer C148,878,1059,1251,1923 |
| C06 | New chat options, provider, model, persona and project Incognito | Inline controls / Change opens Conversation options | 2/3 to see options | Wide, phone code C692–748,1221. Project off-record chat can be reopened, C2715 |
| C07 | Compose or follow up, attach, paste, photo, emoji, dictate, quick replies, send, stop, retry or start fresh | Composer on new screen or in open thread on both | 2/2 visible, action +1 | Both C1221–73,1655–1732 composer-extras:777 |
| C08 | Switch the model for this chat, inspect provider options | Thread → Model / expand header → Model | 3/4 | Both header controls chat-engine-menu:28,148 mobile-chat-header:85,172 |
| C09 | Find text inside this conversation | Thread → Find / expand header → Find | 3/4 | Both C1863 chat-search:76 |
| C10 | Browser pane, tabs, saved profiles, session grants, read and operate controls | Thread → Browser / expand header → Browser, then session menu | 3/4, menu +1 | Both entry C1865 browser-pane:302,1784,1871–1910 |
| C11 | Pop Out, compare beside this chat, select another project’s conversation, resize panes | Thread → Pop Out or split picker / no matching window controls | 3/–, pick +1 | Wide C1864,1924,1945,2764,4251 CSS2507–18 |
| C12 | Reply to questions and review or approve the current plan. Older plan and file links open readers | Thread with card → choice or viewer on both | 3/3 first action | Code C1564,1764,5227–5284 project-forms:341,442. Dashboard shortcut H01 |
| C13 | Message actions, brainstorm from a prompt, send a waiting message to a new chat, follow the result, load earlier lines | Thread → eligible message control on both | 3/3 | Code C901,1603,1643 split-send:58 |
| C14 | Follow a file, image, diagram, media, terminal or report link. Inspect recovery notices and delivery status | Thread → rendered attachment or notice on both | 3/3 where offered | Code C1874 terminal:17 report-waiting:39 agent-log:56 |
| C15 | Session navigation, switch or close chat, view helpers, open team dashboard | Rail or thread → worker controls / list or Back. Dashboard shortcut is desktop only | 2/2 sibling from list, team 3/– | Code C789,1095,1866,1874 CSS2516. Global team manager G12 |

### Inside the Desk

At both widths the empty workspace opened on **Week**. On the phone the filter controls collapse and the unscheduled tray opens as a sheet. The old Desk phone sketch’s default agenda and promote box are not the observed entry screen. The shell’s [route table](../static/js/desk-v1-shell.js#L17) and [calendar](../static/js/desk-v1-calendar-home.js#L73) take precedence over the sketch. Counts assume an eligible item already exists when required.

| ID | What a person can do | Route after entering Desk, desktop / phone | D/P total | Evidence and module |
|---|---|---|---|---|
| D01 | Post calendar, change date range, Today, Week, Month or List. Filter by campaign or account | Landing / landing, phone Filters for choices | 1/2, view 2/3 | Both calendar-home:73–94,255–295 |
| D02 | To review, inspect proofs and versions, single or batch approval, revisit outcome. Publishing tasks appears when applicable | To review or Publishing tasks on both | 2/3, Review +1 | Both To review entry, tasks code calendar-home:74–79 review-queue:119,222,262,313 |
| D03 | Time passed and Archived, revisit missed posts or restore archived and skipped posts | Choose queue on both | 2/3 | Both entries calendar-home:78,129,142 post-actions:123 |
| D04 | Unscheduled, group by campaign, edit or place a post | Open tray already visible / Unscheduled → Open | 1/3, choose +1 | Both calendar-home-tray:18–33,63–74 |
| D05 | New post, choose project or campaign and post, article, video or image. Hold a time where offered | New post or add on day / New post | 2/3, kind 3/4 | Both entry new-post-menu:5–49 calendar-intake:3 |
| D06 | Post editor, text, accounts, schedule, versions and attached assets. Open piece for other formats | Select visible post on both | 2/3, further choices vary | Code calendar-home:210–222 post-actions:17 shell:344 |
| D07 | Preview, duplicate, skip, archive, restore, delete, date/time, copy, unschedule or edit | Post actions → item on both. Availability depends on state | 2/3 menu, item +1 | Code post-actions:81–134 calendar-detail:12–33 |
| D08 | Full review, edit, comment, proof and approval, report Did not post where offered | To review → Review on both | 3/4 | Code review-queue:313–327 review:353,532,1272,1498 |
| D09 | Campaign table and Desk project page, campaign status and progress | Campaign table → project on both | 2/3, project 3/4 | Both table entry home:534–554 project:47 shell:203–215 |
| D10 | Create campaign or open existing drawer, name, dates, counts, focus calendar | Campaign arrow or New campaign / Filters → arrow or New campaign | 2/4 | Wide entry, phone Filters calendar-home:65,84,183–188 campaign-drawer:97–115 |
| D11 | Brief and agent, Goal, Campaign accounts, Limits, Autopilot, keep-ready controls, Log, lifecycle including pause, resume, archive and restore | D10 → section action on both | 3/5, visible summary 2/4 | Code campaign-drawer:11,114–126 campaign:77–92,343 autopilot:309–330 |
| D12 | Manual agent listings checklist | D10 → Campaign accounts → Open agent listings | 4/6 | Code where:212 agent-channel-entry:19–23 |
| D13 | Studio, material library, recent items, capture or create image, article or video | Studio → library item or new tile on both | 2/3, item 3/4 | Both entry studio:80,195–216,258 |
| D14 | Edit a Studio item, storyboard, scenes, preview, render and export. Video posts link back to Studio | Studio → new video or saved video on both | 3/4, controls +1 | Code shell:49–67,131–139 studio:523,1503 video-open:1 |
| D15 | Connections, add service, choose account or production engine, configure, check or repair | Connections → service on both, Connect shortcut when empty | 2/3, service 3/4 | Both entry connections:158–231 connect-wizard:47 |
| D16 | Engagement, filter audience conversations, inspect a thread and respond where supported | Engagement → thread on both | 2/3, thread 3/4 | Both entry engagement:41–78 shell:139 |
| D17 | Ask Desk agent, suggestions, campaign context and conversation | Header chat or suggestion action on both | 2/3 | Both entry calendar-home:93,189 shell:285 campaign:453 |
| D18 | Undo, previous Desk page, close, window size | Title bar on both, maximize on desktop, Back on phone | 2/3 at root | Both shell:186,217–227,369,430 M1238 |

### First run and returning to setup

The first screen rendered as **Step 1 of 9** on both widths. The remaining steps are source-traced. Fresh launch has no dashboard click. For a repeatable count from the dashboard use **Settings or You → System → Help → First-run setup**, then the shortest path with a ready provider, accepting no optional extras. Rerun forces the regular steps. If eligible for agent mail, add one tap from F04 onward for **No thanks** at F10. Installing, signing in, confirming unavailable providers or revealing phone setup adds actions. Actual first run may skip an already satisfied connection, empty import or completed tour. These are views of the same settings and import routines.

| ID | Current step and purpose | Next from previous step, both | D/P rerun | Evidence and location |
|---|---|---|---|---|
| F01 | Welcome | Open setup | 4/4 | Both first-run:53,828,981 |
| F02 | Select providers, install, sign in, default and model tier | Get started | 5/5 | Code first-run:60–127,538–631 |
| F03 | Daily update check and install count disclosure | Next | 6/6 | Code setup-update-ping-step:39 first-run:1078 |
| F10 | Agent mail (optional), start owner enrollment or decline without sending anything. Only when eligible, even on rerun | Next from F03 | 7/7 if present | Code first-run:129 agent-mail-setup:49–76,145–152 |
| F04 | Theme, accent, bubbles or flow | Next | 7/7 | Code first-run:131,218 |
| F05 | Phone access, optional Set it up and host passcode control | Next | 8/8 | Code first-run:137,259 |
| F06 | Simple or Power user, choose visibility individually | Not now at phone step | 9/9 | Code first-run:149,280,1046 |
| F07 | Backup destination, timing or backup now | Next | 10/10 | Code first-run:155,318,416 |
| F08 | Import existing project folders | Next | 11/11 | Code first-run:183 claude-import:228 |
| F09 | Tour offer, start or finish | Next | 12/12, action +1 | Code first-run:193,1022,1116 walkthrough:55–81 |


## Conflicts to resolve without losing a feature

| Current mismatch | What to do in either design |
|---|---|
| G05 and P12 call the very same value “Main agent” and “Default agent type” (project-form-main-agent:3–6). G17 is a reusable prompt. Floor figures are people working now. | Use **Main agent** for the project choice. Use **Personas** for reusable instructions and **Agents** for the Floor. Explain the continuing main chat beside the picker. |
| G08, G09, the palette, Settings search and the timer lesson use Automation, Scheduler, Manage, Work on a timer and Scheduled Tasks. Agent calendars and post calendars both say Calendar. | Use **Schedules**, **Run calendar** and **Post calendar**. Preserve old query terms. Keep the G09 → G08 Manage link and the G08 → G09 view switch. |
| Inbox, History, Agent Log, Activity, Test runs and the console each show past events. The project Social tab is only a slice of the Desk. | Keep **Inbox** for messages, **Run history** for cross-project runs, **Past runs** for project transcripts and delivery recovery, **Activity** for project events, **Tests** for script results, **Console** for output and **Publishing queue** for the project slice. Keep a link to the full Desk. |
| Desktop Search is a command palette. Phone Search spans transcripts. Chats filters a project list. Find scans one thread. Settings also searches. | Label by scope. Give both widths a route to **Search chats**. Preserve **Find in chat**, **Search this project**, **Search settings** and **Commands** with separate results and Back targets. |
| G13 opens Extensions. Personas appears again separately. The project menu repeats all three tabs. “Advanced” can mean hidden tools, project sync or provider behavior. | Keep one tabbed editor per scope with named links into it. Spell out **Connected tools** with “MCP servers” as help text. Replace generic Advanced buckets with the headings in the chosen tree. |
| Three imports. A folder scan (H04), a project archive (G15), and a hidden changelog import (P20). A separate skill import (G13) has another purpose. | Use **Find project folders**, **Import project archive**, **Read project changelog** and **Import skill**. Cross-link the first two from New project and Backup. Never send a folder to restore. |
| Theme, visibility, providers and scheduled backups are edited at setup and later. Profile and Floor defaults share a form implementation. Power appears twice. | One owner per field. Setup and shortcuts show the same editor with the original onboarding save boundaries. Keep the host-only first passcode. Put feedback and the tour beside Learn. |
| S14 hides the CSS tab, while the Dots button is a separate element. Memory and Rules really disappear together when disabled. | Keep discovery through Settings search, explaining hidden features and linking to their visibility control. Apply explicit preferences to the new navigation consistently. Preserve prior **unset** Agent Log visibility on upgrade until the person chooses. Visibility never grants permission. |
| Phone lacks direct Backup, Personas, global Media and Power rows. The latter three have indirect paths. Desktop lacks the phone transcript search. Phone lacks the desktop topic-board button, split, pop-out, window tiling and console. | Restore navigation parity for content. Offer the topic board from Topics on narrow screens, retain window-only controls on wide screens and open output via the corresponding chat on phone. Keep the phone’s camera, hardware Back and compact header. |
| The July guide sketch and current app disagree on Plans, Feed and Desk entry. Toggle Feed still appears in commands. The Beacon report has a conditional button. | Preserve old route names as aliases. Plans live under Files and in the thread, with their viewer and approval checks intact. Keep the underlying report and feed code until a separate decision. |

**Unsettled legacy controls.** Should Toggle Feed and the old changelog Import get visible replacements, or remain compatibility-only? Recommend a visible, accurately named changelog import under Profile and a link from the old feed command to its existing information with the old feed still available behind the previous command until parity is verified. No deletion. Keep the Beacon report reachable from blockers. Do not create another permanent root to solve these cases.

## Decision record

The sources are [desktop decisions, July 10](DESKTOP_REDESIGN_PLAN.md#locked-decisions-2026-07-10), [conversation decisions, July 5](CONVERSATION_REDESIGN_ACTION_PLAN.md#decisions--resolved-by-ron-2026-07-05), its [implementation notes](CONVERSATION_REDESIGN_ACTION_PLAN.md#implementation-status-2026-07-05), [Desk IA and phone guidance](THE_DESK_V1_UI.md) and the [guide](USER_GUIDE.md) sections on surfaces, project modal, settings, shortcuts and the Desk. Read the guide as intended vocabulary. Its seven-entry sidebar outline and Plans tab are stale against I576–681 and R710–735.

| July call | Status and proposed treatment |
|---|---|
| Desktop 1, Calm first, Focus deferred | **Kept in A. Reopen only for B** to trade the rail for project width and identical top-level destinations. Neither requires a command palette. The nine-entry target has already been undone by growth. |
| Desktop 2, dashboard attention plus separate Inbox | **Kept** in both. Action cards and notification history are different jobs. B changes Inbox access cost. Preserve both desktop groupings. |
| Desktop 3, merge manual, scheduled and team runs | **Kept** in G10. Dedicated detail and project recovery views still exist. Link to filtered history instead of creating another global log. |
| Desktop 4, Windows or Pages | **Kept**. I3019–3023 and Sdr561. Same route and editor in both containers. The pictures show the full-page option. Preserve the saved choice and desktop tray. |
| Supporting July targets, strip and feed removal, merged extensions, Automation, Advanced, Power | **Mixed**. Strip and feed remain hidden (CSS6448,6520). Extensions gained Personas. Incognito and Power are already back at top level. **Reopen** the Automation label and grouping because one surface has three names and nine unrelated items share Advanced. Keep grid/list, tone and accent choices. |
| Conversation 1, unified bubbles and typing | **Kept with later options**. Flow and live activity preferences coexist with bubbles and dots. Leave the selected rendering alone (Sdr568, C4513). |
| Conversation 2, sans narration and mono traces | **Already changed**. Agent narration and traces use mono rules, prompts use sans (CSS4605,4623,4692–4705). This layout does not reset typography. |
| Conversation 3, project rail and adaptive dock | **Rail kept. Adaptive project dock already superseded** by July 6’s no-bar decision (M1167–1186). Both trees keep Back from thread to list or the actual caller. |
| Conversation 4, search inside Resume | **Already superseded**. The options sheet lacks Resume (C727–748). Project lists and phone global search lead to saved work. Preserve previews, Continue and provider restrictions. |
| Conversation 5, options sheet only before starting, inline attachments and microphone in chat | **Kept in purpose**. Change opens options. The plus button can attach files (C721,1221,1699). Do not remap active chat controls. |
| Conversation 6, desktop header pills versus phone sheet | **Partly superseded**. Desktop new-chat controls appear under the composer. An existing chat has a model button. Keep actual placements and the phone header expansion. |
| Conversation 7, equal answer chips | **Kept**. Equal styling for every offered answer (C5261–74). |
| Conversation 8, multiple questions use a full form | **Kept**. No selecting a default answer through navigation. Preserve checkbox/radio behavior and Submit (C5261–5284). |
| Mobile 1a, global Backlog | **Kept as global scope**. Its direct root placement has already moved to the drawer. Work or All work gets the overview, a project keeps its own list. |
| Mobile 2b, cross-project transcript search | **Kept**, now available on phone (M1111). Extend to desktop. |
| Mobile 3a, You opens Settings, Hivemind in drawer | **Reopen the label**. Settings is clearer because You contains server and recovery controls. A keeps team work behind Menu → Agents, B uses All work. |
| Mobile 4a, recents per project | **Kept**. Do not blend projects’ chat histories. Recent projects are separate shortcuts. |
| Mobile 5a, Inbox replaces Needs you | **Already changed**. Needs you is also a project filter (M524–543). Keep that filter, inline waiting cards and the separate timeline. |

Retain starter suggestions on eligible blank chats, keep resolved plans view-only, and leave the separate demo export outside this proposal. These were follow-up recommendations in the conversation plan, not additional signed decisions.

## How this stays organized

**Review rule: one destination ID, one parent, one opener, both widths. A shortcut names an ID and scope. A new root requires replacing a root and recording the decision.**

1. An action on the current message, post or project goes with that object. Reusable resources go in Tools (A) or shared Settings (B). Person-specific defaults stay with Agents. Installation behavior goes in Settings. Timed work and records go in Work or All work. Publishing belongs inside the Desk. Example: a new post approval method belongs in Desk review, a new schedule type in Schedules and a new phone pairing method in Devices & access.
2. Maintain one data-only destination registry. Include stable ID, parent, public label, old terms, supported scopes, opener reference, visibility predicate, gate reference, help ID and any documented platform exception. Keep each screen in its existing module. Build the desktop, phone and search entries from the same records. Distinguish the three or seven roots from the bounded shortcut set and project data.
3. Check uniqueness, no cycles, no orphans, parent existence, valid shortcut and help targets, exact approved root set and reachable paths per width with feature flags on and off. Compare registered IDs with actual rendered controls and keyboard access. Fail review if a setting has two write owners for the same scope or a route invokes an action merely by opening.
4. Empty states explain the first available action. A failed read gets Retry and retains context. Never equate unreadable with empty. Show ongoing jobs and counts as text. Make the selected scope visible before Save. Narrow layouts use a full-height list with pinned actions, safe-area insets and scroll clearance. Keep 44 px phone targets, keyboard focus, visible focus return, text labels, 4.5:1 body contrast, reflow at enlarged text and no color-only state. Check Dark, Warm and Editorial with each accent. These are build acceptance criteria, not a claim of accessibility certification.

### Compatibility contract

- Keep launcher IDs and functions. For example `scheduler` → Schedules, `social` → The Desk, `secrets` → Passwords & keys, `skills`, `mcp`, `personas` → exact Extensions tabs, `you` → Settings, `agent-log` → Past runs, `documents` → Files. Preserve project IDs, conversation and session IDs, scopes, draft state and selected tabs. Keep old terms searchable. Avoid invisible duplicate elements to satisfy selectors.
- Support cold and warm `?project=…&session=…` links, `mc-deeplink`, notification URLs, `?popout=1&p=…&s=…`, `#unlock-vault` and direct modal calls (I30–34,1738,3855, modal-manager:141–154, vault-unlock-popup:3). Preserve Desk route aliases for calendar, conversations, results and video (desk-v1-shell:131–150). Restore caller and scroll state on Back. A notification opened from Inbox returns there. Keep Escape on the topmost layer, Ctrl/Cmd+K, arrows/Enter, Ctrl/Cmd+F and existing send-key preferences.
- Open the required group before highlighting an existing destination. Use this same lookup for phone, desktop, tour and Learn. Preserve lesson IDs and progress, practice-only state, real targets and safe sandbox fixtures. The timer lesson explicitly queries both navigation copies (learn-lessons/timer:113–145), main agent targets Edit Profile (main-agent:6), and walkthrough:55–81 targets Floor, Desk, Hivemind and scheduler. Update the selectors and the user-facing directions together.
- Changing navigation cannot authorize anything. Retain host-only passcode bootstrap, existing human proof, passkey and vault checks, project safety and merge reviews, browser profile grants, unattended restrictions, software approval, update and shutdown confirmation, archive dry run, conflict handling and disabled imported schedules. Keep Desk review, publish, manual outcome, scope and budget gates, including the exact item/version. Preserve learning promotion and rejection rules. Deep links resolve to the same handlers and checks. Never silently switch projects, choose a provider, send a reply or run a job.

### Reversible build order after selection

Each row is one independently releasable change. Keep the previous renderer callable until each replacement passes its own checks. No new permissions or durable data migration is required.

| Step | Deliver and verify before the next merge | Rollback |
|---|---|---|
| 1 | Inventory IDs and aliases around existing openers with no visual change. Validate both trees, scopes, feature flags and direct URLs. Add tests for the observed Agent Log mismatch and hidden Import. | Remove the adapter and keep direct calls. |
| 2 | Make names and shortcuts consistent in current menus. Expose archive access from Settings, separate folder import, add the chat-search route and correct visibility targeting. Verify search and Back, old labels, restricted and empty states. | Revert links and display names, preserve preferences. |
| 3 | Ship the selected desktop navigation, retaining current window builders and Pages mode. Include the matching tour, lessons, guide and smoke selectors in this same change. Check 961 px and 1440 px, all entry points, tray, deep links and keyboard. | Flip the desktop renderer back. Stable IDs still dispatch. |
| 4 | Generate the phone directory and shortcuts from those IDs. Update mobile lessons and smoke targets together. Check 360, 412 and 960 px, rotation, keyboard, system Back, touch and resume from Inbox. | Restore old dock and drawer together. |
| 5 | Group project screens, surface Chats, Tasks and Files, keep the project-prefiltered links. Test scope switches, renamed project, main agent, hidden history, split chat, topic board, recovery and project safety. | Restore existing project menu and tab actions. |
| 6 | Group Settings and setup links. Reuse existing editors, preserve async section refresh and gate behavior. Test onboarding, update disclosure, phone pairing, desktop themes, backup and restore refusal. | Restore old section ordering and rerun entry. No preference rewrite. |
| 7 | Finish Desk labels, shortcuts, onboarding and documentation alignment. Exercise live-shaped **fictional** calendar, approval refusals and demo isolation. Verify all eight paths and both window modes after this merge. | Restore old Desk labels, keep router aliases. |

Use the existing suites in [tools/smoke](../tools/smoke/) after **each** relevant merge. Start with `boot-smoke.mjs`, `mobile-project-back.mjs`, `mobile-modal-back.mjs`, `modal-menu-scroll.mjs`, `mobile-chat-header.mjs`, `answer-in-place.mjs`, `settings-switch.mjs`, `first-run-setup-gate.mjs`, `learn-timer.mjs`, `learn-main-agent.mjs`, `learn-floor.mjs`, `desk-v1-lazy-load.mjs` and `desk-v1-review.mjs`. Keep old direct-handler checks alongside new click-through checks. Assert that buttons are visible and operable, not just present in the DOM. Practice must never mutate real records.

**Limits.** This is a screen and navigation inventory, not a field-level audit of every provider or third-party service. No live server, signed-in device, native phone, external account, protected write, real backup, publish action, sign-in, restart or production smoke run was used. The fixture did not populate account-specific usage, installed add-ons, browser accounts or live campaign details. Conditional and legacy paths need acceptance checks with representative data before rollout. The choice of layout is still open.
