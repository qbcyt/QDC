"""Deployment-supplied addressing for the SIPIS relay."""
from dataclasses import dataclass
import ipaddress
import json
import re

from qdc_private import read_private


@dataclass(frozen=True)
class Config:
    listen_v4: tuple
    listen_v6: tuple
    asterisk: tuple
    account: str
    sipis_sources: tuple
    handset_sources: tuple
    advertise_contact: str
    stun: tuple | None
    rtp_interface: str | None
    rtp_ports: tuple
    message_queue: bool
    stun_backup: tuple | None = None


def address(value, family):
    result = ipaddress.ip_address(value) if isinstance(value, str) and "%" not in value else None
    if (result is None or result.version != family or result.is_unspecified
            or result.is_multicast or result.is_link_local):
        raise ValueError("expected an explicit unicast address")
    return str(result)


def port(value):
    if type(value) is not int or not 1 <= value <= 65535:
        raise ValueError("invalid port")
    return value


def endpoint(value, family):
    if not isinstance(value, list) or len(value) != 2:
        raise ValueError("expected address and port")
    return address(value[0], family), port(value[1])


def networks(values, family):
    if not isinstance(values, list) or len(values) > 32 or any(not isinstance(x, str) for x in values):
        raise ValueError("invalid network allowlist")
    result = tuple(ipaddress.ip_network(item) for item in values)
    if any(net.version != family or net.prefixlen < (24 if family == 4 else 48) for net in result):
        raise ValueError("source CIDRs must be narrow and match the address family")
    return result


def from_dict(data):
    required = {"listen_v4", "listen_v6", "asterisk", "account", "sipis_sources"}
    allowed = required | {"handset_sources", "advertise_contact", "stun", "stun_backup", "rtp_interface", "rtp_ports", "message_queue"}
    if not isinstance(data, dict) or data.keys() - allowed or required - data.keys():
        raise ValueError("invalid relay configuration fields")
    listen_v4 = endpoint(data["listen_v4"], 4)
    listen_v6 = endpoint(data["listen_v6"], 6)
    asterisk = endpoint(data["asterisk"], 4)
    account = data["account"]
    if asterisk == listen_v4 or not isinstance(account, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", account):
        raise ValueError("invalid Asterisk endpoint or SIP account")
    sources = networks(data["sipis_sources"], 6)
    if not sources:
        raise ValueError("SIPIS IPv6 source allowlist is required")
    handsets = networks(data.get("handset_sources", []), 4)
    contact = data.get("advertise_contact", f"{listen_v4[0]}:{listen_v4[1]}")
    if not isinstance(contact, str) or not re.fullmatch(
            r"[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?(?::[0-9]{1,5})?", contact):
        raise ValueError("invalid advertised contact host")
    if ":" in contact:
        port(int(contact.rsplit(":", 1)[1]))
    stun = endpoint(data["stun"], 4) if data.get("stun") is not None else None
    backup = endpoint(data["stun_backup"], 4) if data.get("stun_backup") is not None else None
    if backup and (not stun or backup in (stun, listen_v4, asterisk)):
        raise ValueError("STUN backup requires a distinct primary and separate endpoint")
    if stun in (listen_v4, asterisk):
        raise ValueError("STUN must use a separate endpoint")
    interface = data.get("rtp_interface")
    if interface is not None and (stun is None or not isinstance(interface, str)
                                  or not re.fullmatch(r"[A-Za-z0-9_.-]{1,15}", interface)):
        raise ValueError("raw RTP STUN needs an explicit interface and STUN server")
    rtp_ports = data.get("rtp_ports", [12000, 12199])
    if (not isinstance(rtp_ports, list) or len(rtp_ports) != 2
            or not 0 <= port(rtp_ports[1]) - port(rtp_ports[0]) <= 1023):
        raise ValueError("invalid RTP range")
    queue = data.get("message_queue", False)
    if type(queue) is not bool:
        raise ValueError("message_queue must be boolean")
    return Config(listen_v4, (*listen_v6, 0, 0), asterisk, account, sources, handsets,
                  contact, stun, interface, tuple(rtp_ports), queue, backup)


def load(path):
    return from_dict(json.loads(read_private(path)))
