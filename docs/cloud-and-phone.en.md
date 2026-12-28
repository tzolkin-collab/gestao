# Cloud and phone

[Português](nuvem-e-celular.md)

With a server of your own, the app sits on your phone's home screen and your data stays at hand
with the PC off. Set aside about 20 minutes the first time.

## What changes with the PC on or off

| On the phone | PC on | PC off |
|---|---|---|
| Screens | the whole app, same as on the PC | tasks, projects and finance |
| Notes | yes | through the AI chat, those already synced |
| AI | the ones on your PC, on your subscription | Gemini, with your API key |
| Notifications | yes | yes |

The PC never accepts a connection from outside: it asks the server whether the phone has requests.

The phone follows its own language. To switch with the PC off, open the menu ›
**Settings** › **Language**; with the PC on, the app uses the language chosen in its Settings.

## 1. Get a server and a domain

- **Server:** any Linux with 2 GB of memory, with
  [Docker installed](https://docs.docker.com/engine/install/) and ports 80 and 443 free.
- **Domain:** a subdomain works, such as `gestao.yoursite.com`. In your domain's panel, create an
  **A** record with the server's IP. Without a domain there is no https, and without https the
  phone can't install the app or show notifications.

## 2. Run the command on the server

1. On the PC, open **Integrations › See what is left to set up, step by step › Your cloud server**.
2. Type the domain and generate the command.
3. Sign in to the server over SSH, paste the command and wait for the word **Ready**.

The command carries only a public code for this PC. The database passwords and the key that
protects the secrets are created on the server, in the folder's `.env` file: **keep a copy of it**.

## 3. Connect the PC

Back on the same screen, press **Test and connect**. The app checks that the server accepts this
PC and only then saves the address. Your data starts going up right after.

## 4. Connect the phone

1. On the PC, in **Integrations › Environments**, press **Connect device**. An 8-letter code
   shows up; it lasts 10 minutes and works once.
2. On the phone, open the server's address and type the code.
3. **iPhone:** in Safari, Share › **Add to Home Screen**. **Android:** in Chrome, menu ›
   **Install app**.
4. Open it from the new icon and turn notifications on in **Integrations › Environments › Phone
   notifications**. On iPhone, notifications only work from the icon, not from Safari.

## 5. AI with the PC off (optional)

In **Integrations › Artificial intelligence**, add a key from
[Google AI Studio](https://aistudio.google.com/apikey). It is encrypted before it goes to your
server's database.

## Look after the server

In the server's `gestao-servidor` folder:

| To | Run |
|---|---|
| Update | `git pull && ./instalar.sh` |
| Back up the database | `./copia.sh` |
| Turn off without losing anything | `docker compose down` |

Lost a phone? On a device that is still connected, with the PC off, open the menu ›
**Settings** › **Connected devices** and tap **Disconnect** next to the lost one.

## If something doesn't work

- **The command ends saying the address hasn't answered:** the domain doesn't point to the server
  yet (this can take a few hours), or ports 80 and 443 are closed or in use.
- **The app says the server did not accept this PC:** the command was generated in another
  installation of the app. Generate it again on this PC and run it on the server; the other
  devices keep working.
- **The phone's code doesn't work:** it expires in 10 minutes. Generate another.
- **None of that:** `docker compose logs --tail 40` shows what the server is complaining about.
