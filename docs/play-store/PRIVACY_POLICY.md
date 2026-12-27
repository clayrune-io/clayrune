# Clayrune — Privacy Policy

**Effective date:** 2026-12-27
**App name:** Clayrune
**Developer:** Clayrune
**Contact:** leviran1@gmail.com

This privacy policy explains what data the Clayrune Android app
("the app") handles and how.

## Summary

The app is a client for a server you run yourself. It has no analytics
and no advertising, and we do not receive your prompts, files or voice.
Two things go somewhere other than your own server: if you start voice
mode, your microphone audio goes to Google's Gemini service, and the app
contacts our sign-in service to keep your phone paired.

## What you provide to the app

To connect, you supply the following on first launch (typically by
scanning a QR code from your own Clayrune dashboard):

- **Tunnel URL** — the address of your self-hosted Mission Control
  server (e.g. `https://yourname.clayrune.io`).
- **Cloudflare Access service-token credentials** (Client ID + Client
  Secret) — used by the app to authenticate every request to your
  server.

These values are stored locally on your device using Android's
EncryptedSharedPreferences, backed by the Android Keystore. They never
leave your device except as HTTP headers sent to the tunnel URL you
configured.

## What the app sends, and where

Every request the app makes goes to the tunnel URL you configured.
That URL points at a Cloudflare Tunnel that you (or the Clayrune
control plane on your behalf) provisioned, which forwards traffic to
your own Mission Control server.

The app also contacts these services:

- **Clayrune's sign-in service** (`api.clayrune.io`), if your phone was
  paired with a Clayrune sign-in: the app sends its pairing token to
  renew the session. It sends no prompts, files or audio there.
- **Google's Gemini service**, only while you use voice mode: your
  microphone audio, and text about the chat you are talking about, go to
  Google to produce the spoken conversation. Nothing is sent until you
  start voice mode, and it stops when you end it. Google handles this
  data under its own terms.

Specifically, the app does **not** send data to:
- Analytics services (Firebase Analytics, Google Analytics, etc.).
- Advertising networks.
- Crash reporting services.

## Permissions

- **INTERNET** — required to reach your tunnel URL.
- **POST_NOTIFICATIONS** (Android 13+) — used only if you opt in to
  push notifications from your own server.
- **RECORD_AUDIO** and **MODIFY_AUDIO_SETTINGS** — used only for voice
  dictation and voice mode, after Android asks you. Dictation uses the
  speech recognition service on your phone, which may process audio
  online under that service's own terms. Voice mode sends audio to
  Google's Gemini service. We never receive your audio.
- **Storage** (Android 9 and older only) — used to save files you
  download from your dashboard.

The app does **not** request:
- Camera (the QR scanner is provided by Google Play Services in a
  separate process; the app itself never accesses the camera).
- Location.
- Contacts.

## Third-party services

The app depends on the following Google Play Services modules that
run in their own sandboxed processes outside the app:

- **Google Play Services Code Scanner** (`play-services-code-scanner`)
  — used only when you tap "Scan QR" on the setup screen. The scanner
  runs in a separate process; the QR's contents are returned to the
  app but no image data is transmitted off the device.
- **Firebase Cloud Messaging** (`firebase-messaging`) — used only if
  you opt in to push notifications. Your device's FCM token is sent
  to YOUR Mission Control server (the tunnel URL you configured), not
  to us.

## Data deletion

You can fully remove all data the app stores by:
1. Long-pressing the top-left corner of the dashboard for 1.5 seconds
   to surface the reset dialog and clearing your credentials, OR
2. Going to Android Settings → Apps → Clayrune → Storage → **Clear
   data**, OR
3. Uninstalling the app.

Any of these completely wipes the locally stored tunnel URL and CF
Access credentials.

## Children

The app is not directed at children under 13. Because the app
collects no data, no special handling for children is needed beyond
this disclosure.

## Changes to this policy

If we ever start collecting data (we don't plan to), we'll publish a
new version of this policy at the same URL and bump the "Effective
date" above. There is no in-app mechanism to notify you of changes —
this is consistent with the no-backend posture.

## Contact

Questions or concerns: **leviran1@gmail.com**
