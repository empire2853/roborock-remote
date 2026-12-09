# Robot vacuum remote

Control a Roborock vacuum without a smartphone:

- **Laptop:** a password-protected web page with big buttons, plus tick boxes for choosing rooms.
- **Texting:** text a free Google Voice number, e.g. `clean kitchen and bedroom`, and get a reply.

It runs on Google Cloud's free tier, so nothing at home has to stay plugged in. It talks to the robot through Roborock's own cloud, using the open-source [python-roborock](https://github.com/python-roborock/python-roborock) library, the same one Home Assistant uses.

```
 her phone --text--> Google Voice --email--> robot's Gmail --notify--> this app --> Roborock cloud --> robot
                 <-----text------          <----reply email------------'
 her laptop --browser--> this app (web page) --> Roborock cloud --> robot
```

## Text commands

| Text | What happens |
|---|---|
| `clean` | Cleans the whole house |
| `clean kitchen` / `clean kitchen and living room` / just `kitchen` | Cleans only those rooms |
| `stop` | Pauses where it is |
| `home` | Goes back to the dock |
| `status` | Replies with what it's doing and the battery level |
| `rooms` | Lists the room names |
| `find` | Makes it beep |
| `run <routine name>` | Runs a routine you made in the Roborock app |
| `help` | Lists the commands |

Room names come from the map in the Roborock app. Partial names work (`living` → Living Room). Capital letters and punctuation don't matter. Texts from numbers that aren't on the allow list are ignored. A text that arrives more than 15 minutes late is not acted on; she gets a reply asking her to send it again.

---

## Setup (about an hour, once)

You need a computer with Python 3.11+ for steps 1, 4 and 5. After that, everything runs in the cloud.

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
```

### 1. Check the robot works (5 minutes, do this first)

```bash
python scripts/roborock_setup.py you@your-roborock-email.com
```

Roborock emails you a code; type it in. The script then **only reads** from the robot (it doesn't move it) and prints:

- ✅ the robot, its model and battery level. If you see ❌ instead, stop here; this robot isn't supported yet.
- the rooms, each with a number and a name. If names are missing, you'll fill in `ROOM_NAMES` in step 5.
- any routines you've made in the Roborock app.

It saves your login to `roborock_user_data.json`. **Keep that file private.** It works like a password, and `.gitignore` already keeps it out of git.

### 2. Google Cloud project (free, but needs a card on file)

1. Go to <https://console.cloud.google.com>, create a project (e.g. `robot-vacuum`), and note its **project ID**.
2. Link a billing account. Google requires one even for the free tier; at this usage the bill is $0 (see [Cost](#cost)).
3. Install the [gcloud CLI](https://cloud.google.com/sdk/docs/install) and run `gcloud auth login`.

*Skip steps 3 and 4 if you only want the laptop page.*

### 3. Google Voice number

1. Create a **new Gmail account** just for the robot, e.g. `ourrobotvacuum@gmail.com`.
2. Signed in as that account, go to <https://voice.google.com> and pick a free number. Google asks you to verify an existing US phone number; your own phone is fine. If your number is already linked to another Google Voice account, Google may ask you to unlink it there first.
3. In Google Voice, open **Settings → Messages** and turn on **"Forward messages to email"**.
4. Save the new number in your wife's phone as "Robot".

### 4. Let the app use the robot's Gmail

In the Google Cloud console, for the same project:

1. **APIs & Services → Library**: enable the **Gmail API**.
2. **APIs & Services → OAuth consent screen** (also called "Google Auth Platform"): user type **External**. Fill in an app name, e.g. "Robot vacuum", and your email. Add the robot Gmail under **Test users**.
3. Then click **Publish app** so it's "In production". *Important:* if you skip this, Google expires the login after 7 days and texting stops working. You don't need Google to verify the app; it's only for you.
4. **APIs & Services → Credentials → Create credentials → OAuth client ID**, type **Desktop app**. Download the JSON file and save it in this folder as `client_secret.json`.
5. Run:
   ```bash
   python scripts/gmail_setup.py client_secret.json
   ```
   A browser opens. Sign in as the **robot Gmail**. Google warns "Google hasn't verified this app"; click **Advanced → Go to Robot vacuum**. That's expected, because it's your own app. The script prints `GMAIL_CLIENT_ID`, `GMAIL_CLIENT_SECRET` and `GMAIL_REFRESH_TOKEN`.

### 5. Settings

```bash
cp .env.example .env
```

Fill in `.env`:

- `GCP_PROJECT`: the project ID from step 2.
- `ROBOROCK_EMAIL`: your Roborock account email.
- `WEB_PASSWORD`: the password she'll type on the laptop page.
- `ALLOWED_NUMBERS`: her number, plus yours if you like.
- The three `GMAIL_*` values from step 4.
- `ROOM_NAMES`: only needed if step 1 showed rooms without names, e.g. `16=Kitchen,17=Bedroom`.

### 6. Deploy

```bash
./deploy.sh
```

The first run takes about 5 minutes and ends with her page's address, e.g. `https://robot-vacuum-xxxxx.a.run.app`. Run it again any time you change `.env` or the code.

### 7. Try it

- Text `help` to the Google Voice number. A reply should arrive in about 10–30 seconds.
- Text `status`.
- On her laptop, open the address, enter the password and **bookmark it**. She stays logged in for a year.

---

## Cost

| Part | Cost |
|---|---|
| Google Voice number | Free |
| Gmail | Free |
| Cloud Run (the app) | Free tier: 2 million requests/month; this uses a few hundred |
| Pub/Sub, Cloud Scheduler | Free tier |
| Secret Manager | 6 secrets are free; this uses exactly 6. Each re-deploy that changes a value adds a version, a few cents at most. |
| Cloud Build / Artifact Registry | Free tier covers occasional deploys |

## Good to know

- **Speed:** if nobody has used it for a while, the first command takes about 10–20 seconds while the app starts and connects to the robot. After that it's quicker. Texts add a few seconds for the Google Voice → Gmail hop.
- **Google Voice keeps the number** as long as it's used. Replying to texts counts as use, but if nobody texts it for about 3 months, Google may reclaim it.
- **If Roborock logs you out** (rare, e.g. after a password change), replies will say the robot can't be reached. Delete `roborock_user_data.json`, re-run step 1, then `./deploy.sh`.
- **Logs:** `gcloud run services logs read robot-vacuum --region us-east1`
- **Unofficial API:** python-roborock isn't made by Roborock. If Roborock changes their cloud, update the version in `requirements.txt` and re-deploy.

## Security

- The page needs the password and limits wrong guesses. Sessions are signed cookies.
- A text only does something if Gmail confirms it really came from Google Voice **and** the sender is on `ALLOWED_NUMBERS`.
- The Roborock login, the Gmail token and the passwords live in Google Secret Manager, never in the code.
- The Gmail access is limited to the robot's own Gmail account, not yours.

## Development

```bash
pip install -r requirements-dev.txt
pytest
```
