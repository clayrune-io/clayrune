// Where a smoke writes its screenshots (MC-1179 T8-7/T8-9).
//
// Some smokes document a screen and used to write straight into tracked files
// under docs/ (docs/desk_v1/screens, docs/screenshots). PNG output is not
// byte-stable, so every ordinary smoke run left those tracked files modified
// and the next commit either swept in re-rendered images or needed hand
// cleanup.
//
// Default: _scratch/smoke-screens/<same path below docs/> (gitignored).
// Opt in to the tracked docs path with SMOKE_UPDATE_DOC_SCREENS=1, which is
// what you want only when you are deliberately regenerating documentation
// screens.
//
// Usage:
//   import { screensDir } from './_screens.mjs';
//   const SHOT_DIR = screensDir(REPO_ROOT, 'docs/desk_v1/screens');
//
// `override` is for a smoke's own per-run env var (CREDS_SHOT_DIR,
// SMOKE_SCREENSHOT_DIR): when set it wins, as it did before, in both modes.
import { mkdirSync } from 'node:fs';
import { resolve } from 'node:path';

export function updatingDocScreens() {
  return process.env.SMOKE_UPDATE_DOC_SCREENS === '1';
}

export function screensDir(repoRoot, docsRel, override) {
  let dir;
  if (override) {
    dir = override;
  } else if (updatingDocScreens()) {
    dir = resolve(repoRoot, docsRel);
  } else {
    dir = resolve(repoRoot, '_scratch', 'smoke-screens', docsRel.replace(/^docs[\\/]/, ''));
  }
  mkdirSync(dir, { recursive: true });
  return dir;
}
