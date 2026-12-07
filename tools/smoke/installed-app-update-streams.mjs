// MC-713: real service-worker update with all six HTTP/1 connections occupied.
import assert from 'node:assert/strict';
import {createServer} from 'node:http';
import {readFileSync, existsSync} from 'node:fs';
import {resolve, dirname} from 'node:path';
import {fileURLToPath} from 'node:url';
import {chromium} from 'playwright';
const root=resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const localStreamCount=4;
const connectionLimit=6;
let version=1;
const streams=new Set();
const sessions=Array.from({length:localStreamCount},(_,i)=>({session_id:`swstream${i}`,status:'running',task:'SW smoke',log_lines:[],process_alive:true}));
const server=createServer((req,res)=>{
 const path=new URL(req.url,'http://localhost').pathname;
 if(path.endsWith('/agent/stream')) {
  res.writeHead(200,{'Content-Type':'text/event-stream','Cache-Control':'no-cache'});
  res.write('data: {"type":"heartbeat"}\n\n'); streams.add(res);
  req.on('close',()=>streams.delete(res)); return;
 }
 if(path==='/sw.js') {
  res.writeHead(200,{'Content-Type':'text/javascript','Cache-Control':'no-store'});
  return res.end(`// version ${version}\nself.addEventListener('install',()=>self.skipWaiting());self.addEventListener('activate',e=>e.waitUntil(self.clients.claim()));`);
 }
 if(path==='/stream-holder') {
  res.writeHead(200,{'Content-Type':'text/html'});
  return res.end('<!doctype html><title>Other Clayrune tab</title>');
 }
 if(path.startsWith('/api/')) {
  let body={};
  if(path==='/api/projects') body=[];
  if(path.endsWith('/agent/status')) body={sessions};
  res.writeHead(200,{'Content-Type':'application/json'});return res.end(JSON.stringify(body));
 }
 const file=resolve(root,'static',path==='/'?'index.html':path.replace(/^\/static\//,''));
 if(!file.startsWith(resolve(root,'static'))||!existsSync(file)) {res.writeHead(404);return res.end();}
 res.writeHead(200,{'Content-Type':file.endsWith('.js')?'text/javascript':file.endsWith('.css')?'text/css':file.endsWith('.json')?'application/json':'text/html'});
 res.end(readFileSync(file));
});
await new Promise(r=>server.listen(0,'127.0.0.1',r));
const origin=`http://127.0.0.1:${server.address().port}`;
const browser=await chromium.launch();
try {
 const context=await browser.newContext();
 const page=await context.newPage();
 await page.goto(origin);
 await page.waitForFunction(()=>typeof forceUpdateServiceWorker==='function');
 await page.evaluate(async()=>{await navigator.serviceWorker.register('/sw.js');await navigator.serviceWorker.ready;});
 await page.waitForFunction(()=>!!navigator.serviceWorker.controller);
 await page.evaluate(()=>{window.__toasts=[];window.showToast=(s)=>window.__toasts.push(s);});
 // The dashboard caps background chat streams at four. A second tab can
 // occupy the remaining same-origin slots, including during a reload.
 const holder=await context.newPage();
 await holder.goto(`${origin}/stream-holder`);
 await holder.evaluate(count=>{
  window.heldStreams=Array.from({length:count},(_,i)=>new EventSource(`/holder/${i}/agent/stream`));
 }, connectionLimit-localStreamCount);
 await holder.waitForFunction(()=>window.heldStreams.every(es=>es.readyState===EventSource.OPEN));
 const waitForLocalStreams=()=>page.waitForFunction(count=>{
  const active=Object.values(agentEventSources);
  return active.length===count && active.every(es=>es.readyState===EventSource.OPEN);
 }, localStreamCount);
 const fill=async()=>{
  await page.evaluate(sessionIds=>{
   for(const sid of sessionIds) {
    agentStatusCache[sid]={status:'running',projectId:'swsmoke'};
    connectAgentStream('swsmoke',sid);
   }
  }, sessions.map(session=>session.session_id));
  await waitForLocalStreams();
  assert.equal(streams.size,connectionLimit,'all six HTTP/1 slots are occupied');
 };
 await fill();
 const started=Date.now();
 await page.evaluate(()=>forceUpdateServiceWorker());
 assert(Date.now()-started<12000,'update hit the timeout');
 assert((await page.evaluate(()=>window.__toasts)).includes('Already up to date.'));
 await waitForLocalStreams();
 console.log('PASS: all six slots held; unchanged SW completes with toast; the dashboard streams reconnect.');
 version=2;
 await Promise.all([page.waitForEvent('domcontentloaded'),page.evaluate(()=>forceUpdateServiceWorker()).catch(e=>{if(!/context.*destroyed/i.test(e.message))throw e;})]);
 console.log('PASS: changed SW activates and reloads with streams open.');
 // Simulate an update blocked by streams in another tab: bounded failure,
 // no permanent disabled button, and local streams resume.
 await page.waitForFunction(()=>typeof forceUpdateServiceWorker==='function');
 await fill();
 await page.evaluate(()=>{
  window.__toasts=[];window.showToast=s=>window.__toasts.push(s);
  navigator.serviceWorker.getRegistration=async()=>({update:()=>new Promise(()=>{})});
  const btn=document.createElement('button');btn.id='installed-app-update-btn';document.body.appendChild(btn);
 });
 await page.evaluate(()=>forceUpdateServiceWorker());
 assert((await page.evaluate(()=>window.__toasts)).some(s=>s.includes('timed out')));
 assert.equal(await page.locator('#installed-app-update-btn').isDisabled(),false);
 await waitForLocalStreams();
 console.log('PASS: blocked update times out clearly, re-enables action and resumes streams.');
} finally {
 await browser.close();for(const res of streams)res.end();
 await new Promise(r=>server.close(r));
}
