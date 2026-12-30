# Turn the PC on with Alexa, using your own skill

[Português](alexa.md)

With this you say **"Alexa, turn on Computer"**, or tap the button that turns the PC on in the phone
app, and the Echo wakes the PC over your home network. Alexa talks to your own cloud: no third-party
app and no monthly limit.

> **Before you start:** we haven't tried this on a real Echo yet. Amazon supports waking a PC in
> English (US, Australia and India), German, Spanish (Spain), Italian and Japanese; British English
> and Brazilian Portuguese are not on its list. Go as far as step 6 and test your voice. If it doesn't
> work, use the other way, with RemoteRelay and Voice Monkey, on the same screen of the app.

## What you need

- Your cloud running ([guide](cloud-and-phone.en.md)).
- An Echo on the same network as the PC, and the PC on a network **cable**, with Wake-on-LAN turned on
  in the BIOS and in the network card.
- A free [Amazon developer account](https://developer.amazon.com), **with the same login as your
  Echo**.
- An [AWS account](https://aws.amazon.com). This fits in the free tier, but signing up asks for a card.

Amazon may rename the screens below.

## 1. Create the skill

1. In the [Alexa console](https://developer.amazon.com/alexa/console/ask), create a skill. Name:
   **Gestão**. Language: the one your Echo uses. Type: **Smart Home**. Hosting: **Provision your own**.
2. On the **Smart Home** page, keep **Payload version** at **v3** and copy the **Skill ID**.
3. Under **Permissions**, turn on **Send Alexa Events**. Under **Alexa Skill Messaging**, click **Show**
   and copy the **Alexa Client Id**, which starts with `amzn1.application-oa2-client`, and the **Alexa
   Client Secret**. The Skill ID from the previous item is a different number, used only in step 3.

   ![The skill's Permissions page](../src/gestao/web/static/img/alexa/permissions.webp)

## 2. Generate the code in the app

On the PC, open **Integrations › Environments** and, on the row that turns the PC on, **With your own
skill**. Change the name to the one you will say, such as **Computer**, check the network card address,
paste the two codes from step 1 and generate the code. Then copy it.

The code carries a key that is only yours. Don't publish it.

## 3. Create the Lambda function

1. In the [AWS console](https://console.aws.amazon.com/lambda), pick the region at the top. This server
   talks to the Americas gateway, so use **US East (N. Virginia)**. Accounts in Europe, Asia and
   Australia use other gateways, which are not supported yet.
2. **Create function › Author from scratch**. Name: `gestao-alexa`. Runtime: the newest **Node.js**.
3. Under **Code**, open `index.mjs`, delete everything, paste the code and click **Deploy**.

   ![The function's code editor on AWS](../src/gestao/web/static/img/alexa/codigo.webp)

4. Under **Configuration › General configuration**, set the **Timeout** to **8 seconds**.

   ![The function's timeout on AWS](../src/gestao/web/static/img/alexa/tempo.webp)

5. **Add trigger › Alexa**, type **Smart Home**, and paste the **Skill ID**.

   ![The Add trigger screen on AWS](../src/gestao/web/static/img/alexa/gatilho.webp)

6. Copy the **Function ARN**, go back to the skill's **Smart Home** page, paste it in **Default endpoint**
   and save.

   ![The Copy ARN button on the function page](../src/gestao/web/static/img/alexa/arn.webp)

## 4. Link the account

Alexa requires a login in every smart home skill. Use Amazon's own:

1. In [Login with Amazon](https://developer.amazon.com/loginwithamazon/console/site/lwa/overview.html),
   create a **Security Profile** and copy its **Client ID** and **Client Secret**. They are not the ones
   from step 1.
2. In the skill, open **Account Linking** and fill in:

   | Field | Value |
   |---|---|
   | Authorization URI | `https://www.amazon.com/ap/oa` |
   | Access Token URI | `https://api.amazon.com/auth/o2/token` |
   | Client ID and Client Secret | the ones from the Security Profile |
   | Scope | `profile:user_id` |

3. Copy the **Redirect URLs** shown on that page. In the Security Profile, under **Web Settings**, paste
   all of them in **Allowed Return URLs** and save.

   ![The skill's Account Linking page](../src/gestao/web/static/img/alexa/linking.webp)

## 5. Enable it in the Alexa app

On your phone, go to **More › Skills & Games › Your Skills › Dev**, open **Gestão**, enable it and sign in.
Let it look for devices: your PC and **Botão do celular** (the phone button) show up.

The skill stays in your account only; you don't need to publish it.

## 6. Test your voice

Turn the PC off and say **"Alexa, turn on Computer"**. Go on only if it turns on.

## 7. The phone button

The button rings a pretend doorbell, and a routine of yours turns the PC on:

1. In the Alexa app, create a routine.
2. **When:** Smart Home › **Botão do celular** › pressed.
3. **Action:** Smart Home › your PC › turn on.

Amazon asks for 30 seconds between presses.

## If something doesn't work

| What happens | What to check |
|---|---|
| The skill won't enable | Is **Send Alexa Events** on? Are the codes in the app the ones from **Permissions**? |
| The login page shows an error | One of the **Redirect URLs** is missing in the Security Profile |
| No devices found | Are the **ARN** and the **Skill ID** right? Is the region N. Virginia? |
| Alexa says it's on, but the PC stays off | Is the PC on a cable? Is Wake-on-LAN on in the BIOS? Is the Echo on the same network? |
| You generated another code | The previous one stopped working: paste the new one in Lambda |

To undo it: delete the skill in the app, and delete the skill and the function in Amazon's consoles.
