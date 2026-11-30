"""Unit tests for rollback_tool.py. They use mocks, so no real device or Webex is needed."""

import os
from unittest.mock import MagicMock, patch

import pytest

import rollback_tool as rt

SAMPLE_CONFIG = """<data xmlns="urn:ietf:params:xml:ns:netconf:base:1.0">
  <native xmlns="http://cisco.com/ns/yang/Cisco-IOS-XE-native">
    <hostname>OriginalRouter</hostname>
  </native>
</data>"""

CONFIG_WITH_LOOPBACK = """<data xmlns="urn:ietf:params:xml:ns:netconf:base:1.0">
  <native xmlns="http://cisco.com/ns/yang/Cisco-IOS-XE-native">
    <hostname>OriginalRouter</hostname>
    <interface>
      <Loopback><name>99</name></Loopback>
    </interface>
  </native>
</data>"""


@pytest.fixture
def env(monkeypatch, tmp_path):
    """Fake device session + fake Webex, running inside a temporary folder."""
    monkeypatch.chdir(tmp_path)

    session = MagicMock()
    session.get_config.return_value.data_xml = SAMPLE_CONFIG

    connection = MagicMock()
    connection.__enter__.return_value = session
    connection.__exit__.return_value = False
    monkeypatch.setattr(rt, "connect", lambda: connection)

    webex = MagicMock()
    monkeypatch.setattr(rt, "send_webex", webex)
    return session, webex


# ---------------- Backup ----------------
def test_backup_saves_file(env):
    session, _ = env
    filename, xml_text = rt.backup_config(session)
    assert os.path.exists(filename)
    assert "OriginalRouter" in xml_text


def test_get_hostname_reads_value():
    assert rt.get_hostname(SAMPLE_CONFIG) == "OriginalRouter"


def test_loopback_exists_detection():
    assert rt.loopback_exists(CONFIG_WITH_LOOPBACK) is True
    assert rt.loopback_exists(SAMPLE_CONFIG) is False


# ---------------- Changes ----------------
def test_three_changes_are_built():
    assert len(rt.build_changes()) == 3


def test_simulate_failure_makes_change_3_invalid():
    normal = rt.build_changes(simulate_failure=False)[2][1]
    broken = rt.build_changes(simulate_failure=True)[2][1]
    assert "descriptionn" not in normal
    assert "descriptionn" in broken


# ---------------- Full workflow ----------------
def test_success_path_has_no_rollback(env):
    session, webex = env
    assert rt.run() == 0
    assert session.edit_config.call_count == 3
    last_message = webex.call_args_list[-1].args[0]
    assert "Success" in last_message


def test_failure_triggers_rollback(env):
    session, webex = env
    # changes 1 and 2 work, change 3 fails, the 4th call is the rollback
    session.edit_config.side_effect = [None, None, Exception("boom"), None]

    assert rt.run(simulate_failure=True) == 1
    assert session.edit_config.call_count == 4

    rollback_xml = session.edit_config.call_args_list[-1].kwargs["config"]
    assert "OriginalRouter" in rollback_xml
    assert 'operation="remove"' in rollback_xml

    messages = " ".join(call.args[0] for call in webex.call_args_list)
    assert "Change failed" in messages
    assert "Rollback complete" in messages


def test_rollback_failure_is_reported(env):
    session, webex = env
    session.edit_config.side_effect = [None, Exception("boom"), Exception("rollback broke")]

    assert rt.run() == 3
    messages = " ".join(call.args[0] for call in webex.call_args_list)
    assert "CRITICAL" in messages


def test_existing_loopback_stops_the_run(env):
    session, webex = env
    session.get_config.return_value.data_xml = CONFIG_WITH_LOOPBACK

    assert rt.run() == 2
    session.edit_config.assert_not_called()


# ---------------- Webex ----------------
def test_send_webex_posts_to_api(monkeypatch):
    monkeypatch.setenv("WEBEX_TOKEN", "fake-token")
    monkeypatch.setenv("WEBEX_ROOM_ID", "fake-room")
    with patch.object(rt.requests, "post") as post:
        assert rt.send_webex("hello") is True
        args, kwargs = post.call_args
        assert args[0] == rt.WEBEX_URL
        assert kwargs["json"]["roomId"] == "fake-room"
        assert kwargs["json"]["markdown"] == "hello"


def test_send_webex_without_config_does_not_crash(monkeypatch):
    monkeypatch.delenv("WEBEX_TOKEN", raising=False)
    monkeypatch.delenv("WEBEX_ROOM_ID", raising=False)
    assert rt.send_webex("hello") is False


# ---------------- Connection ----------------
def test_connect_needs_environment_variables(monkeypatch):
    for name in ["DEVICE_HOST", "DEVICE_USER", "DEVICE_PASS"]:
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(RuntimeError):
        rt.connect()