# Setting up WhatsApp for roomio alarms

This guide is for the person who will set up roomio's WhatsApp account at Meta.
You do not need to be a programmer. Just go step by step.

## What is this all about?

Hotels want to get alarm messages in WhatsApp. For example: "The gateway in room 305 is offline".

roomio will send these messages from **one WhatsApp number that belongs to roomio**.
Meta (the company that owns WhatsApp) does not let programs send messages from a normal phone.
So we need a special **WhatsApp Business account** at Meta. It is like a mailbox for robots.

When you finish, you will give the developer **two secret things**:

1. a **Phone number ID** (a long number, like `1295729336966479`);
2. an **access token** (a very long password that starts with `EAA...`).

With these two things the roomio server can send messages. That's it!

## Before you start: get these ready

| What | Why |
|---|---|
| A Facebook account of a real person (you) | Meta lets you in only with a personal account. Nobody else will see it. |
| The company's official documents: legal name, address, tax number, website | Meta checks that roomio is a real company. |
| A company email on the roomio domain (like `name@room.io`) | Meta may send a check code to it. |
| **A phone number for WhatsApp** | Read the rules below. |
| A company bank card | Meta charges money for every message. |
| 1–2 hours of time, and then a few days of waiting | Meta checks some things by hand. |

**Rules for the phone number:**

- It must **not** be used in the normal WhatsApp app or the WhatsApp Business app.
  If it is, delete that WhatsApp account on the phone first (Settings → Account → Delete account).
- It must be able to get an SMS or a phone call, so Meta can send a code to it once.
- It can be a normal mobile number or an office landline.
- After the setup, **never** install WhatsApp with this number on a phone. It would stop working for roomio.

## Step 1. Create a business portfolio (the "company house")

A business portfolio is the house where everything of roomio at Meta lives.

1. Go to **business.facebook.com** and log in with your Facebook account.
2. Click **Create an account** (or **Create a business portfolio**).
3. Type the company name exactly as in the official documents, your name and the company email.
4. Confirm the email: open the letter from Meta and click the button.

✅ Done when you see the roomio business portfolio home page.

> If roomio already has a business portfolio, do not make a second one. Ask to be added to it as an **admin**.

## Step 2. Verify the business (prove that roomio is real)

1. In the business portfolio open **Settings** → **Security Center** (sometimes it is called **Business info**).
2. Find **Business verification** and click **Start verification**.
3. Fill in the legal name, address, phone and website. Upload a document if Meta asks
   (for example, the company registration certificate).
4. Choose how to get the check code (email, phone or SMS) and type it in.

⏳ Meta checks this by hand. It usually takes from 1 to 5 working days. You can continue with the next steps while you wait.

## Step 3. Create an app (the "robot's key holder")

The app is the thing that lets the roomio server talk to WhatsApp.

1. Go to **developers.facebook.com** and log in with the same Facebook account.
2. If Meta asks, click **Get started** and register as a developer (it is free, it takes a minute).
3. Click **My Apps** → **Create app**.
4. Name: `roomio alarms`. Contact email: the company email.
5. When Meta asks what the app is for, choose **Connect with customers through WhatsApp**
   (or the type **Business**, if you see the old screen).
6. Connect it to the **roomio business portfolio** from Step 1.
7. Click **Create app**.

✅ Done when you see **WhatsApp** in the left menu of the app.

## Step 4. Create the WhatsApp Business account and add the phone number

1. In the app open **WhatsApp** → **API Setup** (or **Quickstart**).
2. Meta gives you a free **test number** first. Ignore it: it can only write to 5 phones.
3. Click **Add phone number**.
4. Fill in:
   - **Display name**: `roomio`. This is the name people see in WhatsApp.
     It must look like the company name, otherwise Meta says no.
   - **Category**: Technology (or Software / IT).
   - **Description**: "Alarm notifications for hotel staff".
5. Type the phone number and choose **Text message** or **Phone call**. Type the code you get.
6. If Meta asks for a **6-digit PIN** (two-step verification), make one up, write it down in a safe place.
   The developer may need it later.

⏳ Meta checks the display name. This can take from a few hours to 2 days.

✅ Done when the number shows the status **Connected** (in **WhatsApp Manager** → **Phone numbers**).

## Step 5. Add a payment method (who pays)

Meta charges a small fee for every message roomio sends. Without a card, messages do not go out.

1. Go to **business.facebook.com** → **Settings** → **Billing and payments**
   (or open **WhatsApp Manager** → **Overview** → **Add payment method**).
2. Choose the roomio **WhatsApp Business account**.
3. Add the company bank card and pick the currency.

✅ Done when the WhatsApp account shows a payment method.

## Step 6. Create the message template (the "letter form")

WhatsApp does not let a robot write anything it wants. It only lets it fill in a **form that Meta approved before**.
The form has gaps like `{{1}}`, and roomio fills them in for every alarm.

1. Open **WhatsApp Manager** → **Message templates** → **Create template**.
2. **Category**: **Utility**. (Not Marketing! Utility is for useful service messages.)
3. **Name**: `alarm_summary` — exactly like this, small letters, with the underscore.
4. **Language**: **English** (just "English", **not** "English (US)" and not "English (UK)").
5. Leave the header, footer and buttons empty.
6. Copy this text into **Body**. Copy it exactly, letter by letter, with the line breaks:

   ```
   Hello, this is an alarm update from roomio for {{1}}.
   New alarms: {{2}}. Cleared alarms: {{3}}.
   Most important: {{4}}
   Please open the roomio panel for details.
   ```

7. Meta asks for an example for each gap. Type these:

   | Gap | Example |
   |---|---|
   | `{{1}}` | `Grand Hotel` |
   | `{{2}}` | `2` |
   | `{{3}}` | `1` |
   | `{{4}}` | `🔴 14.10 09:12 · 512 — Gateway GW-3 is offline` |

8. Click **Submit**.

⏳ Meta checks the template. Usually from a few minutes to 1 day.

✅ Done when the template status is **Active** (or **Approved**).

> ⚠️ Do not change the name, the language or the order of the gaps. If they are different, roomio's messages
> are refused. If Meta says no, do not try to fix it yourself: send the reason to the developer.

## Step 7. Make the permanent token (the "forever password")

The token on the **API Setup** page works only for 24 hours. We need one that never expires.
For that we create a **system user**: a robot worker inside the business portfolio.

1. Go to **business.facebook.com** → **Settings** → **Users** → **System users**.
2. Click **Add**. Name: `roomio-server`. Role: **Admin**. Click **Create system user**.
3. Click **Assign assets** (or **Add assets**):
   - choose **Apps** → `roomio alarms` → turn on **Full control** (Manage app);
   - choose **WhatsApp accounts** → the roomio WhatsApp account → turn on **Full control**.
   Click **Save changes**.
4. Click **Generate new token**.
5. Choose the app `roomio alarms`.
6. **Token expiration**: **Never**.
7. Tick these two permissions:
   - `whatsapp_business_messaging`
   - `whatsapp_business_management`
8. Click **Generate token**.
9. **Copy the token right now** and keep it in the company password manager.
   Meta shows it **only once**. If you lose it, just make a new one (the old one keeps working until you remove it).

> 🔒 The token is like the key to roomio's house. Anybody who has it can send messages and roomio pays for them.
> Never put it in a chat, an email, a screenshot or a shared document.

## Step 8. Find the Phone number ID

1. Go to **developers.facebook.com** → your app → **WhatsApp** → **API Setup**.
2. In the **From** list choose the **roomio number** (not the test number).
3. Under it you see **Phone number ID**: a long row of digits. Copy it.

> ⚠️ The Phone number ID is **not** the phone number. The phone number looks like `+998 90 123-45-67`.
> The Phone number ID looks like `1295729336966479`. The developer needs the ID.

## Step 9. Give the two things to the developer

Send the developer, **through the company password manager** (not a chat, not email):

| Name | What it looks like |
|---|---|
| Phone number ID | `1295729336966479` |
| Access token | `EAA...` (very long) |

Also tell the developer:

- that the template `alarm_summary` is **Active**;
- the 6-digit PIN from Step 4, if you made one;
- the **App secret**, if the developer asks for it: app → **App settings** → **Basic** → **App secret** → **Show**.
  It is a secret too, so use the password manager.

🎉 That's all! The developer puts these into the server, sends a test message, and you are done.

## Good to know

- **A new number starts small.** At first it can write to only **250 different people a day**.
  If people don't block or report it, Meta raises the limit step by step: 1,000, then 10,000, then 100,000.
- **Be nice, or WhatsApp gets angry.** If many people block the roomio number or click "Report",
  Meta lowers its **quality rating**, and it may block the number for all hotels.
  So hotels must add only their own staff who agreed to get these messages.
- **Every message costs money.** Meta sends the bill to the payment method from Step 5.
  roomio limits how many messages each hotel can send per day.
- **Meta often moves buttons.** If a button has another name or sits somewhere else, look for the same words
  (for example "System users", "Message templates", "Phone numbers") or ask the developer.

## Checklist

- [ ] Business portfolio created (Step 1)
- [ ] Business verification sent, then approved (Step 2)
- [ ] App `roomio alarms` created (Step 3)
- [ ] Phone number added, display name `roomio` approved, status **Connected** (Step 4)
- [ ] Payment method added (Step 5)
- [ ] Template `alarm_summary`, Utility, English, status **Active** (Step 6)
- [ ] System user `roomio-server` with a token that never expires (Step 7)
- [ ] Phone number ID copied (Step 8)
- [ ] Phone number ID and token given to the developer through the password manager (Step 9)
