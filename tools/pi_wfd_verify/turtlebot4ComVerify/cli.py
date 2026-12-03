"""Command line entry point for the GO-only and two-Pi pilots."""
import argparse
import json
from pathlib import Path
import sys

from .core import load


def main(argv=None):
    parser = argparse.ArgumentParser(description='Wi-Fi Direct pilots and F2 strategy trials')
    sub = parser.add_subparsers(dest='command', required=True)
    for name in ('validate', 'launch'):
        entry = sub.add_parser(name)
        entry.add_argument('config')
        if name == 'launch':
            entry.add_argument('--allow-wifi-disconnect', action='store_true')
    for name in ('worker', 'restore', 'status'):
        sub.add_parser(name).add_argument('folder')
    args = parser.parse_args(argv)
    try:
        if args.command == 'validate':
            config = load(args.config)
            print(f'Valid YAML: {config["run_id"]}/{config["node_id"]} '
                  f'role={config["role"]} acceptance={config["acceptance"]}; hardware not checked')
        elif args.command == 'launch':
            from .session import launch
            launch(load(args.config), args.allow_wifi_disconnect, args.config)
        elif args.command == 'worker':
            from .session import worker
            return 0 if worker(args.folder) else 2
        elif args.command == 'restore':
            from .session import restore
            return 0 if restore(args.folder) else 3
        elif args.command == 'status':
            folder = Path(args.folder)
            for name in ('summary.json', 'restore.json'):
                path = folder / name
                print(name + ': ' + (json.dumps(json.loads(path.read_text()), ensure_ascii=False)
                                     if path.exists() else 'pending'))
            print('log: ' + str(folder / 'session.log'))
        return 0
    except Exception as exc:
        print('ERROR: ' + str(exc), file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
