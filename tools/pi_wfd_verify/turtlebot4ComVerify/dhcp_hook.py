"""udhcpc hook: configure only the P2P address, with no default route or DNS."""
import ipaddress
import os
import sys

from .core import atomic, run


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in ('bound', 'renew'):
        return
    interface = os.environ['interface']
    if interface != os.environ['TCV_INTERFACE'] or not interface.startswith('p2p-'):
        raise ValueError('Unexpected DHCP interface')
    net = ipaddress.ip_network(os.environ['TCV_SUBNET'])
    address = ipaddress.ip_address(os.environ['ip'])
    if address not in net or address in (net.network_address, net.broadcast_address,
                                         net.network_address + 1):
        raise ValueError('Unexpected DHCP address')
    run(['ip', '-4', 'address', 'replace', str(address) + '/24', 'dev', interface])
    atomic(os.environ['TCV_LEASE'], {'address': str(address), 'interface': interface})


if __name__ == '__main__':
    main()
