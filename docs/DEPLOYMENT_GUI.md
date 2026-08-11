# GUI-Based Deployment Guide (Click-by-Click)

This guide deploys the platform using **web consoles and graphical tools** — no
command-line expertise assumed. It walks you through creating a cloud VM from a
provider's website, connecting to it, and bringing the platform up, mostly by
pointing and clicking. Where a few commands are unavoidable (installing
software on a server always needs a terminal), each command is given verbatim
with an explanation of exactly what it does.

> **What you'll end up with:** a running dashboard you open in your browser at
> `http://<your-server-ip>:8080`, with demo incidents you can click through.

There are three phases:
1. **Create a server** (cloud console — pure GUI)
2. **Connect and install** (a browser-based terminal + copy-paste)
3. **Use the dashboard** (pure GUI in your browser)

---

## Phase 1 — Create a server (GUI, no terminal)

Pick one provider. The steps are equivalent; use whichever account you have.

### Option A — DigitalOcean (simplest GUI)

1. Sign in at **cloud.digitalocean.com**.
2. Top-right **Create** → **Droplets**.
3. **Choose Region:** pick one near you.
4. **Choose an image:** **Ubuntu 24.04 (LTS)**.
5. **Choose Size:**
   - For the demo (`core` profile): **Basic → Regular → 2 GB / 1 CPU**.
   - For real LLM (`ai` profile): **8 GB / 4 CPU** or larger.
6. **Authentication:** choose **Password** (easiest) and set a strong root
   password, or add an SSH key if you have one.
7. Click **Create Droplet**. After ~1 minute you'll see its **IP address** —
   copy it.

### Option B — AWS EC2

1. Sign in to the **AWS Console** → search **EC2** → **Launch instance**.
2. **Name:** `aiops-platform`.
3. **Application and OS Image:** **Ubuntu Server 24.04 LTS**.
4. **Instance type:** `t3.small` (2 GB) for `core`, `t3.large`+ for `ai`.
5. **Key pair:** create/download one (you'll use it to connect), or choose
   "Proceed without a key pair" if you'll use EC2 Instance Connect.
6. **Network settings → Edit → Add security group rules:**
   - Type **Custom TCP**, Port **8080**, Source **My IP** (dashboard)
   - Type **Custom TCP**, Port **8000**, Source **My IP** (API)
   - Keep SSH (22) from **My IP**.
7. **Launch instance.** Open the instance → copy its **Public IPv4 address**.

### Option C — Azure / Google Cloud

Same idea: create a **VM**, image **Ubuntu 24.04**, size **2 GB+ RAM**, and in
the **networking/firewall** section **allow inbound TCP 8080 and 8000 from your
IP**. Copy the public IP when it's ready.

> **Firewall reminder (all providers):** you must open **8080** and **8000** to
> your own IP, or your browser can't reach the dashboard. Restrict to *your* IP
> — don't open to the whole internet.

---

## Phase 2 — Connect and install

### 2.1 Open a terminal to the server (GUI options)

You don't need a local terminal app — every provider has a browser-based one:

- **DigitalOcean:** open your Droplet → **Access** → **Launch Droplet Console**.
  A terminal opens in your browser; log in as `root` with the password you set.
- **AWS:** select the instance → **Connect** → **EC2 Instance Connect** →
  **Connect**. A terminal opens in your browser.
- **Azure:** VM → **Connect** → **Bastion** (or **Serial console**).
- **Google Cloud:** VM instances → **SSH** button → **Open in browser window**.

You now have a black terminal window in your browser, connected to the server.

### 2.2 Get the project onto the server

You have two GUI-friendly options:

**Option 1 — Upload the zip (no git needed).** If you were given
`aiops-platform.zip`, use your provider's file-upload in the console, or run:
```bash
# in the browser terminal:
sudo apt-get update && sudo apt-get install -y unzip
# then upload aiops-platform.zip via the console's upload button, then:
unzip aiops-platform.zip && cd aiops-platform
```

**Option 2 — Clone from your git repo:**
```bash
sudo apt-get update && sudo apt-get install -y git
git clone <your-repo-url> aiops-platform && cd aiops-platform
```

### 2.3 Run the one-command installer

Paste this single line. It installs Docker, configures everything, starts the
platform, loads demo data, and checks health — all automatically:

```bash
sudo ./scripts/install.sh --profile core
```

*(For real LLM output instead of the deterministic stub, use
`sudo ./scripts/install.sh --profile ai --model llama3.1:8b` on an 8 GB+ VM.)*

Wait for it to finish (first run pulls images and builds — a few minutes). When
it's done it prints a box with your dashboard URL, the login accounts, and a
command to create a demo incident.

### 2.4 (Optional) Turn on Teams + PostHog

Edit the config with the built-in text editor:
```bash
nano .env
```
Arrow down to the notification/analytics section, set values (see
`docs/INTEGRATIONS.md` for the click-by-click Teams and PostHog setup), press
**Ctrl+O, Enter** to save and **Ctrl+X** to exit, then:
```bash
docker compose -f infrastructure/docker-compose.yml --profile core up -d
```

---

## Phase 3 — Use the dashboard (pure GUI)

### 3.1 Open it

In your browser go to:
```
http://<your-server-ip>:8080
```
(Use the IP you copied in Phase 1.)

### 3.2 Sign in

Use a demo account (change these before any real use):
- **operator** / `operator_dev_password` — can run analysis + approve fixes
- **admin** / `admin_dev_password` — full control
- **viewer** / `viewer_dev_password` — read-only

### 3.3 Create a demo incident (two ways)

**GUI way:** in the dashboard, go to **Settings** → **Simulate incident
scenarios** → click **Trigger** on **Scenario B**. Wait a few seconds.

**Terminal way:** back in the browser terminal:
```bash
docker compose -f infrastructure/docker-compose.yml exec backend \
  python -m app.observability.generator --scenario B --minutes 30 --run-pipeline
```

### 3.4 Walk the incident

1. Click **Incidents** in the left sidebar → open the new incident.
2. On the incident page (this is the main screen), click, in order:
   - **Generate summary** — a plain-language summary appears, labelled
     *AI-GENERATED ANALYSIS*, with its evidence and uncertainties.
   - **Run RCA** — ranked root-cause hypotheses with confidence bars and
     supporting/contradicting evidence.
   - **Recommend remediation** — one or more suggested fixes, each marked
     *RECOMMENDED* and requiring approval.
3. On a recommendation: pick the action, click **Approve**, then **Execute in
   sandbox**. A green **change report** appears showing what changed (e.g.
   `db_connections → 40`) and the validation steps checked off.
4. Scroll to see the **timeline** and **audit trail** fill in.

If you enabled Teams, cards for the incident and the executed remediation
appear in your channel as you go.

---

## Everyday operations (GUI + copy-paste)

All of these run in the browser terminal:

| Task | Command |
|---|---|
| See it's healthy | open `http://<ip>:8000/api/v1/health` in a browser |
| View live logs | `docker compose -f infrastructure/docker-compose.yml logs -f backend` |
| Stop (keep data) | `docker compose -f infrastructure/docker-compose.yml --profile core down` |
| Start again | `docker compose -f infrastructure/docker-compose.yml --profile core up -d` |
| Update to new version | `git pull && docker compose -f infrastructure/docker-compose.yml --profile core up -d --build` |
| Back up the database | `docker compose -f infrastructure/docker-compose.yml exec -T postgres pg_dump -U aiops aiops \| gzip > backup-$(date +%F).sql.gz` |

---

## Managing Docker visually (optional)

If you prefer a **graphical** way to see containers, logs, and status instead of
the terminal, install **Portainer** — a web UI for Docker:

```bash
docker volume create portainer_data
docker run -d -p 9443:9443 --name portainer --restart=always \
  -v /var/run/docker.sock:/var/run/docker.sock \
  -v portainer_data:/data portainer/portainer-ce:latest
```

Open `https://<your-server-ip>:9443`, set an admin password, and you get a
point-and-click view of every container: start/stop, view logs, inspect health
— no terminal needed for day-to-day monitoring. (Open port **9443** to your IP
in the provider's firewall first.)

---

## Troubleshooting the GUI path

- **Browser can't load `:8080`** → the firewall rule for port 8080 isn't open to
  your IP. Re-check Phase 1's networking/security-group step.
- **Installer says "permission denied"** → you missed `sudo`. Re-run
  `sudo ./scripts/install.sh --profile core`.
- **"Cannot connect to the Docker daemon"** → wait a few seconds after install
  and retry; Docker is still starting.
- **Everything else** → see `docs/TROUBLESHOOTING.md`.

For the command-line-first version of this guide, resource sizing tables, and
production hardening, see `docs/DEPLOYMENT.md`.
