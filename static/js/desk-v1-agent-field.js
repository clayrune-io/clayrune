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

  window.DeskV1AgentField = { mount };
})();
