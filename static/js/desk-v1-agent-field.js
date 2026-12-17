// The message field of the Desk agent window: one line until the message needs
// more (the CSS caps it and then it scrolls). Enter sends, Shift+Enter starts a
// new line. Window-bridged, no `import`.
(function () {
  // Returns grow(), for a value written into the field from outside.
  function mount(input, draft) {
    const grow = () => {
      input.style.height = '';
      if (input.scrollHeight > input.clientHeight) input.style.height = `${input.scrollHeight + 2}px`;
    };
    input.oninput = () => { grow(); draft(input.value); };
    input.onkeydown = (event) => {
      if (event.key !== 'Enter' || event.shiftKey || event.isComposing) return;
      event.preventDefault();
      input.form.requestSubmit();
    };
    return grow;
  }

  function bindSend(input, button, state) {
    button.onpointerdown = (event) => window.keepMobileComposerFocus(event, input);
    // Keep the phone's input connection alive while a reply is pending.
    // In-flight edits are blocked as before, without changing native editability.
    input.onbeforeinput = (event) => { if (state()?.sending) event.preventDefault(); };
  }

  function lock(input, sending, picking) {
    input.readOnly = !!(picking || (sending && window.innerWidth > 960));
  }

  window.DeskV1AgentField = { mount, bindSend, lock };
})();
