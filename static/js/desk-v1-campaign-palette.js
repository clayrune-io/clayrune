// The ten colours a campaign label can have, and the one picker for them.
// The server stores the NAME (mc/desk_campaign_color.py; the two lists must
// match). Each value is at least 3:1 against every Desk surface, light and dark.
//
// What a campaign is PAINTED stays DeskV1CalendarHomeData.campaignColors: this
// file only says what a name looks like and lets a person choose one.
(function () {
  const esc = (value) => window.esc(String(value ?? ''));
  const colors = [
    ['red', 'Red', '#d6463c'], ['orange', 'Orange', '#c55810'], ['gold', 'Gold', '#997208'],
    ['olive', 'Olive', '#658221'], ['green', 'Green', '#288a40'], ['teal', 'Teal', '#138787'],
    ['blue', 'Blue', '#257bd0'], ['indigo', 'Indigo', '#6d6dda'], ['purple', 'Purple', '#a257ce'],
    ['pink', 'Pink', '#d53a88'],
  ];
  const find = (name) => colors.find(([key]) => key === name);
  const hex = (name) => find(name)?.[2] || null;
  const label = (name) => find(name)?.[1] || null;

  // The first colour no campaign has picked; once all are out, the least used.
  function nextUnused(campaigns) {
    const uses = (name) => campaigns.filter((campaign) => campaign.color === name).length;
    return colors.map(([name]) => name).sort((a, b) => uses(a) - uses(b))[0];
  }

  function pickerHTML(selected) {
    return `<div class="dc-palette" role="group" aria-label="Campaign colour">${colors.map(([name, word, value]) =>
      `<button type="button" data-palette="${name}" style="--dc-campaign:${value}" title="${word}" aria-label="${word}" aria-pressed="${name === selected}"></button>`).join('')}</div>`;
  }

  function bindPicker(host, pick) {
    host.querySelectorAll('[data-palette]').forEach((button) => button.onclick = () => {
      host.querySelectorAll('[data-palette]').forEach((other) => other.setAttribute('aria-pressed', String(other === button)));
      pick(button.dataset.palette);
    });
  }

  function save(campaign, name, repaint) {
    const before = campaign.color || null;
    if (name === before) return;
    const set = (value) => { if (value) campaign.color = value; else delete campaign.color; };
    const patch = async (color) => {
      await window.deskV1AfterCampaignSaved(campaign.id);
      return window.DeskV1Store.api('PATCH', '/api/desk/campaigns/' + encodeURIComponent(campaign.id) + '?shape=v1', { color });
    };
    window.DeskV1Store.write({
      label: `Changed the colour of “${campaign.plan.title || 'campaign'}”`,
      apply: () => { set(name); repaint(); },
      unapply: () => set(before),
      repaint,
      request: () => patch(name),
      undoRequest: () => patch(before),
    });
  }

  // The drawer's swatch: a button that opens the palette under the header.
  // `changed()` repaints whatever else on the page shows the colour.
  function mountSwatch(host, campaign, changed) {
    const shown = () => window.DeskV1CalendarHomeData.campaignColors(window.DeskV1Store.state().campaigns).get(campaign.id);
    host.innerHTML = '<button type="button" class="dc-campaign-swatch" aria-expanded="false"></button>';
    const button = host.firstElementChild;
    const panel = document.createElement('div');
    panel.className = 'dc-campaign-palette';
    panel.hidden = true;
    host.parentElement.after(panel);
    const paint = () => {
      button.style.setProperty('--dc-campaign', shown());
      const word = label(campaign.color);
      button.setAttribute('aria-label', word ? `Campaign colour: ${word}. Change colour` : 'Change campaign colour');
    };
    const close = () => {
      panel.hidden = true;
      button.setAttribute('aria-expanded', 'false');
      button.focus({ preventScroll: true });
    };
    button.onclick = () => {
      if (!panel.hidden) return close();
      panel.innerHTML = `<span>${esc(label(campaign.color) ? 'Colour: ' + label(campaign.color) : 'Pick a colour')}</span>${pickerHTML(campaign.color)}`;
      bindPicker(panel, (name) => {
        close();
        // An Undo can arrive after the drawer has gone: then redraw the page.
        save(campaign, name, () => {
          if (!button.isConnected) return window.deskV1Render();
          paint();
          changed();
        });
      });
      panel.hidden = false;
      button.setAttribute('aria-expanded', 'true');
    };
    panel.onkeydown = (event) => {
      if (event.key === 'Escape') { event.stopPropagation(); close(); }
    };
    paint();
  }

  window.DeskV1CampaignPalette = { names: colors.map(([name]) => name), hex, label, nextUnused, pickerHTML, bindPicker, mountSwatch };
})();
