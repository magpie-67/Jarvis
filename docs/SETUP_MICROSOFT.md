# Connect JARVIS to Outlook (inbox + calendar), read-only

A one-time setup. You register JARVIS with Microsoft so it gets an ID, then sign in once
from the laptop. After that JARVIS reads your inbox and calendar through Microsoft Graph.

- **Cost:** free. Registering an app costs nothing.
- **Time:** about 15 minutes.
- **What JARVIS can do afterwards:** read mail, read calendar. **Nothing else.** It can't send,
  delete or move mail, or create events, because it never asks Microsoft for those permissions.
  Microsoft enforces that limit, not just JARVIS's code.

---

## Step 0: Know which mailbox you are connecting

The Outlook *app* can show several accounts. JARVIS sees **only mailboxes Microsoft hosts**:

| The address you sign in with | What it is | JARVIS can read it? |
|---|---|---|
| `@outlook.com`, `@hotmail.com`, `@live.com` | Personal Microsoft account | Yes |
| Your own domain on **Microsoft 365 Business** | Work account | Yes |
| Gmail, iCloud, Yahoo etc. *added into* the Outlook app | Third-party mailbox | **No.** Graph can't see these. |

Pick the **one** Microsoft mailbox that holds your business mail and calendar. JARVIS connects
to one mailbox for now.

## Step 1: Get somewhere to register the app

Microsoft keeps app registrations inside a *directory* (also called a tenant).

**If you have Microsoft 365 Business:** you already have a directory. Go to Step 2 and sign
in with your Microsoft 365 **admin** account.

**If you only have a personal Outlook.com account:**
1. Go to **https://azure.microsoft.com/free** and sign up with that personal account.
   This creates a free directory called **Default Directory**.
2. Microsoft asks for a card **to verify your identity**. Registering an app doesn't
   charge it.
3. When it finishes, **don't create any resources, and don't click "Upgrade"**. JARVIS
   doesn't need anything that costs money.

## Step 2: Register JARVIS

1. Open **https://entra.microsoft.com** and sign in.
2. Got more than one directory? Click the **⚙ Settings** icon (top bar) →
   **Directories + subscriptions** → switch to the right one.
3. Left menu: **Entra ID → App registrations → + New registration**.
   (Older layout: *Identity → Applications → App registrations*.)
4. Fill in:
   - **Name:** `JARVIS (local)`
   - **Supported account types:** **Any Entra ID Tenant + Personal Microsoft accounts**
     (older wording: *"Accounts in any organizational directory … and personal Microsoft
     accounts"*). This choice works whether your mailbox is personal or work.
   - **Redirect URI:** leave it **empty**.
5. Click **Register**.
6. You land on the app's **Overview** page. Copy the **Application (client) ID**, a
   GUID like `1a2b3c4d-…`. You need it in Step 5.
   *Don't copy the "Directory (tenant) ID" by mistake.*

## Step 3: Allow sign-in with a code

JARVIS signs in by showing you a short code to type into a Microsoft page, so it never sees your
password. Microsoft calls this a *public client flow*, and it's off by default.

1. Left menu of your app: **Authentication**.
2. Find **Allow public client flows**. It's under *Advanced settings* at the bottom, or on
   the **Settings** tab in the newer layout.
3. Set it to **Yes** (or **Enabled**) → **Save**.

## Step 4: Give JARVIS read-only permissions

1. Left menu: **API permissions**. `User.Read` is already listed. Keep it.
2. **+ Add a permission → Microsoft Graph → Delegated permissions.**
3. Search and tick:
   - `Mail.Read`
   - `Calendars.Read`
   - `offline_access` (under *OpenId permissions*). This lets JARVIS stay signed in without
     asking you every hour.
4. Click **Add permissions**.

You should now have exactly four: **User.Read, Mail.Read, Calendars.Read, offline_access**.

**Don't add** `Mail.Send`, `Mail.ReadWrite`, `Calendars.ReadWrite`, or anything with *Write*
or *Send* in the name. **Don't create** a client secret or certificate. JARVIS doesn't use them.

*Work accounts only:* if your organisation blocks users from approving apps, click
**Grant admin consent for <your org>** on this page. Personal accounts skip this.

## Step 5: Put the ID in `.env` on your laptop

Open `Documents\jarvis\.env` in Notepad and add:

```
MS_CLIENT_ID=<the Application (client) ID from Step 2>
MS_TENANT=common
```

(If you chose *Personal accounts only* in Step 2, use `MS_TENANT=consumers` instead.)

## Step 6: Sign in once

PowerShell, in `Documents\jarvis`:

```powershell
py agent\data.py outlook-login
```

1. It prints something like:
   *"To sign in, use a web browser to open the page https://microsoft.com/devicelogin and
   enter the code ABCD-1234 to authenticate."*
2. Open that page, type the code, and pick **the mailbox from Step 0**.
3. Microsoft shows what JARVIS is asking for: *read your mail, read your calendars, maintain
   access*. Check that nothing says **send** or **write**, then click **Accept**.
4. Back in PowerShell: `Signed in as Harman Singh (…)`.

Your sign-in is saved in `Documents\jarvis\.secrets\outlook_token.json`. Treat that file like a
password: don't email it, upload it or commit it. It's already in `.gitignore`.

## Step 7: Test

```powershell
$env:JARVIS_DEMO="0"; py agent\data.py outlook-test
```

Expected: the number of events in the next 7 days, then your five latest emails (● = unread).

---

## If something goes wrong

| You see | Cause | Fix |
|---|---|---|
| `AADSTS7000218` … *client_assertion or client_secret* | Public client flows still off | Step 3: set **Allow public client flows** to Yes, Save |
| `AADSTS700016` or `AADSTS700038` | Wrong ID in `.env` | Copy the **Application (client) ID**, not the tenant ID |
| *"…does not exist in tenant"* / `AADSTS50020` | App set to single-tenant | Step 2: account type must include **Personal Microsoft accounts**, and `MS_TENANT=common` |
| *"Need admin approval"* | Work org blocks user consent | Step 4: **Grant admin consent** as the M365 admin |
| `✗ Outlook sign-in expired` | Token unused for a long time, or password changed | Run `outlook-login` again |
| Gmail/iCloud mail missing | Graph can't see third-party mailboxes | Expected. See Step 0 |

## Disconnect JARVIS at any time

- **Personal account:** https://account.microsoft.com → **Privacy** → *Apps and services*
  → JARVIS (local) → **Remove these permissions**.
- **Work account:** https://myapps.microsoft.com → profile → *Manage your apps* → revoke.
- Then delete `Documents\jarvis\.secrets\`.
- To remove the app completely: Entra → App registrations → JARVIS (local) → **Delete**.
