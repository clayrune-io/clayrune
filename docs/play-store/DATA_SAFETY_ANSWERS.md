# Clayrune — Data Safety form answers

Pre-filled answers for the Play Console **Data Safety** section
(App content → Data safety). Two data types are collected, both only in
optional voice mode: voice recordings, and text about the chat. Every other
type is "No", because the app talks to the user's own server.

---

## 1. Data collection and security

### Does your app collect or share any of the required user data types?

**Yes.** Optional voice mode (since 1.7.5) sends microphone audio, and text
about the chat, to Google's Gemini service. Google's
[Data safety guidance](https://support.google.com/googleplay/android-developer/answer/10787469)
counts data the app sends off the device as collected, including data sent to
a third party. See §2 for the two types to declare.

Everything else the user types or opens goes to the **user's own server** at a
URL they configured, and Clayrune does not receive it. We do not declare that
traffic as collected. Google's page does not name the self-hosted case, so this
is our reading of the rule.

Sign-in details go to the user's own tunnel URL, and the pairing token goes to
Clayrune's sign-in service (`api.clayrune.io`) to renew the session.

### Is all of the user data collected by your app encrypted in transit?

**Yes.** All traffic to the user's tunnel URL goes over HTTPS via
Cloudflare's Tunnel infrastructure. The app does not permit cleartext
HTTP (`android:usesCleartextTraffic="false"`, Capacitor config
`cleartext: false`).

### Which methods of account creation does your app support?

**My app does not allow users to create an account.** The app only pairs with
a Clayrune the user already runs.

### Do you provide a way for users to request that their data is deleted? (optional)

**No.** The only data declared here is voice mode audio and text, which goes to
Google's Gemini service. Clayrune does not hold it and cannot delete it, so
"Yes" would claim more than we can do. Google keeps it under its own terms.

Users can still remove what the app stores on the phone (long-press reset,
Clear data, or uninstall), and chats and files stay on their own server.

---

## 2. Data types — each question and answer

When the form asks about each data type, the answer is **"No, my app
doesn't collect or share this type of user data"** for all of these
except Audio files and App activity:

- **Personal info** (name, email, address, phone, etc.) — No
- **Financial info** — No
- **Health and fitness** — No
- **Messages** — No
  - *Rationale*: chat prompts the user types in the app go to the
    user's own server, not a third party. See §1 above.
- **Photos and videos** — No
- **Audio files** — **Yes, "Voice or sound recordings" only** (since
  1.7.5; every other audio type is No)
  - Collected: **Yes**. Google counts any data the app sends off the
    device, including to a third party. Optional voice mode streams the
    microphone to Google's Gemini service (`static/js/voice-gemini.js`).
  - Shared: **No**. The user starts voice mode and expects the audio to
    be sent (Google's user-initiated exemption). Google's page does not
    name this case, so this is our reading of the rule.
  - Required or optional: **Optional**. Purpose: **App functionality**.
  - Processed ephemerally: answer **No**. We cannot vouch for how long
    Google keeps it.
- **Files and docs** — No
- **Calendar** — No
- **Contacts** — No
- **App activity** — **Yes, "Other user-generated content" only** (every
  other type here is No)
  - Collected: **Yes**. Voice mode sends Gemini text about the chat, such as
    the agent's replies, so it can talk about them.
  - Shared: **No**, on the same user-initiated reading as Audio above.
  - Required or optional: **Optional**. Purpose: **App functionality**.
  - Processed ephemerally: **No**.
- **Web browsing** — No
- **App info and performance** (crash logs, diagnostics) — No
  - *Rationale*: no Crashlytics, no analytics SDK. Crashes are not
    reported anywhere.
- **Device or other IDs** — No
  - *Rationale*: FCM push token (if user opts in to push
    notifications) is sent to the user's own server, not to us. See
    §1 above.

---

## 3. If Play insists on a "Messages" disclosure because of the chat-input UI

If a reviewer pushes back on "Messages = No" because the app's
primary UI surfaces chat-style input, use this exact response:

> Chat input is sent to the user's own self-hosted server at a URL the
> user configures. Clayrune does not receive it. The one exception is
> optional voice mode, which the user starts: it sends microphone audio
> and text about the chat to Google's Gemini service. Both are declared
> in this form, as voice recordings and other user-generated content.

If they still insist, mark "Messages — collected — not shared, used
for App functionality, optional".

---

## 4. Security practices section

When the form asks about security practices:

- **Data is encrypted in transit**: **Yes** (HTTPS via CF Tunnel)
- **You provide a way for users to request that their data be
  deleted**: **No** (see §1)
- **Committed to follow the Play Families Policy**: skip — only
  required for apps targeting children
- **Independent security review**: **No** (and that's fine for an
  app of this size)

---

## 5. Privacy policy URL

`https://clayrune.io/privacy`

(Live with the Android section since 2026-12-27. The page is in the website
project; `docs/play-store/PRIVACY_POLICY.md` is the longer version. Change both
together.)
