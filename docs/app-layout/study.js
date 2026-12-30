// Static, fictional screens. Only links between study frames are active.
const icon = name => `<svg class="glyph" aria-hidden="true"><use href="#ic-${name}"/></svg>`
const mark = `<div class="sidebar-logo"><div class="logo-icon">C</div><span class="logo-text">Clayrune</span></div>`
const guide = '<img class="guide" src="../../assets/claydo-idle.webp" alt="">'
const projects = [
  ['Orchard club', 'Saturday harvest', 'Which time works for the volunteers?', 'Needs you', 'amber'],
  ['Field notes', 'Illustrated guide', 'Checking the plant names in chapter two', 'Working', 'green'],
  ['Lantern Press', 'Autumn catalogue', 'The new cover is ready to review.', 'Ready', 'ink'],
  ['Trail maps', 'River route', 'Updated the accessible route to the footbridge.', 'Resting', 'dim']
]
const A = [['dashboard','Home','home'],['inbox','Inbox'],['floor','Agents'],['backlog','Work','work'],['globe','The Desk'],['skills','Tools','tools'],['settings','Settings','settings']]
const B = [['folder','Projects','home'],['dashboard','All work','all'],['settings','Settings','settings']]
const work = [
  ['backlog','Tasks','See the backlog across projects'],
  ['automation','Schedules','Set times for agents to work'],
  ['calendar','Run calendar','See upcoming agent runs'],
  ['history','Run history','Find earlier runs and transcripts'],
  ['processes','Processes','See programs started by Clayrune'],
  ['usage','Usage report','Compare use by project or agent']
]
const tools = [
  ['skills','Skills','Teach an agent a repeatable task'],
  ['mcp','Connected tools','Manage MCP servers'],
  ['personas','Personas','Choose how agents work and respond'],
  ['rules','Shared rules','Set instructions for every project'],
  ['secrets','Passwords & keys','Manage saved logins in the Vault'],
  ['media','Media','Find images, diagrams and videos']
]
const preferences = [
  ['appearance','Appearance','Theme, background and visibility'],
  ['agent','AI providers','Sign-in, models and limits'],
  ['memory','Memory','How agents keep and find notes'],
  ['sync','Devices & access','Passcode, phone, alerts and mail'],
  ['plus','Add-ons','Review software requests'],
  ['settings','System','Folders, security, updates and power'],
  ['backup','Backup & restore','Save a copy or import an archive'],
  ['learn','Help','Learn, take a tour or send feedback']
]
const cross = [
  ['inbox','Inbox','Read updates from every project'],
  ['floor','Agents','See who is on the Floor'],
  ['search','Search chats','Find a message across projects'],
  ['globe','The Desk','Plan and review posts'],
  ['hivemind','Agent teams','Run a task with a Hivemind'],
  tools[5]
]
let layout, view
function link(route, content, cls = '') {
  const current = route === view || (view==='menu' && route==='home') ? ' aria-current="page"' : ''
  return route ? `<a class="${cls}" href="#${layout}/${route}"${current}>${content}</a>` : `<span class="${cls}">${content}</span>`
}
function nav(items) {
  return items.map(([i,t,r]) => link(r,icon(i)+t+(t==='Inbox'?'<b class="unread">3</b>':''),'navlink')).join('')
}
function rows(items) {
  return `<div class="settings-group">${items.map(([i,t,s]) => `<div class="settings-list-row">
    <span class="settings-list-ico">${icon(i)}</span><span class="settings-list-txt">
    <strong class="settings-list-title">${t}</strong><span class="settings-list-sub">${s}</span></span>
    <span class="settings-list-chev">›</span></div>`).join('')}</div>`
}
function group(label, items) {
  return `<section><h2>${label}</h2>${rows(items)}</section>`
}
function rail() {
  return `<aside>${mark}<nav>${nav(A.slice(0,3))}<h3>Workspace</h3>${nav(A.slice(3,6))}
    <h3>Recent projects</h3>${projects.slice(0,3).map(([t,,,,c])=>`<span class="navlink"><i class="pin ${c}"></i>${t}</span>`).join('')}</nav>
    <footer>${nav([['learn','Learn'],A[6]])}</footer></aside>`
}
function attention() {
  return `<section id="waiting-on-you"><div class="woy-head"><span class="woy-title">Waiting on you · 1</span></div>
    <div class="woy-row"><span class="stamp">?</span><div><strong>Orchard club</strong>
    <p>Which time works for the volunteers?</p></div>
    <div class="choices"><span>9 am</span><span>11 am</span><span>Other…</span></div></div></section>`
}
function projectList() {
  const isA = layout==='a'
  return `<div class="heading"><h1>${isA?'Home':'Projects'}</h1><span class="primary">${icon('plus')}New project</span></div>
    ${attention()}
    <div class="heading"><h2>${isA?'Your projects':'Choose a project'}</h2><small>${icon('list')}Filter</small></div>
    <div class="${isA?'tiles':'directory'}">${projects.map(([name,task,note,state,c])=>`<article>
      <div class="identity"><span class="monogram ${c}">${name[0]}</span><div><strong>${name}</strong><p>${task}</p></div></div>
      <span class="state ${c}">${state}</span><p class="summary">${note}</p>
      ${isA?'':'<div class="projectlinks">Chats　 Tasks　 Files　 ›</div>'}</article>`).join('')}</div>
    <div class="private">${icon('incognito')} Incognito chat ${isA?'':link('all','See all work →')}</div>`
}
function settings(isA) {
  const profile = [['user','Your profile','Name and time zone']]
  return `<div class="heading"><h1>Settings</h1></div>
    <div class="finder">${icon('search')}Search settings</div>
    <div class="columns"><div>${group('Personal',[...profile,preferences[0]])}
    ${group('Agents',preferences.slice(1,3))}
    ${isA?'':group('Shared tools',tools.slice(0,4))}</div>
    <div>${group('This installation',isA ? preferences.slice(3,7):[tools[4],...preferences.slice(3,7)])}
    ${group('Support',preferences.slice(7))}</div></div>`
}
function frame() {
  const parts=location.hash.slice(1).split('/')
  layout=parts[0]==='b'?'b':'a'
  const isA=layout==='a'
  view=(isA?['tools','settings','work','menu']:['all','settings']).includes(parts[1]) ? parts[1] : 'home'
  const title={home:isA?'Home':'Projects',menu:'Menu',work:'Work',tools:'Tools',all:'All work',settings:'Settings'}[view]
  document.title=`${title} | Layout ${layout.toUpperCase()} | Clayrune`
  const page={
    home:projectList,menu:projectList,
    tools:()=>`<h1>Tools</h1><p class="intro">Choose a tool to manage across projects.</p>
      <div class="columns"><div>${group('Agent tools',tools.slice(0,3))}${group('Instructions',tools.slice(3,4))}</div>
      <div>${group('Access',tools.slice(4,5))}${group('Project files',tools.slice(5))}</div></div>`,
    work:()=>`<h1>Work</h1><div class="columns">${group('Plan',work.slice(0,3))}${group('Monitor',work.slice(3))}</div>`,
    all:()=>`<h1>All work</h1><p class="intro">See what’s happening across your projects.</p>
      <div class="columns"><div>${group('Activity',cross.slice(0,3))}${group('Publishing & teams',cross.slice(3))}</div>
      <div>${group('Planning',work.slice(0,3))}${group('Reports & programs',work.slice(3))}</div></div>`,
    settings:()=>settings(isA)
  }[view]()
  const menu=link(view==='home'||view==='menu'?'menu':'home',view==='home'||view==='menu'?icon('list')+'Menu':'‹ Home','phone menu-link')
  const tabs=isA?nav([A[1],['search','Search'],['plus','New project'],['sparkle','Claydo'],A[6]]):nav(B)
  document.getElementById('study').innerHTML=`<div class="shell ${layout} ${view==='menu'?'opened':''}">
    ${isA?rail():''}<div class="canvas"><header>
    ${isA?menu+'<strong class="desktop">Clayrune　/　'+title+'</strong>':mark+'<nav class="desktop">'+nav(B)+'</nav>'}
    <span class="spacer"></span><span class="command desktop">${icon('search')} Search or command <kbd>Ctrl K</kbd></span>
    <small><i class="pin green"></i>1 working</small>${!isA?'<span class="phone">'+icon('search')+'</span>':''}${guide}</header>
    <main>${page}</main>
    ${!isA||['home','menu'].includes(view)?'<nav class="dock phone">'+tabs+'</nav>':''}
    </div>${view==='menu'?link('home','Close menu','shade'):''}</div>`
  window.scrollTo(0,0)
}
window.addEventListener('hashchange',frame)
frame()
