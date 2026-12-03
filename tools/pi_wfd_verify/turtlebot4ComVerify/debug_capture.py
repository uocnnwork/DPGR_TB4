"""Classify radio debug output without persisting arbitrary text or key material."""
import re


def strip_supplicant_timestamp(line):
    match = re.match(r'^(\d+(?:\.\d+)?):\s*(.*)$', line)
    if match:
        return match.group(2), match.group(1)
    return line, None


def supplicant_hint(line):
    patterns = (
        ('nl80211_scan', r'\bnl80211:.*\bscan\b'),
        ('nl80211_authenticate', r'\bnl80211:.*\bauthenticat'),
        ('nl80211_associate', r'\bnl80211:.*\bassoc'),
        ('nl80211_connect', r'\bnl80211:.*\bconnect'),
        ('nl80211_disconnect', r'\bnl80211:.*\bdisconnect'),
        ('wps_start', r'\bWPS:.*\bstart'),
        ('wps_success', r'\bWPS:.*\bsuccess'),
        ('wps_failure', r'\bWPS:.*\bfail'),
        ('eapol_four_way', r'\bEAPOL:.*\b(?:4-way|4way)\b'),
        ('eapol_completed', r'\bEAPOL:.*\b(?:completed|successfully)\b'),
        ('sme_authenticate', r'\bSME:.*\bauthenticat'),
        ('sme_associate', r'\bSME:.*\bassoc'),
        ('p2p_find', r'\bP2P:.*\bfind\b'),
    )
    return next((kind for kind, pattern in patterns if re.search(pattern, line, re.I)), None)


def iw_hint(line):
    patterns = (
        ('scan', r'\bscan\b'),
        ('authenticate', r'\bauthenticat'),
        ('associate', r'\bassoc'),
        ('connect', r'\bconnect'),
        ('disconnect', r'\bdisconnect'),
        ('station', r'\bstation\b'),
    )
    return next((kind for kind, pattern in patterns if re.search(pattern, line, re.I)), None)
