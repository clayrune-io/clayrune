// The failed address is display metadata. Commands continue using the pane's navigation state.
export function updateAddress(input, frame, format) {
  const address = frame.display_url || frame.url;
  if (address && document.activeElement !== input) input.value = format(address);
}
