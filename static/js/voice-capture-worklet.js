// Input is converted to mono 16 kHz PCM in short, transferable frames.
class VoiceCapture extends AudioWorkletProcessor {
  constructor() {
    super();
    this.frame = new ArrayBuffer(640);
    this.offset = 0;
    this.phase = 0;
    this.sum = 0;
    this.samples = 0;
  }

  process(inputs) {
    const channel = inputs[0]?.[0];
    if (!channel) return true;
    let bytes = new DataView(this.frame);
    for (const sample of channel) {
      this.sum += sample;
      this.samples++;
      this.phase += 16000;
      if (this.phase < sampleRate) continue;
      this.phase -= sampleRate;
      const average = Math.max(-1, Math.min(1, this.sum / this.samples));
      bytes.setInt16(this.offset, average * (average < 0 ? 32768 : 32767), true);
      this.sum = this.samples = 0;
      this.offset += 2;
      if (this.offset < this.frame.byteLength) continue;
      this.port.postMessage(this.frame, [this.frame]);
      this.frame = new ArrayBuffer(640);
      bytes = new DataView(this.frame);
      this.offset = 0;
    }
    return true;
  }
}

registerProcessor('clayrune-voice-capture', VoiceCapture);
