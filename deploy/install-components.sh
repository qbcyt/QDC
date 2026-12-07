#!/bin/sh
# Installs only portable components; never reloads Asterisk or starts services.
set -eu
[ "$(id -u)" = 0 ] || { echo "Run as root on a dedicated Debian test host"; exit 1; }
src=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
[ ! -e /opt/qdc ] && [ ! -e /etc/qdc ] && [ ! -e /var/lib/qdc-notify ] || { echo "Existing installation; stop to avoid overwriting"; exit 1; }
[ ! -e /etc/systemd/system/qdc-voice.service ] && [ ! -e /etc/systemd/system/qdc-contacts.service ] && [ ! -e /etc/systemd/system/qdc-relay.service ] && [ ! -e /etc/systemd/system/qdc-notify.service ] && [ ! -e /etc/systemd/system/qdc-notify.timer ] || exit 1
command -v python3 >/dev/null
command -v systemctl >/dev/null
python3 -c 'import sys; assert sys.version_info >= (3,10)'
id qdc >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin qdc
install -d -m 0755 /opt/qdc
install -d -o root -g qdc -m 0750 /etc/qdc
for f in voice_bridge.py voice_config.py voice_policy.py phone_delivery_policy.py contact_gate.py audio_relay.py dtmf_inband.py sms_codec.py qdc_health.py qdc_notify.py notify_queue.py asterisk_preflight.py sip_setup.py requirements.txt; do
    install -m 0644 "$src/$f" "/opt/qdc/$f"
done
install -m 0755 "$src/sms_agi.py" /opt/qdc/sms_agi.py
python3 -m venv /opt/qdc/.venv
/opt/qdc/.venv/bin/pip install --requirement /opt/qdc/requirements.txt
install -m 0640 -o root -g qdc "$src/deploy/voice.env.example" /etc/qdc/voice.env
install -m 0640 -o root -g qdc "$src/deploy/contacts.env.example" /etc/qdc/contacts.env
install -m 0600 -o qdc -g qdc /dev/null /etc/qdc/realtime.key
install -m 0644 "$src/deploy/qdc-voice.service" /etc/systemd/system/qdc-voice.service
install -m 0644 "$src/deploy/qdc-contacts.service" /etc/systemd/system/qdc-contacts.service
install -m 0640 -o root -g qdc "$src/deploy/relay.env.example" /etc/qdc/relay.env
install -m 0644 "$src/deploy/qdc-relay.service" /etc/systemd/system/qdc-relay.service
install -d -m 0700 -o qdc -g qdc /var/lib/qdc-notify
install -m 0644 "$src/deploy/qdc-notify.service" /etc/systemd/system/qdc-notify.service
install -m 0644 "$src/deploy/qdc-notify.timer" /etc/systemd/system/qdc-notify.timer
systemctl daemon-reload
echo "Installed components only. Configure local secrets and review docs before starting."
