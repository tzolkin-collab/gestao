# Tzolkin Gestão

[Português](README.md) · **English**

**Tasks, projects, finances, notes and the AIs you already use, in one open app that runs on your computer.**

![Home screen of Tzolkin Gestão](docs/imagens/inicio-en.png)

The data is yours: a SQLite database and a folder of Markdown notes, on your machine. The AIs read and write there, and every change is kept in the history with the name of who made it and an undo button.

> "Gestão" is Portuguese for "management". The app is made in Brazil. The screens are in English or Portuguese; see [what is still only in Portuguese](#what-is-still-only-in-portuguese).

## What it does

- **Organises your work.** Tasks, projects, calendar, contacts, meetings, goals and cash flow, with tables, boards and filters.
- **Talks to your AIs.** Claude Code and Antigravity through your own subscription, any service through an API key, or a model running on your PC.
- **Keeps your notes.** Markdown with `[[links]]`, search and a graph. It is an ordinary folder: open it in Obsidian if you like.
- **Goes with you on the phone.** With a server of your own, the app sits on your home screen and keeps working with the PC off.
- **Looks the way you want.** [Your own name, logo and colours](docs/personalizar.md), and [new apps in the Marketplace](docs/pacotes.md) made by you, by an AI or brought in from an HTML page.
- **Speaks with you, if you want.** Atom is a voice assistant for Windows that listens and answers without sending your audio anywhere.

| AI | Tasks |
|---|---|
| ![Chat with the AIs](docs/imagens/ia-en.png) | ![Tasks by due date](docs/imagens/tarefas-en.png) |

## Install

You need [Python 3.12 or newer](https://www.python.org/downloads/) and [Git](https://git-scm.com/downloads).

**Windows**, in PowerShell:

```powershell
git clone https://github.com/tzolkin-collab/gestao.git
cd gestao
powershell -ExecutionPolicy Bypass -File .\instalar.ps1
```

The app opens by itself and stays on your desktop and in the Start menu. To see everything filled in with made-up data, add `-Exemplos` to the last command. The installer's messages are in Portuguese.

**macOS and Linux:**

```sh
git clone https://github.com/tzolkin-collab/gestao.git
cd gestao
./instalar.sh
.venv/bin/python -m gestao
```

Then open `http://127.0.0.1:8400` in your browser. The app's own window, the widgets, the wallpaper and Atom only exist on Windows.

**Language:** the app follows your browser or Windows. To choose, open **AI › Settings › General › Language**.

**Update:** run `git pull` and the installer again. Your data and keys stay as they are.

## Set up

The app works as soon as it opens. Turn on the rest when you need it, on the setup screen (**Integrations**, then the link to what is still missing), which explains each step and saves the keys for you:

![Setup screen](docs/imagens/configurar-en.png)

| Part | What you get | What you need |
|---|---|---|
| Your AIs | chat, agents and scheduled runs | a subscription or an API key |
| Cloud server | your data on the phone with the PC off | a Linux server and a domain |
| Phone app | home screen icon and notifications | the cloud server |
| Google | calendar, files and contacts | a Google account |
| WhatsApp | chats inside the app | an Evolution API |
| Stripe | charges in finance | a Stripe account |
| Voice and transcription | dictation, audio to text and Atom | 2 GB of disk |

Prefer the terminal? `python -m gestao.verificar`, with the Python in the `.venv` folder, tells you what is ready and what is missing.

## On the phone and in the cloud

The server is a [separate repository](https://github.com/tzolkin-collab/gestao-servidor) and starts with one command, which the app writes for you. The [cloud and phone guide](docs/cloud-and-phone.en.md) goes from the domain to the icon on your home screen.

- **[Widgets](docs/widgets.en.md):** Today, on the desktop, and the iPhone one, with pictures of each step.
- **[Turn the PC on with Alexa](docs/alexa.en.md):** by voice or from the phone, with your own skill.

## Security and privacy

- The app only answers your own computer and has no login. Do not open its port to the network: to use it from outside, use the server.
- Keys are kept in the `.env` file, in the app folder. The screen never shows a saved key.
- What you write to an AI goes to the company behind it. For nothing to leave the PC, use a local model.
- The AIs do not delete records, and only you send WhatsApp messages.
- Found a vulnerability? See [SECURITY.md](SECURITY.md).

## Common problems

| What happened | What to do |
|---|---|
| Windows does not let the installer run | Use the full command, with `-ExecutionPolicy Bypass` |
| "Falta o Python" (Python is missing) even though it is installed | Open another terminal. If it persists, reinstall with **Add python.exe to PATH** ticked |
| The AI does not appear or does not answer | Sign in through its own program (`claude auth login`) and reopen the app |
| Google stopped syncing | While your Google app is in testing, the authorisation expires in 7 days. Connect again or publish your app in Google Cloud |
| The phone does not open the server | Run `docker compose logs --tail 40` on the server and see the [guide](docs/cloud-and-phone.en.md#if-something-doesnt-work) |

## What is still only in Portuguese

- The voice assistant, which listens and speaks in Brazilian Portuguese.
- The apps that come in the Marketplace, the sample data and the lists created on first run (rename them in **Options**).
- The installer, the guides in `docs/`, the code and its comments.
- Amounts are always in Brazilian reais (R$).

Want to help? The English text lives in [`src/gestao/idiomas/en.json`](src/gestao/idiomas/en.json), and `python -m gestao.i18n en` lists what is missing. Another language is another file in that folder. See [CONTRIBUTING.md](CONTRIBUTING.md).

## For developers

[Technical guide](docs/tecnico.md) · [Parts of the system](docs/partes.md) · [Create a Marketplace app](docs/pacotes.md) · [Contributing](CONTRIBUTING.md) (guides in Portuguese)

The app is Python (FastAPI and SQLite), with plain JavaScript screens and no build step. The server is written in Rust. The heavy parts of the app are also moving to Rust, one at a time ([rust/](rust/README.md)).

## Licence

[AGPL-3.0](LICENSE), with the terms in [NOTICE](NOTICE): you may use, change, distribute and charge for it. Whoever distributes a modified version, or offers it over a network, publishes its code.
