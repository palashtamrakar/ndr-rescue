'use strict';
// One audio call between two browsers, used by the customer's page and by the console. The sound goes from one
// browser to the other, encrypted. Our server only passes on the two connection texts.

class AudioCall {
  // Browsers give the microphone only to a secure page: https, or localhost.
  static possible() {
    return Boolean(window.isSecureContext && window.RTCPeerConnection && navigator.mediaDevices?.getUserMedia);
  }

  constructor(servers, { connected, failed }) {
    this.player = new Audio();
    this.closed = false;
    this.link = new RTCPeerConnection({ iceServers: servers });
    this.link.addEventListener('track', (event) => {
      this.player.srcObject = new MediaStream([event.track]);
      this.player.play().catch(() => { /* the page was tapped to get here, so browsers allow this */ });
    });
    this.link.addEventListener('connectionstatechange', () => {
      if (this.closed) return;
      if (this.link.connectionState === 'connected') connected();
      if (this.link.connectionState === 'failed') failed();
    });
  }

  // The customer's side: the text that asks for a call.
  async offer() {
    await this.useMicrophone();
    await this.link.setLocalDescription(await this.link.createOffer());
    return this.ready();
  }

  // The desk's side: the text that answers it.
  async answer(offer) {
    await this.link.setRemoteDescription({ type: 'offer', sdp: offer });
    await this.useMicrophone();
    await this.link.setLocalDescription(await this.link.createAnswer());
    return this.ready();
  }

  accept(answer) {
    return this.link.setRemoteDescription({ type: 'answer', sdp: answer });
  }

  async useMicrophone() {
    let sound;
    try {
      sound = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
    } catch (error) {
      error.microphone = true;
      throw error;
    }
    this.sound = sound;
    if (this.closed) this.close(); // hung up while the browser was asking
    else for (const track of sound.getTracks()) this.link.addTrack(track, sound);
  }

  // Waits until the browser knows its own addresses, so one text is enough. A slow server is not waited for.
  async ready() {
    if (this.link.iceGatheringState !== 'complete') {
      await new Promise((done) => {
        setTimeout(done, 2500);
        this.link.addEventListener('icegatheringstatechange', () => {
          if (this.link.iceGatheringState === 'complete') done();
        });
      });
    }
    return this.link.localDescription.sdp;
  }

  mute(yes) {
    for (const track of this.sound?.getTracks() || []) track.enabled = !yes;
  }

  close() {
    this.closed = true;
    for (const track of this.sound?.getTracks() || []) track.stop();
    this.link.close();
    this.player.srcObject = null;
  }
}
