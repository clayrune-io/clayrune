"""The three things LinkedIn's route asks of the pane that the other routes do not.

Which name will the composer post as, which page is the pane on, and is there exactly one of a
control. Everything else is `PaneDriver` (mc/desk_assisted_pane.py). Values go into the page
through `json.dumps`; what comes back is only compared, never used to build an expression.

The identity selectors have never been run against the live signed-in LinkedIn.
"""
from __future__ import annotations

import json

from mc.desk_assisted_pane import PaneDriver, pane_driver_for

# Like PaneDriver's finder, but it counts: two visible controls with a wanted label are reported,
# so the engine stops instead of taking the first. A match wrapping another is one control.
_ONE_JS = r"""(function(css, want){
  function visible(el){ var r = el.getBoundingClientRect(); var s = getComputedStyle(el);
    return r.width > 1 && r.height > 1 && s.visibility !== 'hidden' && s.display !== 'none'; }
  // The accessible name first: an icon button's glyph is not what it is called. A button that
  // reads "Post" keeps that name whatever else it is labelled, so the engine can refuse it.
  function label(el){
    var t = (el.innerText || '').replace(/\s+/g, ' ').trim();
    if (t.toLowerCase() === 'post') return t;
    var a = (el.getAttribute('aria-label') || '').trim(); if (a) return a;
    if (t) return t;
    var i = el.querySelector('[aria-label], title');
    if (i) return ((i.getAttribute && i.getAttribute('aria-label')) || i.textContent || '').trim();
    return ''; }
  var hits = Array.prototype.filter.call(document.querySelectorAll(css), function(el){
    return visible(el) && want.indexOf(label(el).toLowerCase()) >= 0; });
  hits = hits.filter(function(el){ return !hits.some(function(o){ return o !== el && el.contains(o); }); });
  if (!hits.length) return null;
  var r = hits[0].getBoundingClientRect();
  return {x: r.left + r.width / 2, y: r.top + r.height / 2, label: label(hits[0]), count: hits.length};
})"""

# The composer names who it posts as on the button that opens the audience settings:
# "<name> / Post to <audience>". Failing that, the first line of LinkedIn's settings button.
_IDENTITY_JS = r"""(function(css){
  function visible(el){ var r = el.getBoundingClientRect(); return r.width > 1 && r.height > 1; }
  function tidy(t){ return (t || '').replace(/\s+/g, ' ').trim(); }
  var names = [];
  function add(n){ n = tidy(n); if (n && names.indexOf(n) < 0) names.push(n); }
  Array.prototype.forEach.call(document.querySelectorAll(css), function(el){
    if (!visible(el)) return;
    var parts = (el.innerText || '').split(/\bPost to\b/i);
    if (parts.length > 1) add(parts[0]);
  });
  if (!names.length) {
    Array.prototype.forEach.call(
      document.querySelectorAll('div[role="dialog"] .share-unified-settings-entry-button'), function(el){
        if (!visible(el)) return;
        var lines = (el.innerText || '').split('\n').map(tidy).filter(Boolean);
        if (lines.length > 1) add(lines[0]);
      });
  }
  return names.length ? names.join('" or "') : null;
})"""


class LinkedInDriver(PaneDriver):
    HOST = 'www.linkedin.com'     # tests point this at their local stand-in

    def locate(self, css: str, labels: list[str]) -> dict | None:
        wanted = [w.lower() for w in labels]
        return self._eval(f'{_ONE_JS}({json.dumps(css)}, {json.dumps(wanted)})')

    def identity(self, css: str) -> str | None:
        return self._eval(f'{_IDENTITY_JS}({json.dumps(css)})')

    def path(self) -> str | None:
        return self._eval(f'location.hostname === {json.dumps(self.HOST)} ? location.pathname : null')

    def count(self, css: str) -> int:
        return int(self._eval(f'document.querySelectorAll({json.dumps(css)}).length') or 0)


def linkedin_driver_for(profile: str) -> LinkedInDriver:
    return LinkedInDriver(pane_driver_for(profile).session)
