# Deployment Runbook: Cloud Service

How to put the cloud service (M2) on a server. Do the sections in order. The design is in [the M2 plan](plans/cloud-m2/PLAN.md).

This file is public. Names such as `YOUR_BROKER_NAME` are placeholders. Write the real values only on the server and in your own notes, never in this repository.

[V] marks an outside fact that was not checked against its current documentation. Check it when you do the step. The units in `deploy/systemd/` have not yet run on a real server either.

## 1. What you need

| Item | Notes |
|---|---|
| Server | Ubuntu 24.04, 512 MB memory or more, a fixed public address. The broker files were tested with Mosquitto 2.0.18 |
| Broker name | A DNS name that points straight at the server. Not proxied by Cloudflare, because the proxy does not carry MQTT [V] |
| Cloudflare account | With a domain, for the tunnel and the login |
| Pushover | An account, and the app license for the phone |
| Heartbeat service | Any uptime service that gives an address to call and sends an email when the calls stop |
| Backup destination | Storage away from the server, with an upload command that needs no typing |
| Your PC | With this repository and its packages, `openssl`, `bash`, and `mosquitto_pub`. It makes the certificates and runs the simulator |
| Offline storage | An encrypted USB drive or similar, for the certificate authority |

## 2. Server setup

1. Open two inbound ports in the provider's firewall: SSH, from your address only if you can, and 8883 for the trailer. Open no web port.
2. Install the packages and turn on automatic security updates:

   ```sh
   sudo apt update && sudo apt upgrade
   sudo apt install mosquitto python3-venv git unattended-upgrades
   sudo dpkg-reconfigure unattended-upgrades
   sudo systemctl stop mosquitto
   ```

   The broker stays stopped until section 4.
3. Make the user and the settings folder:

   ```sh
   sudo useradd --system --user-group --home-dir /nonexistent --shell /usr/sbin/nologin tm-cloud
   sudo install -d -o root -g tm-cloud -m 750 /etc/trailer-monitor
   ```

4. Install the program. It belongs to root, so the service cannot change it:

   ```sh
   sudo git clone YOUR_REPOSITORY_ADDRESS /opt/trailer-monitor
   cd /opt/trailer-monitor
   sudo python3 -m venv venv
   sudo venv/bin/python -m pip install -r requirements.txt
   ```

## 3. Authority and certificates

Do this on your PC, not on the server. The scripts refuse a folder inside a git work tree.

```sh
deploy/ca/make_ca.sh ~/trailer-ca
deploy/ca/make_cert.sh ~/trailer-ca server YOUR_BROKER_NAME
deploy/ca/make_cert.sh ~/trailer-ca client tm-cloud
deploy/ca/make_cert.sh ~/trailer-ca client demo1
deploy/ca/make_cert.sh ~/trailer-ca client demo2
```

`demo1` and `demo2` are for the go-live checks. The real device is in section 11.

**The file `ca.key` never goes on the server or the trailer.** Whoever has it can make a certificate for any device and for the service. Move the folder to the offline storage when the go-live checks are done.

The authority is valid for 10 years and each certificate for 5 years. Put the end date in your calendar:

```sh
openssl x509 -in ~/trailer-ca/server-YOUR_BROKER_NAME.pem -noout -enddate
```

To replace a certificate, move the old pair away, run `make_cert.sh` again, copy the new pair, and restart the program that uses it.

If a certificate's private file is lost or stolen, the broker still accepts it until it ends. There is no revocation list. Make a new authority in a new folder, make every certificate again, and replace them all.

Copy these files to a private folder on the server, with `scp`: `ca.pem`, both `server-` files, and both `client-tm-cloud` files. In that folder, put them in place:

```sh
sudo install -o mosquitto -g mosquitto -m 644 ca.pem /etc/mosquitto/certs/ca.pem
sudo install -o mosquitto -g mosquitto -m 644 server-YOUR_BROKER_NAME.pem /etc/mosquitto/certs/server.pem
sudo install -o mosquitto -g mosquitto -m 600 server-YOUR_BROKER_NAME.key /etc/mosquitto/certs/server.key
sudo install -o root -g tm-cloud -m 640 ca.pem client-tm-cloud.pem client-tm-cloud.key /etc/trailer-monitor/
```

Then delete the copies from the private folder.

## 4. Mosquitto

The configuration replaces the packaged one. It has one listener, on port 8883, and refuses every client without a certificate from your authority.

```sh
cd /opt/trailer-monitor/deploy/mosquitto
sudo install -o root -g root -m 644 trailer-monitor.conf /etc/mosquitto/mosquitto.conf
sudo install -o mosquitto -g mosquitto -m 600 acl /etc/mosquitto/acl
sudo systemctl enable --now mosquitto
systemctl status mosquitto
sudo ss -ltnp | grep mosquitto
```

The last command must show port 8883 only.

- The common name of a certificate is the MQTT user, and also the client ID. Two programs that use the same certificate at the same time disconnect each other again and again.
- An MQTT 3.1.1 client is not told when a message is refused. Use MQTT 5 (`-V mqttv5`) to see a refusal.
- After a change of the configuration or a certificate, run `sudo systemctl restart mosquitto`. Retained messages survive this.

## 5. The service

1. Make the settings file. Only root reads it; systemd passes the values to the service:

   ```sh
   cd /opt/trailer-monitor
   sudo install -o root -g root -m 600 deploy/cloud.env.example /etc/trailer-monitor/cloud.env
   sudoedit /etc/trailer-monitor/cloud.env
   ```

2. Fill it in. Remove the leading `#` from each line that you use:

   | Name | Value |
   |---|---|
   | `TM_DEVICE_LABEL` | `demo1` until the go-live checks are done, then the real device's label |
   | `TM_CLOUD_DB` | `/var/lib/trailer-monitor/demo1.db`, then `/var/lib/trailer-monitor/cloud.db` |
   | `TM_CLOUD_BIND` | Leave out. The default is port 8080 on loopback |
   | `TM_MQTT_HOST` | `localhost`. The broker's certificate is valid for this name too |
   | `TM_MQTT_PORT` | Leave out. The default is 8883 |
   | `TM_MQTT_CA` | `/etc/trailer-monitor/ca.pem` |
   | `TM_MQTT_CERT` | `/etc/trailer-monitor/client-tm-cloud.pem` |
   | `TM_MQTT_CERT_PRIVATE` | `/etc/trailer-monitor/client-tm-cloud.key` |
   | `TM_ACCESS_TEAM`, `TM_ACCESS_AUD`, `TM_CONTROL_EMAILS` | Section 6 |
   | `TM_PUSHOVER_APP`, `TM_PUSHOVER_USER` | Section 7 |
   | `TM_HEARTBEAT_URL` | Section 8 |
   | `TM_BACKUP_DIR`, `TM_BACKUP_UPLOAD` | Section 9 |

   Never set `TM_AUTH_DEV_EMAIL` on a server. It turns the login check off.
3. Install the units:

   ```sh
   sudo cp deploy/systemd/tm-*.service deploy/systemd/tm-*.timer /etc/systemd/system/
   sudo systemctl daemon-reload
   ```

4. Fill in the settings of sections 6 to 9 now, and come back here before you start anything in them. The service does not start without the login settings.
5. Check the settings. The function `tm` runs a program as the service's user with the service's settings:

   ```sh
   tm() { sudo systemd-run --pipe --wait --quiet -p User=tm-cloud \
       -p EnvironmentFile=/etc/trailer-monitor/cloud.env \
       -p WorkingDirectory=/opt/trailer-monitor \
       /opt/trailer-monitor/venv/bin/python "$@"; }
   tm -m cloud check-env
   ```

   It must print `OK`. Otherwise it prints one word for each gap: `dev_login`, `no_login_check`, `no_alerts`, `no_heartbeat`, `no_backup`, `no_control_user`. It does not check the broker settings.
6. Start the service and read its log:

   ```sh
   sudo systemctl enable --now tm-cloud
   journalctl -u tm-cloud -n 20
   ```

   The log must show `connected to the MQTT broker`. Without a broker connection, or without `TM_MQTT_HOST`, the service still runs: it logs the error, tries again, and the dashboard shows the notice `broker_down`.

To update the program later:

```sh
cd /opt/trailer-monitor
sudo systemctl start tm-backup
sudo git pull --ff-only
sudo venv/bin/python -m pip install -r requirements.txt
sudo systemctl restart tm-cloud
```

Also compare the files in `deploy/` with the installed copies.

## 6. Cloudflare Tunnel and Access

The menu names and commands of Cloudflare are [V].

Set up the login before the tunnel, so that the dashboard is never open.

1. In Cloudflare Zero Trust, add a self-hosted Access application for `YOUR_DASHBOARD_HOSTNAME`, the whole site, with no path left out.
2. Add one Allow policy that lists the approved email addresses. Use the one-time code by email as the login method. Add no Bypass policy.
3. Copy the application's audience tag to `TM_ACCESS_AUD`. Set `TM_ACCESS_TEAM` to the team name only, without the rest of the address.
4. Set `TM_CONTROL_EMAILS` to the addresses that may change the mode, change thresholds, and acknowledge alarms, separated by commas. Every other approved address can only view.
5. Install `cloudflared` on the server from Cloudflare's package source. Then:

   ```sh
   cloudflared tunnel login
   cloudflared tunnel create trailer-monitor
   cloudflared tunnel route dns trailer-monitor YOUR_DASHBOARD_HOSTNAME
   sudo mkdir -p /etc/cloudflared
   sudo cp /opt/trailer-monitor/deploy/cloudflared/config.yml.example /etc/cloudflared/config.yml
   sudoedit /etc/cloudflared/config.yml
   ```

   `create` prints the tunnel's ID and the path of its private file. Move that file to `/etc/cloudflared/`, owned by root with mode 600, and write its new path in the configuration.
6. Start the tunnel:

   ```sh
   sudo cloudflared service install
   systemctl status cloudflared
   ```

7. When the tunnel runs, delete the account-level file that `cloudflared tunnel login` left on the server, by default `~/.cloudflared/cert.pem` of the user that ran it. It can create and delete tunnels in the Cloudflare account. The running tunnel needs only its own private file [V]. To manage tunnels later, log in again and delete the file again.
8. After the service runs, open the dashboard in a private browser window. The Cloudflare login must appear first. An address that is not on the list must not get in.

## 7. Pushover and the phone

1. Install the Pushover app, sign in, and buy the license.
2. On the Pushover site, create an application, for example "Trailer". Copy its code to `TM_PUSHOVER_APP`, and your user code to `TM_PUSHOVER_USER`.
3. Let alerts sound in silent mode [V]:
   - iPhone: in the Pushover app's settings, turn on Critical Alerts for emergency priority, and allow them when the phone asks.
   - Android: let Pushover override Do Not Disturb, and turn battery optimization off for it.
4. When the service runs, the dashboard must not show the notice `alerts_not_configured`.

What to expect:

| Case | Message |
|---|---|
| Critical alarm | Repeats every 60 s until acknowledged, for up to 50 minutes. If the alarm is still active then, a new one starts |
| Warning | One normal message. After 30 minutes without acknowledgement it is sent again as a repeating one |
| Alarm clears | The repeats stop, and one quiet message says cleared |

An acknowledgement on the phone or on the dashboard counts for both.

**Repeats after an acknowledgement.** If Pushover accepts a repeating message but its answer is lost on the way back, the service sends a second one. The service never learned the receipt of the first, so it cannot cancel it. The phone may then repeat for up to 50 minutes after you acknowledged. Acknowledge the other message in the app too.

Pushover gives no delivery guarantee. The dashboard always shows every open alarm.

## 8. Heartbeat

The service calls an outside address every 5 minutes while it is healthy and connected to the broker. If the server dies, the calls stop and the outside service tells you.

1. In the heartbeat service, create a check with a period of 5 minutes and a grace time of 10 minutes.
2. Let it notify you by email, not through Pushover, so that one failure cannot hide the other.
3. Copy the address to `TM_HEARTBEAT_URL`. Treat it as private: anyone who knows it can keep the check quiet.

## 9. Backup and restore

### Backup

1. Set `TM_BACKUP_DIR` to `/var/lib/trailer-monitor/backups`. The units let the service write only below `/var/lib/trailer-monitor`.
2. Set `TM_BACKUP_UPLOAD` to the upload command. `{file}` stands for the backup file. The command runs without a shell, so `~`, `$`, and `|` do not work. Use full paths. The unit hides `/home` and `/root`, so keep the tool's own settings file in `/etc/trailer-monitor`, owner root, group `tm-cloud`, mode 640. A tool that must rewrite its settings file needs it below `/var/lib/trailer-monitor` instead.
3. Give the upload login the right to add files only, if the destination allows it. A break-in on the server then cannot delete old backups.
4. After the service has started once, make the first backup and turn on the nightly timer:

   ```sh
   sudo systemctl start tm-backup
   journalctl -u tm-backup -n 5
   sudo systemctl enable --now tm-backup.timer
   systemctl list-timers tm-backup.timer
   ```

   The log must say `uploaded`. Check that the file is at the destination.

The server keeps the newest 7 backups. A failed backup sends no message: look at `systemctl status tm-backup` once a month.

### Restore drill

Do this once before go-live, and once a year. It does not touch the running service. On your PC, download one backup from the destination, then in this repository:

```sh
python3 -m cloud.backup check BACKUP_FILE
gunzip -c BACKUP_FILE > /tmp/drill.db
TM_AUTH_DEV_EMAIL=you@example.com python3 -m cloud serve --clock data --db /tmp/drill.db --label demo1
```

The first command must print `the backup is good`. The last one shows the stored data at `http://localhost:8080`, on your PC only: with `--clock data` it runs the web server alone, without the broker and alerts. Use the label of the backup. Stop it with Ctrl+C, then delete `/tmp/drill.db` and any `/tmp/drill.db-*`.

### Real restore

Copy the backup file to the server. Then, as root (`sudo -i`), with the full path of the backup file:

```sh
systemctl stop tm-cloud
cd /var/lib/trailer-monitor
mkdir -p old && mv cloud.db* old/
gunzip -c BACKUP_FILE > cloud.db
chown tm-cloud:tm-cloud cloud.db && chmod 600 cloud.db
systemctl start tm-cloud
```

Always stop the service before you move or delete a database file, and move the `-wal` and `-shm` files with it. When the dashboard looks right, delete the folder `old`.

## 10. Go-live checks

Do these with `TM_DEVICE_LABEL` set to `demo1`, so that no simulated data mixes with the real trailer's.

On your PC, make a git-ignored `.env` file from `sim/mqtt.env.example`: the broker's name, label `demo1`, and full paths of `ca.pem`, `client-demo1.pem`, and `client-demo1.key`. Load it:

```sh
set -a; . ./.env; set +a
```

1. **Pushover.** The license is bought, and the phone is set to sound in silent mode (section 7).
2. **Settings.** `tm -m cloud check-env` prints `OK` on the server (section 5).
3. **Memory.** After one day of running, on the server:

   ```sh
   free -m
   systemctl status tm-cloud mosquitto cloudflared | grep -E 'Loaded|Memory'
   ```

   With all three running, `free` must show at least 100 MB available of the 512 MB [P]. The service is stopped and restarted if it passes 200 MB. If memory is short, use a larger server.
4. **Simulator.** On your PC:

   ```sh
   python3 -m sim run smoke --start now --speed 60 --sink mqtt
   ```

   The dashboard shows changing values during the 40 seconds, and no new rejected messages.
5. **Permissions.** On your PC, use the second certificate:

   ```sh
   try() { mosquitto_pub -V mqttv5 -q 1 -d -h "$TM_MQTT_HOST" -p 8883 --cafile "$TM_MQTT_CA" \
       --cert ~/trailer-ca/client-demo2.pem --key ~/trailer-ca/client-demo2.key -m test -t "$1"; }
   try tm/demo1/status
   try tm/demo2/in/mode
   try tm/demo2/live
   ```

   The first two must be refused as not authorized (MQTT reason code 135). The third must be accepted. Without `--cert` and `--key`, the connection itself must fail.
6. **Critical alarm.** Put the phone in silent mode. On your PC:

   ```sh
   python3 -m sim run event_load --start now --speed 60 --sink mqtt
   ```

   This takes 8 minutes. A few warnings come first. After about 7 minutes "battery critical" sounds and repeats. Let it repeat twice, then acknowledge it on the phone. Within a minute the dashboard shows it as acknowledged, and the repeats stop. The run leaves alarms open. Before a second run, stop the service, delete `demo1.db` and its `-wal` and `-shm` files, and start the service again.
7. **Heartbeat.** Run `sudo systemctl stop tm-cloud` on the server. The heartbeat service sends an email when its period and grace time have passed. Start the service again.
8. **Restore.** Do the restore drill in section 9.

Then change to the real trailer:

1. On the server, stop the service: `sudo systemctl stop tm-cloud`.
2. In the settings file, set `TM_DEVICE_LABEL` to the real label and `TM_CLOUD_DB` to `/var/lib/trailer-monitor/cloud.db`.
3. Delete the test data: `sudo sh -c 'rm -f /var/lib/trailer-monitor/demo1.db*'`. Delete the test backups here and at the destination.
4. Delete the broker's stored test messages: stop Mosquitto, delete `/var/lib/mosquitto/mosquitto.db`, and start it.
5. Start the service. Until the trailer first reports, the dashboard has no data.
6. Destroy the private files of `demo1` and `demo2`, or keep them offline with the authority. The broker accepts them until they end, but only for their own topics.

## 11. A device certificate for M4

1. Choose the device's label: letters, digits, `_`, and `-` only. It is visible in topics, so do not use a serial number, a place, or a name. Never use `tm-cloud`: that name has the service's permissions.
2. On the PC with the authority:

   ```sh
   deploy/ca/make_cert.sh ~/trailer-ca client YOUR_DEVICE_LABEL
   ```

3. The device needs three files: `ca.pem`, `client-YOUR_DEVICE_LABEL.pem`, and `client-YOUR_DEVICE_LABEL.key`. Enter them at the device over a cable. Never put them in the firmware source, a firmware image, or this repository. The private file is an EC key on the curve P-256.
4. Set `TM_DEVICE_LABEL` on the server to the same label and restart the service. No change of the broker's permissions is needed.
5. The device connects to the broker name on port 8883 with TLS 1.2 or newer and must check that the broker's certificate names it. It needs a correct clock to check the dates.
6. Delete the copy on the PC after the device works. If the device is lost or stolen, replace the authority as in section 3.
