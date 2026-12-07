// For the smokes that run the SPA against a real Python fixture server: answer
// /static/* from disk inside Playwright, so only the page and the API reach the
// fixture over TCP.
//
// WHY. Werkzeug closes the connection after every response, so each static file
// is a new TCP connection to the same server port: about 300 per page load,
// thousands per smoke. Windows keeps each closed one in TIME_WAIT, and once
// enough pile up a new connect() fails with net::ERR_ADDRESS_IN_USE. Whichever
// script lost that draw was simply missing from the page, which showed up as a
// different red each run ("reading 'readsHTML'", "centerModalElement is not
// defined", a deskLoaded timeout).
//
// Usage: await serveStaticFromDisk(page)   // or a context; before page.goto
import { existsSync } from 'node:fs';
import { resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';

const STATIC_DIR = resolve(fileURLToPath(new URL('../../static', import.meta.url)));

export async function serveStaticFromDisk(target) {
  await target.route((url) => url.pathname.startsWith('/static/'), (route) => {
    const rel = decodeURIComponent(new URL(route.request().url()).pathname.slice('/static/'.length));
    const path = resolve(STATIC_DIR, rel);
    if (!path.startsWith(STATIC_DIR + sep) || !existsSync(path)) return route.fulfill({ status: 404, body: '' });
    return route.fulfill({ path });
  });
}
