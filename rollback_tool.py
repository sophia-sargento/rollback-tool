"""
Automated Network Change Rollback Tool
--------------------------------------
1. Backs up the device's running-config using NETCONF (get-config).
2. Applies three configuration changes using NETCONF (edit-config).
3. If any change fails, restores the original state and verifies it.
4. Reports every important step to a Webex Teams room.

Usage:
    python rollback_tool.py                     # normal run
    python rollback_tool.py --simulate-failure  # makes change #3 invalid on purpose (for the demo)

Required environment variables:
    DEVICE_HOST, DEVICE_USER, DEVICE_PASS, WEBEX_TOKEN, WEBEX_ROOM_ID
"""

import argparse
import datetime
import logging
import os
import sys
import xml.etree.ElementTree as ET

import requests
from ncclient import manager

# ----------------------------------------------------------------------
# Constants
# ----------------------------------------------------------------------
NC_NS = "urn:ietf:params:xml:ns:netconf:base:1.0"
NATIVE_NS = "http://cisco.com/ns/yang/Cisco-IOS-XE-native"
NS = {"nc": NC_NS, "native": NATIVE_NS}

NEW_HOSTNAME = "RollbackLab"
LOOPBACK_ID = "99"
BACKUP_DIR = "backups"
WEBEX_URL = "https://webexapis.com/v1/messages"

log = logging.getLogger("rollback_tool")


# ----------------------------------------------------------------------
# Connection
# ----------------------------------------------------------------------
def connect():
    """Open a NETCONF session to the device using environment variables."""
    needed = ["DEVICE_HOST", "DEVICE_USER", "DEVICE_PASS"]
    missing = [name for name in needed if not os.environ.get(name)]
    if missing:
        raise RuntimeError(f"Missing environment variables: {', '.join(missing)}")

    return manager.connect(
        host=os.environ["DEVICE_HOST"],
        port=830,
        username=os.environ["DEVICE_USER"],
        password=os.environ["DEVICE_PASS"],
        hostkey_verify=False,       # lab use only
        look_for_keys=False,
        allow_agent=False,
        device_params={"name": "iosxe"},
        timeout=30,
    )


# ----------------------------------------------------------------------
# Backup
# ----------------------------------------------------------------------
def backup_config(m):
    """Save the running-config to a timestamped XML file. Returns (filename, xml_text)."""
    xml_text = m.get_config(source="running").data_xml
    os.makedirs(BACKUP_DIR, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = os.path.join(BACKUP_DIR, f"backup_{stamp}.xml")
    with open(filename, "w", encoding="utf-8") as f:
        f.write(xml_text)
    log.info("Backup saved to %s", filename)
    return filename, xml_text


def get_hostname(xml_text):
    """Read the hostname out of a saved config. Returns None if not found."""
    root = ET.fromstring(xml_text)
    node = root.find(".//native:native/native:hostname", NS)
    return node.text if node is not None else None


def loopback_exists(xml_text, loopback_id=LOOPBACK_ID):
    """Check whether the loopback interface we plan to create already exists."""
    root = ET.fromstring(xml_text)
    for lo in root.findall(".//native:native/native:interface/native:Loopback", NS):
        name = lo.find("native:name", NS)
        if name is not None and name.text == loopback_id:
            return True
    return False


# ----------------------------------------------------------------------
# The three changes
# ----------------------------------------------------------------------
def build_changes(simulate_failure=False):
    """Return the three changes as a list of (description, config_xml)."""
    change1 = f"""
<config xmlns="{NC_NS}">
  <native xmlns="{NATIVE_NS}">
    <hostname>{NEW_HOSTNAME}</hostname>
  </native>
</config>"""

    change2 = f"""
<config xmlns="{NC_NS}">
  <native xmlns="{NATIVE_NS}">
    <interface>
      <Loopback>
        <name>{LOOPBACK_ID}</name>
        <ip>
          <address>
            <primary>
              <address>10.99.99.1</address>
              <mask>255.255.255.255</mask>
            </primary>
          </address>
        </ip>
      </Loopback>
    </interface>
  </native>
</config>"""

    # "descriptionn" (extra n) is an invalid element, so the device rejects it.
    tag = "descriptionn" if simulate_failure else "description"
    change3 = f"""
<config xmlns="{NC_NS}">
  <native xmlns="{NATIVE_NS}">
    <interface>
      <Loopback>
        <name>{LOOPBACK_ID}</name>
        <{tag}>Created by rollback tool</{tag}>
      </Loopback>
    </interface>
  </native>
</config>"""

    return [
        ("Change 1: set hostname", change1),
        (f"Change 2: create Loopback{LOOPBACK_ID}", change2),
        (f"Change 3: add description to Loopback{LOOPBACK_ID}", change3),
    ]


def apply_changes(m, changes):
    """Send each change to the device. Raises an exception if one fails."""
    for description, xml in changes:
        log.info("Applying %s", description)
        m.edit_config(target="running", config=xml)
        log.info("OK: %s", description)


# ----------------------------------------------------------------------
# Rollback
# ----------------------------------------------------------------------
def build_rollback_config(original_hostname):
    """Build the XML that undoes everything the tool may have changed."""
    hostname_part = (
        f"<hostname>{original_hostname}</hostname>" if original_hostname else ""
    )
    return f"""
<config xmlns="{NC_NS}">
  <native xmlns="{NATIVE_NS}">
    {hostname_part}
    <interface>
      <Loopback xmlns:nc="{NC_NS}" nc:operation="remove">
        <name>{LOOPBACK_ID}</name>
      </Loopback>
    </interface>
  </native>
</config>"""


def rollback(m, original_hostname):
    """Restore the original hostname and remove the loopback we created."""
    log.warning("Rolling back to the original configuration")
    m.edit_config(target="running", config=build_rollback_config(original_hostname))


def verify_rollback(m, original_hostname):
    """Read the config again and confirm it matches the backup. Returns True/False."""
    current = m.get_config(source="running").data_xml
    hostname_ok = get_hostname(current) == original_hostname
    loopback_gone = not loopback_exists(current)
    log.info("Verify: hostname_ok=%s loopback_gone=%s", hostname_ok, loopback_gone)
    return hostname_ok and loopback_gone


# ----------------------------------------------------------------------
# Webex
# ----------------------------------------------------------------------
def send_webex(text):
    """Post a markdown message to the Webex room. Never crashes the script."""
    token = os.environ.get("WEBEX_TOKEN")
    room_id = os.environ.get("WEBEX_ROOM_ID")
    if not token or not room_id:
        log.warning("Webex not configured; message not sent: %s", text)
        return False
    try:
        response = requests.post(
            WEBEX_URL,
            headers={"Authorization": f"Bearer {token}"},
            json={"roomId": room_id, "markdown": text},
            timeout=10,
        )
        response.raise_for_status()
        return True
    except requests.RequestException as err:
        log.error("Could not send Webex message: %s", err)
        return False


# ----------------------------------------------------------------------
# Main workflow
# ----------------------------------------------------------------------
def run(simulate_failure=False):
    """Run the full workflow. Returns 0 = success, 1 = failed and rolled back,
    2 = did not start, 3 = rollback itself failed."""
    with connect() as m:
        # Step 1: back up
        backup_file, backup_xml = backup_config(m)
        original_hostname = get_hostname(backup_xml)

        if loopback_exists(backup_xml):
            send_webex(
                f"**Not started:** Loopback{LOOPBACK_ID} already exists on the device. "
                "Remove it first so the rollback stays safe."
            )
            return 2

        send_webex(
            f"**Backup saved:** `{backup_file}` (hostname: `{original_hostname}`). "
            "Starting 3 configuration changes."
        )

        # Step 2 and 3: apply changes, roll back on any error
        try:
            apply_changes(m, build_changes(simulate_failure))
        except Exception as err:  # any NETCONF/RPC/network error
            log.error("Change failed: %s", err)
            send_webex(f"**Change failed:** `{err}`\nStarting automatic rollback.")
            try:
                rollback(m, original_hostname)
                if verify_rollback(m, original_hostname):
                    send_webex(
                        "**Rollback complete.** The device matches the original backup "
                        f"(`{backup_file}`)."
                    )
                    return 1
                send_webex(
                    "**Rollback finished but verification failed.** "
                    f"Please check the device manually. Backup: `{backup_file}`"
                )
                return 3
            except Exception as rb_err:
                log.error("Rollback failed: %s", rb_err)
                send_webex(
                    f"**CRITICAL: rollback failed:** `{rb_err}`\n"
                    f"Restore manually using `{backup_file}`."
                )
                return 3

        send_webex("**Success:** all 3 changes were applied. No rollback needed.")
        return 0


def main():
    parser = argparse.ArgumentParser(description="NETCONF change tool with automatic rollback")
    parser.add_argument(
        "--simulate-failure",
        action="store_true",
        help="make change #3 invalid on purpose to demonstrate the rollback",
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[logging.FileHandler("rollback_tool.log"), logging.StreamHandler()],
    )

    try:
        return run(simulate_failure=args.simulate_failure)
    except Exception as err:
        log.error("Could not run: %s", err)
        send_webex(f"**Tool could not run:** `{err}`")
        return 3


if __name__ == "__main__":
    sys.exit(main())