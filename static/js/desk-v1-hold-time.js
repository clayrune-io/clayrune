(function () {
  const sheet = window.DeskV1CalendarSheet;
  const dates = window.DeskV1CalendarDates;
  const esc = (value) => window.esc(String(value ?? ''));

  function open(trigger, day, workspace, state, repaint, initialCampaign) {
    const dialog = sheet.open(trigger, 'hold-time', 'Hold a time', `<form>
      <p><time datetime="${esc(day)}">${esc(day)}</time>. A held time belongs to a campaign.</p>
      <label>Time <input type="time" name="hour" value="14:00" required></label>
      <label>Campaign <select name="campaign" required>${sheet.campaignOptions(workspace.campaigns,
        initialCampaign || sheet.selectedCampaign(workspace, state), 'Choose a campaign')}</select></label>
      <label>Account <select name="account"></select></label>
      <p role="status"></p><button type="submit" class="btn-primary">Hold time</button>
    </form>`);
    const form = dialog.querySelector('form');
    const chosen = () => workspace.campaigns.find((campaign) => campaign.id === form.elements.campaign.value);
    const setAccounts = () => {
      const campaign = chosen();
      const accounts = campaign ? window.DeskV1ComposerChannels.accounts(campaign) : [];
      form.elements.account.replaceChildren(new Option('Any account', ''),
        ...accounts.map((account) => new Option(account.label || account.identity || account.id, account.id)));
    };
    form.elements.campaign.onchange = setAccounts;
    setAccounts();
    form.onsubmit = async (event) => {
      event.preventDefault();
      const campaign = chosen();
      if (!campaign) return;
      const submit = form.querySelector('[type="submit"]');
      submit.disabled = true;
      try {
        const result = await window.DeskV1Slots.create(campaign, dates.timeOn(day, form.elements.hour.value),
          form.elements.account.value, () => { if (!dialog.open) repaint(); });
        if (result.ok) {
          dialog.close();
          repaint();
          document.querySelector(`[data-home-new-post="${CSS.escape(day)}"]`)?.focus({ preventScroll: true });
        } else form.querySelector('[role="status"]').textContent = result.error;
      } catch (error) {
        form.querySelector('[role="status"]').textContent = error.message;
      } finally {
        submit.disabled = false;
      }
    };
  }
  window.DeskV1HoldTime = { open };
})();
