# Widgets: how to turn them on and use them

[Português](widgets.md)

There are two: **Today**, on the Windows desktop, and the **iPhone** one, on the home screen and the
lock screen. The pictures use sample data.

## On the PC: the Today widget

<img src="imagens/widgets/hoje-en.png" width="300" alt="Today widget with the schedule, tasks and coming days">

### Turn it on

In the app, open **Marketplace › Parts of the app** and switch on **Today widget**. You can also use
the app's icon near the Windows clock: right-click it and tick the widget (that menu is in
Portuguese: **Widget Hoje**).

![Parts of the app with the Today widget on](imagens/widgets/ligar-en.png)

### Use it

| To | Do this |
|---|---|
| Complete a task | Click the circle next to it |
| Create a task for today | Type in **New task for today** and press Enter |
| Open a task or meeting in the app | Click its name |
| Open the app | Click the arrow in the top corner |
| Move it | Drag it by the date. Its place and size are remembered |
| Resize it | Pull the edge |
| Close it | Switch it off where you switched it on |

It updates by itself when something changes in the app.

### With the 3D wallpaper on

Today moves inside the wallpaper, behind the icons. You can't type there, so a new task opens in this
small box, near the mouse:

<img src="imagens/widgets/nova-tarefa-en.png" width="380" alt="Small box to type the new task">

## On the iPhone

It needs the cloud ([guide](cloud-and-phone.en.md)) and **Scriptable**, a free app from the App
Store. Android has no widget yet; use notifications there.

![The widget sizes on the iPhone](imagens/widgets/iphone-en.png)

*Drawn with the widget's own script. On the iPhone, the font is Apple's.*

### Install it

<img src="imagens/widgets/instalar-en.png" width="300" alt="The widget page on the phone, with the button that copies the script">

1. Install **Scriptable** from the App Store.
2. Open the app on the iPhone and go to the widget page. With the PC on, it is in **Integrations ›
   Environments**. With the PC off, in **menu › Settings › Home screen widget**.
3. Tap the button that copies the widget script.
4. In Scriptable, tap **+**, paste it and name it **Gestão**.
5. On the home screen, hold an empty spot, tap **Edit › Add Widget**, and pick **Scriptable** and a
   size.
6. Hold the new widget, tap **Edit Widget** and choose **Gestão** under **Script**.

On the lock screen: hold the screen, tap **Customize**, add a Scriptable widget and pick the same
script.

### Show one thing only

In **Edit Widget**, type one of these words in **Parameter**:

| Word | Shows |
|---|---|
| (empty) | The day's summary |
| `tasks` | Only tasks |
| `meetings` | Only meetings |
| `finance` | Only money |

You can have several, each with its own word.

### If something doesn't work

| What you see | What to do |
|---|---|
| **Key turned off** | Copy the script again on the widget page and paste over the old one. Copying again turns the previous key off |
| **offline** | The iPhone has no internet; it shows the day's last summary |
| **new script in Gestão** | There is a new version: copy it again and paste over the old one |
| It takes long to update | The iPhone decides when; it usually takes about 15 minutes |

The script's key only reads the day's summary: it can't open the app or change anything.
