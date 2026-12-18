const ui = Object.fromEntries(Array.from(document.querySelectorAll('[id]'), element => [element.id, element]));
const micStatus = ui['mic-status'];
const rtcStatus = ui['rtc-status'];
const recordStatus = ui['record-status'];
const recordMs = 10_000;
let active;
let playbackURL;

function log(message) {
  const atBottom = ui.log.scrollHeight - ui.log.scrollTop - ui.log.clientHeight < 24;
  ui.log.value += `${new Date().toISOString()} ${message}\n`;
  if (atBottom) ui.log.scrollTop = ui.log.scrollHeight;
}

function describe(error) {
  return `${error.name}: ${error.message}`;
}

function setStatus(element, message) {
  element.textContent = message;
  log(message);
}

function monitorStream(run, stream) {
  const analyser = run.context.createAnalyser();
  // Render both analysers through a silent output to avoid acoustic feedback.
  run.context.createMediaStreamSource(stream).connect(analyser).connect(run.silentOutput);
  return { analyser, samples: new Float32Array(analyser.fftSize), peakRms: 0 };
}

function measure(monitor, meter) {
  if (!monitor) return;
  if (monitor.analyser.context.state !== 'running') {
    meter.value = 0;
    return;
  }
  monitor.analyser.getFloatTimeDomainData(monitor.samples);
  let sum = 0;
  for (const sample of monitor.samples) sum += sample * sample;
  const rms = Math.sqrt(sum / monitor.samples.length);
  meter.value = Math.min(1, Math.sqrt(rms));
  monitor.peakRms = Math.max(monitor.peakRms, rms);
}

function peakRms(monitor) {
  if (!monitor) return 'n/a';
  const peak = monitor.peakRms.toFixed(6);
  monitor.peakRms = 0;
  return peak;
}

function waitForIce(peer) {
  if (peer.iceGatheringState === 'complete') return Promise.resolve();
  return new Promise((resolve, reject) => {
    function finish(error) {
      clearTimeout(timeout);
      peer.removeEventListener('icegatheringstatechange', check);
      if (error) reject(error);
      else resolve();
    }
    function check() {
      if (peer.iceGatheringState === 'complete') finish();
    }
    const timeout = setTimeout(() => finish(new Error('Local ICE gathering timed out')), 8000);
    peer.addEventListener('icegatheringstatechange', check);
  });
}

async function startLoopback(run) {
  // Exchange complete SDP locally. No signaling server, STUN, or TURN.
  run.sender = new RTCPeerConnection({ iceServers: [] });
  run.receiver = new RTCPeerConnection({ iceServers: [] });
  run.sender.addTrack(run.track, run.stream);
  const reportState = () => {
    if (active === run) {
      setStatus(rtcStatus, `WebRTC send=${run.sender.connectionState} receive=${run.receiver.connectionState}`);
    }
  };
  run.sender.addEventListener('connectionstatechange', reportState);
  run.receiver.addEventListener('connectionstatechange', reportState);
  run.receiver.addEventListener('track', event => {
    if (active !== run) return;
    const stream = new MediaStream([event.track]);
    // Chromium needs a playing media element to decode a remote audio track.
    ui.loopback.srcObject = stream;
    ui.loopback.play().catch(error => {
      if (active === run) log(`WebRTC receiver playback failed (${describe(error)})`);
    });
    if (run.silentOutput) run.remote = monitorStream(run, stream);
  });
  await run.sender.setLocalDescription(await run.sender.createOffer());
  await waitForIce(run.sender);
  await run.receiver.setRemoteDescription(run.sender.localDescription);
  await run.receiver.setLocalDescription(await run.receiver.createAnswer());
  await waitForIce(run.receiver);
  await run.sender.setRemoteDescription(run.receiver.localDescription);
}

async function heartbeat(run) {
  const wall = Date.now();
  const audio = run.context?.currentTime;
  const deltaAudio = audio !== undefined && run.lastAudio !== undefined
    ? `${Math.round((audio - run.lastAudio) * 1000)}ms` : 'n/a';
  const line = `heartbeat wallΔ=${wall - run.lastWall}ms audioΔ=${deltaAudio}`
    + ` context=${run.context?.state ?? 'unavailable'} visibility=${document.visibilityState}`
    + ` mic=${run.track.readyState}/${run.track.muted ? 'muted' : 'unmuted'}`
    + ` localPeakRms=${peakRms(run.local)} remotePeakRms=${peakRms(run.remote)}`;
  run.lastWall = wall;
  run.lastAudio = audio;

  const [sent, received] = await Promise.all([run.sender?.getStats(), run.receiver?.getStats()]);
  const outbound = sent && [...sent.values()].find(row => row.type === 'outbound-rtp' && row.kind === 'audio');
  const source = sent && [...sent.values()].find(row => row.type === 'media-source' && row.kind === 'audio');
  const inbound = received && [...received.values()].find(row => row.type === 'inbound-rtp' && row.kind === 'audio');
  if (active !== run) return;
  log(`${line} sent=${outbound?.packetsSent ?? 'n/a'} received=${inbound?.packetsReceived ?? 'n/a'}`
    + ` samples=${inbound?.totalSamplesReceived ?? 'n/a'} concealed=${inbound?.concealedSamples ?? 'n/a'}`
    + ` micEnergy=${source?.totalAudioEnergy?.toFixed(6) ?? 'n/a'}`
    + ` remoteEnergy=${inbound?.totalAudioEnergy?.toFixed(6) ?? 'n/a'}`);
}

async function pollHeartbeat(run) {
  try {
    await heartbeat(run);
  } catch (error) {
    if (active === run) log(`Heartbeat failed (${describe(error)})`);
  } finally {
    if (active === run) run.heartbeatTimer = setTimeout(() => pollHeartbeat(run), 1000);
  }
}

async function start() {
  const run = {};
  active = run;
  ui.start.disabled = true;
  ui.stop.disabled = false;
  setStatus(micStatus, 'Requesting microphone permission…');
  try {
    run.context = new AudioContext();
    run.silentOutput = run.context.createGain();
    run.silentOutput.gain.value = 0;
    run.silentOutput.connect(run.context.destination);
    run.context.addEventListener('statechange', () => {
      if (active === run) log(`AudioContext ${run.context.state}`);
    });
    run.context.resume().catch(error => {
      if (active === run) log(`AudioContext resume failed (${describe(error)})`);
    });
  } catch (error) {
    log(`Audio meters unavailable (${describe(error)})`);
  }

  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    if (active !== run) {
      stream.getTracks().forEach(track => track.stop());
      return;
    }
    run.stream = stream;
    run.track = stream.getAudioTracks()[0];
  } catch (error) {
    if (active !== run) return;
    stop();
    const result = error.name === 'NotAllowedError' ? 'denied' : 'unavailable';
    setStatus(micStatus, `Microphone ${result} (${describe(error)})`);
    return;
  }

  setStatus(micStatus, 'Microphone granted.');
  for (const event of ['mute', 'unmute', 'ended']) {
    run.track.addEventListener(event, () => {
      if (active === run) log(`Microphone track ${event}`);
    });
  }
  ui.record.disabled = false;
  if (run.silentOutput) {
    run.local = monitorStream(run, run.stream);
    run.meterTimer = setInterval(() => {
      measure(run.local, ui['local-level']);
      measure(run.remote, ui['remote-level']);
    }, 100);
  }
  run.lastWall = Date.now();
  run.lastAudio = run.context?.currentTime;
  run.heartbeatTimer = setTimeout(() => pollHeartbeat(run), 1000);
  setStatus(rtcStatus, 'Connecting two local WebRTC peers…');
  try {
    await startLoopback(run);
  } catch (error) {
    if (active === run) setStatus(rtcStatus, `WebRTC failed (${describe(error)})`);
  }
}

function stop() {
  const run = active;
  if (!run) return;
  active = undefined;
  clearTimeout(run.heartbeatTimer);
  clearInterval(run.meterTimer);
  run.stream?.getTracks().forEach(track => track.stop());
  run.sender?.close();
  run.receiver?.close();
  ui.loopback.srcObject = null;
  run.context?.close().catch(error => log(`AudioContext close failed (${describe(error)})`));
  ui.start.disabled = false;
  ui.stop.disabled = true;
  ui.record.disabled = true;
  ui['local-level'].value = ui['remote-level'].value = 0;
  setStatus(micStatus, 'Microphone stopped.');
  setStatus(rtcStatus, 'WebRTC stopped.');
}

function record() {
  const run = active;
  if (!run?.stream) return;
  let recorder;
  try {
    recorder = new MediaRecorder(run.stream);
    recorder.start();
  } catch (error) {
    setStatus(recordStatus, `Recording failed (${describe(error)})`);
    return;
  }
  const chunks = [];
  const startTime = performance.now();
  ui.record.disabled = true;
  setStatus(recordStatus, 'Recording for 10 seconds…');
  const timeout = setTimeout(() => {
    if (recorder.state !== 'inactive') recorder.stop();
  }, recordMs);
  let failed = false;
  recorder.addEventListener('dataavailable', event => chunks.push(event.data));
  recorder.addEventListener('error', event => {
    failed = true;
    setStatus(recordStatus, `Recording failed (${describe(event.error)})`);
  });
  recorder.addEventListener('stop', () => {
    clearTimeout(timeout);
    if (active === run) ui.record.disabled = false;
    if (failed || (active && active !== run)) return;
    const clip = new Blob(chunks, { type: recorder.mimeType });
    if (!clip.size) {
      setStatus(recordStatus, 'Recording returned no audio data.');
      return;
    }
    if (playbackURL) URL.revokeObjectURL(playbackURL);
    playbackURL = URL.createObjectURL(clip);
    ui.playback.src = playbackURL;
    ui.playback.hidden = false;
    const elapsed = ((performance.now() - startTime) / 1000).toFixed(2);
    setStatus(recordStatus, `Recorded for ${elapsed}s (${clip.size} bytes). Press play to listen.`);
  });
}

ui.start.addEventListener('click', start);
ui.stop.addEventListener('click', stop);
ui.record.addEventListener('click', record);
ui.playback.addEventListener('playing', () => log('Playback started'));
ui.playback.addEventListener('ended', () => log(`Playback ended after ${ui.playback.currentTime.toFixed(2)}s of media`));
ui.playback.addEventListener('error', () => log(`Playback failed (${ui.playback.error.message})`));
ui.copy.addEventListener('click', async () => {
  try {
    await navigator.clipboard.writeText(ui.log.value);
    ui['copy-status'].textContent = 'Log copied.';
  } catch (error) {
    ui.log.focus();
    ui.log.select();
    ui['copy-status'].textContent = `Copy failed (${describe(error)}). The log is selected for manual copy.`;
  }
});

document.addEventListener('visibilitychange', () => log(`visibility ${document.visibilityState}`));
document.addEventListener('freeze', () => log('document freeze'));
document.addEventListener('resume', () => log('document resume'));
window.addEventListener('pagehide', stop);
log(`Page ready origin=${location.origin} secureContext=${isSecureContext} getUserMedia=${!!navigator.mediaDevices?.getUserMedia}`);
