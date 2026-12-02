# Automated Network Change Rollback Tool

A Python tool that backs up a network device's running-config using NETCONF
before making changes. If any of the three planned changes fails, it
automatically rolls back to the original state and reports the incident to a
Webex Teams room.

## How it works

1. Connects to the device over NETCONF (port 830) using `ncclient`.
2. Saves the running-config to `backups/backup_<timestamp>.xml`.
3. Applies three changes with `edit-config`:
   - set the hostname
   - create `Loopback99`
   - add a description to `Loopback99`
4. If all three succeed, a success message is sent to Webex.
5. If any change fails, the tool restores the original hostname, removes
   `Loopback99`, checks the device against the backup, and sends an incident
   report to Webex.

## Requirements

- Python 3.9 or newer
- A Cisco IOS XE device with NETCONF enabled (for example, the Cisco DevNet Sandbox)
- A Webex bot token and a Webex room ID

## Setup

```bash
python -m venv venv
venv\Scripts\activate          # Mac/Linux: source venv/bin/activate
pip install -r requirements.txt
```

Set these environment variables (never commit them to GitHub):

| Variable | Meaning |
|---|---|
| `DEVICE_HOST` | Device hostname or IP |
| `DEVICE_USER` | Device username |
| `DEVICE_PASS` | Device password |
| `WEBEX_TOKEN` | Webex bot access token |
| `WEBEX_ROOM_ID` | Webex room (space) ID |

Windows: `set NAME=value`  |  Mac/Linux: `export NAME="value"`

## Run

```bash
python rollback_tool.py                      # normal run
python rollback_tool.py --simulate-failure   # makes change 3 invalid to show the rollback
```

Exit codes: `0` success, `1` failed and rolled back, `2` did not start, `3` rollback problem.

## Test

```bash
pytest
```

The tests use mocks, so they do not need a real device or Webex.

## CI/CD

The `Jenkinsfile` installs the requirements and runs the tests on every commit.

## Limitations

- Handles only the three predefined changes.
- Built for lab use only; credentials come from environment variables.
- One device at a time.
- Stops if `Loopback99` already exists, so the rollback stays safe.

## Team

| Member | Role |
|---|---|
| Heather Ryann Abon | Workflow design and Webex integration |
| John Lorenz Molina | NETCONF and YANG configuration, and sandbox testing |
| Alyzah Zamuelle San Pablo | Core Python logic, rollback checks, and error handling |
| Sophia Alexandra Sargento | Credential security, GitHub repository, and testing |

Repository: (add your public GitHub link here)
