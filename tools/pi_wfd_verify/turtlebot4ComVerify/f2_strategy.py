"""F2 strategy contract. Reject unsupported radio paths before Wi-Fi handoff."""
import math


SCHEMA_VERSION = 3
SUPPORTED = {
    'discovery': {'full', 'social'},
    'credentials': {'wps_pbc'},
    'group_lifecycle': {'go_stays'},
    'addressing': {'dhcp'},
    'coordination': {'scheduled'},
    'failure_trigger': {'client_group_remove'},
}


def validate_strategy(value, config):
    if not isinstance(value, dict):
        raise ValueError('F2 strategy must be a mapping')
    required = set(SUPPORTED) | {'schema_version', 'attempts', 'slot_s', 'attempt_timeout_s'}
    version = value.get('schema_version')
    if type(version) is not int or version not in (1, 2, 3):
        raise ValueError('Unsupported F2 strategy schema_version')
    optional = ({'search_delay_ms'} if version >= 2 else set())
    if version >= 3:
        optional |= {'cache_max_age_s', 'cache_action',
                     'client_start_offset_s', 'go_prepare_lead_s', 'rejoin_method',
                     'peer_refresh_before_rejoin_s',
                     'defer_client_remove_before_rejoin_s'}
    if set(value) - optional != required:
        raise ValueError('F2 strategy fields missing/unknown: ' +
                         ', '.join(sorted(required ^ (set(value) - optional))))
    for field, choices in SUPPORTED.items():
        expanded = set(choices)
        if version >= 2:
            if field == 'discovery':
                expanded |= {'channel_hint', 'direct_cached'}
            if field == 'addressing':
                expanded.add('static')
        if version == 3:
            if field == 'credentials':
                expanded.add('persistent_reuse')
            if field == 'group_lifecycle':
                expanded.add('negotiated')
            if field == 'failure_trigger':
                expanded |= {'go_group_remove', 'external_rf_loss'}
        if type(value[field]) is not str or value[field] not in expanded:
            raise ValueError('Unsupported F2 ' + field + '=' + str(value[field]) +
                             '; implemented: ' + ', '.join(sorted(expanded)))
    delay = value.get('search_delay_ms', 500)
    if version >= 2 and (type(delay) is not int or not 0 <= delay <= 2000):
        raise ValueError('F2 search_delay_ms must be an integer in 0..2000')
    cache_age = value.get('cache_max_age_s', 60)
    cache_action = value.get('cache_action', 'retain')
    client_offset = value.get('client_start_offset_s', 0)
    go_lead = value.get('go_prepare_lead_s', 0)
    rejoin_method = value.get('rejoin_method', 'invite')
    peer_refresh = value.get('peer_refresh_before_rejoin_s', 0)
    defer_remove = value.get('defer_client_remove_before_rejoin_s', 0)
    if version >= 3:
        if rejoin_method not in ('invite', 'pbc_join'):
            raise ValueError('F2 rejoin_method must be invite or pbc_join')
        if 'rejoin_method' in value and value['credentials'] != 'persistent_reuse':
            raise ValueError('F2 rejoin_method requires persistent_reuse credentials')
        if (type(peer_refresh) not in (int, float) or not math.isfinite(peer_refresh) or
                not 0 <= peer_refresh <= 30):
            raise ValueError('F2 peer_refresh_before_rejoin_s must be in 0..30')
        if peer_refresh and value['credentials'] != 'persistent_reuse':
            raise ValueError('F2 peer refresh requires persistent_reuse credentials')
        if (type(defer_remove) not in (int, float) or not math.isfinite(defer_remove) or
                not 0 <= defer_remove < value['slot_s']):
            raise ValueError('F2 deferred removal must be before the next slot')
        if defer_remove and (value['credentials'] != 'persistent_reuse' or
                             rejoin_method != 'invite' or
                             defer_remove < peer_refresh + 5):
            raise ValueError('F2 deferred removal requires invitation and '
                             'at least five seconds before peer refresh')
        for field, number in (('client_start_offset_s', client_offset),
                              ('go_prepare_lead_s', go_lead)):
            if type(number) not in (int, float) or not math.isfinite(number) or not 0 <= number <= 60:
                raise ValueError('F2 ' + field + ' must be finite seconds in 0..60')
        if go_lead > client_offset:
            raise ValueError('F2 go_prepare_lead_s cannot exceed client_start_offset_s')
        if client_offset and (value['attempts'] != 1 or
                              value['credentials'] != 'wps_pbc' or
                              value['group_lifecycle'] != 'go_stays' or
                              value['failure_trigger'] != 'client_group_remove'):
            raise ValueError('F4 GO preparation requires one cold WPS attempt')
        if go_lead and not client_offset:
            raise ValueError('F2 go_prepare_lead_s requires client_start_offset_s')
        if (type(cache_age) not in (int, float) or not math.isfinite(cache_age) or
                not 0 < cache_age <= 300):
            raise ValueError('F2 cache_max_age_s must be in (0, 300]')
        if cache_action not in ('retain', 'flush_after_first'):
            raise ValueError('F2 cache_action must be retain or flush_after_first')
        if ((cache_action != 'retain' or 'cache_max_age_s' in value) and
                value['discovery'] != 'direct_cached'):
            raise ValueError('F2 cache controls require direct_cached discovery')
    if value['discovery'] == 'social' and config['frequency_mhz'] not in (2412, 2437, 2462):
        raise ValueError('F2 social discovery needs a social-channel GO')
    if type(value['attempts']) is not int or not 1 <= value['attempts'] <= 20:
        raise ValueError('F2 attempts must be 1..20')
    for field in ('slot_s', 'attempt_timeout_s'):
        number = value[field]
        if type(number) not in (int, float) or not math.isfinite(number) or number <= 0:
            raise ValueError('F2 ' + field + ' must be positive finite seconds')
    if value['attempt_timeout_s'] < 10 or value['slot_s'] < value['attempt_timeout_s'] + 5:
        raise ValueError('F2 slot_s needs at least attempt_timeout_s + 5 s cleanup guard')
    if config['runtime_s'] < client_offset + value['attempts'] * value['slot_s'] + 10:
        raise ValueError('F2 runtime_s must cover every slot and final data check')
    if value['group_lifecycle'] == 'negotiated':
        if (version != 3 or value['attempts'] != 1 or
                value['credentials'] != 'wps_pbc' or value['addressing'] != 'dhcp' or
                value['failure_trigger'] != 'client_group_remove'):
            raise ValueError('Negotiated GO requires one WPS/DHCP attempt')
    if value['credentials'] == 'persistent_reuse':
        if (version != 3 or value['attempts'] != 2 or
                value['group_lifecycle'] != 'go_stays' or
                value['failure_trigger'] != 'client_group_remove'):
            raise ValueError('Persistent same-GO trial requires two attempts and a live GO')
    if value['failure_trigger'] == 'go_group_remove':
        if (version != 3 or value['attempts'] != 2 or
                value['credentials'] != 'wps_pbc' or value['addressing'] != 'dhcp' or
                value['group_lifecycle'] != 'go_stays'):
            raise ValueError('GO removal trial requires two cold WPS/DHCP attempts')
    if value['failure_trigger'] == 'external_rf_loss':
        if (version != 3 or value['attempts'] != 2 or
                value['credentials'] != 'wps_pbc' or value['addressing'] != 'dhcp' or
                value['group_lifecycle'] != 'go_stays'):
            raise ValueError('External RF loss trial requires two WPS/DHCP attempts')
    if value['discovery'] == 'direct_cached' and value['attempts'] != 2:
        raise ValueError('Direct cache trial requires two attempts')
    return dict(value, slot_s=float(value['slot_s']),
                attempt_timeout_s=float(value['attempt_timeout_s']),
                **({'search_delay_ms': delay} if version >= 2 else {}),
                **({'cache_max_age_s': float(cache_age), 'cache_action': cache_action}
                   if version >= 3 and value['discovery'] == 'direct_cached' else {}),
                **({'client_start_offset_s': float(client_offset),
                    'go_prepare_lead_s': float(go_lead)}
                   if version >= 3 and client_offset else {}),
                **({'rejoin_method': rejoin_method,
                   'peer_refresh_before_rejoin_s': float(peer_refresh),
                   'defer_client_remove_before_rejoin_s': float(defer_remove)}
                   if version >= 3 and value['credentials'] == 'persistent_reuse' else {}))


def classify_attempt(index, role, profile_present=False, peer_cached=True):
    if index == 0:
        return 'fresh_go_no_profile' if role == 'go' else 'cold_supplicant_no_profile'
    if profile_present:
        raise ValueError('Warm-credentials route is not implemented in F2; use F5')
    if role == 'go':
        return 'same_go_wps_rearmed'
    return ('warm_peer_cache_wps_repeated' if peer_cached else
            'cache_miss_wps_repeated')
